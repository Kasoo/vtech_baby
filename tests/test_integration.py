"""Config flow, setup/unload, pushes, reconnect and reauth, against the fake link.

The real `LinkSession` runs over `FakeLinkModule`; only module preparation (`_prepare_and_load`) is patched out.
"""
import asyncio
import time
from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.vtech_baby import manager as mgr
from custom_components.vtech_baby.const import (
    CONF_ACCOUNT, CONF_AUTHKEY, CONF_AV_PASSWORD, CONF_MAC, CONF_PLAIN, CONF_QR, CONF_SDK_DIR, CONF_UID, DOMAIN,
    COMPATIBILITY_URL, CREDENTIALS_URL, ISSUES_URL,
)
from custom_components.vtech_baby.vtech_lan import provision

from fake_camera import i32
from fake_link import FakeLinkModule, LinkError, PanicException, fake_hub
from test_provision import V1_CAMERAS, V5_CAMERAS, make_qr, make_qr_cameras, make_v1_qr

UID = "TESTUID0000000000001"
QR = make_qr([(2, b"VTECH_5754_test"), (3, UID.encode()), (5, b"Pw0rdXyz"), (7, bytes.fromhex("0011223344ff"))])
QR_ROTATED = make_qr([(3, UID.encode()), (5, b"NewPw123"), (7, bytes.fromhex("0011223344ff"))])
QR_OTHER = make_qr([(3, b"OTHERUID000000000002"), (5, b"Pw0rdXyz")])
TEMP = "sensor.vtech_5754_test_temperature"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations, socket_enabled):
    """Custom integrations on; sockets on (the live view is served on a loopback port)."""
    yield


class Fake(FakeLinkModule):
    """The fake module, with shortcuts to the camera's current link (the newest one opened)."""

    @property
    def link(self):
        return self.opened[-1]

    def push(self, code, payload):
        self.link.push(code, payload)

    def kill(self):
        """The camera's link ends, as if it dropped off the network."""
        self.link.kill()

    def fail_connect(self, code):
        """New connects fail the way the camera would: -68 is the wrong auth key, anything else unreachable."""
        self.connect_error = (LinkError("iotc_rejected", "auth_key", code) if code == -68
                              else LinkError("unreachable", "", code))

    def heal(self):
        self.connect_error = None

    @property
    def sent(self):
        return self.link.sent

    def sent_codes(self):
        return self.link.sent_codes()

    @property
    def uplink(self):
        return self.link.uplink

    @property
    def talks_closed(self):
        return sum(t.closed_with is not None for t in self.link.talks)


@pytest.fixture
def fake():
    return Fake()


@pytest.fixture(autouse=True)
def module_patch(fake):
    def prep(hub):
        hub.load()
        return fake.current
    fake.current = True
    with patch.object(mgr, "_load_module", prep), \
         patch.object(mgr, "make_hub", lambda: fake_hub(fake)), \
         patch.object(mgr, "RECONNECT_MIN_S", 0.05), patch.object(mgr, "RECONNECT_MAX_S", 0.1):
        yield


def entry_data(qr=QR):
    c = provision.provision(qr)
    return {CONF_UID: c.uid, CONF_ACCOUNT: c.account, CONF_AV_PASSWORD: c.av_password,
            CONF_AUTHKEY: c.authkey, CONF_MAC: c.mac, CONF_PLAIN: c.plain}


async def setup_entry(hass, data=None, **kw) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title="VTECH_5754_test", unique_id=UID, data=data or entry_data(),
                            version=2, **kw)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def unload(hass, entry):
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


def hub(hass):
    return hass.data[mgr.DATA_HUB]


def live(hass):
    """The camera's LiveStream."""
    return hub(hass).streams[UID]


async def wait_until(cond, timeout=5.0):
    async with asyncio.timeout(timeout):
        while not cond():
            await asyncio.sleep(0.05)


async def start(hass, how="camera"):
    """A user flow, past the menu: "camera" (pairing QR) or "manual" (typed credentials)."""
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert r["type"] is FlowResultType.MENU and r["menu_options"] == ["camera", "manual"]
    return await hass.config_entries.flow.async_configure(r["flow_id"], {"next_step_id": how})


async def update_flow(hass, r, how="update_qr"):
    """A reauth or reconfigure flow, past its menu."""
    assert r["type"] is FlowResultType.MENU and r["step_id"] == "update"
    return await hass.config_entries.flow.async_configure(r["flow_id"], {"next_step_id": how})


def failed(r, menu, *expect):
    """A failed attempt: back at the method menu, which says why. Returns the shown text."""
    assert r["type"] is FlowResultType.MENU and r["step_id"] == menu
    shown = r["description_placeholders"]["failure"]
    assert shown.startswith("**That didn't work.**")
    for text in expect:
        assert text in shown
    return shown


async def again(hass, r, how):
    """Pick a method from the menu a failed attempt came back to."""
    return await hass.config_entries.flow.async_configure(r["flow_id"], {"next_step_id": how})


# ── Config flow ──────────────────────────────────────────────────────────────
async def test_user_flow_creates_entry(hass: HomeAssistant, fake):
    r = await start(hass)
    assert r["type"] is FlowResultType.FORM and r["step_id"] == "camera"      # the QR form, after the menu
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_QR: "garbage"})
    failed(r, "user", "isn’t a pairing QR", "VTech compatibility report", "outcome: invalid_qr",
           "version: 0x81 (unknown)")
    r = await again(hass, r, "camera")
    assert r["type"] is FlowResultType.FORM and r["step_id"] == "camera"
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_QR: QR})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    assert r["title"] == "VTECH_5754_test"
    assert r["data"] == entry_data()
    assert r["version"] == 2 and r["result"].unique_id == UID
    await hass.async_block_till_done()
    assert hass.states.get(TEMP).state == "21"
    assert [link.uid for link in fake.opened] == [UID, UID]               # the probe, then the entry
    await unload(hass, r["result"])


async def test_untested_model_warns_then_adds(hass: HomeAssistant, fake):
    fake.camera.model = b"BM9999"
    r = await start(hass)
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_QR: QR})
    assert r["type"] is FlowResultType.FORM and r["step_id"] == "untested_model"
    placeholders = r["description_placeholders"]
    assert placeholders["model"] == "BM9999"
    assert "outcome: untested_model" in placeholders["report"]
    assert "camera: model BM9999" in placeholders["report"]
    assert UID not in placeholders["report"]
    assert not hass.config_entries.async_entries(DOMAIN)
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {})
    assert r["type"] is FlowResultType.CREATE_ENTRY and r["data"] == entry_data()
    await hass.async_block_till_done()
    await unload(hass, r["result"])


async def test_a_model_reported_to_work_is_added_without_a_warning(hass: HomeAssistant, fake):
    fake.camera.model = b"RM5764V2"
    r = await start(hass)
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_QR: QR})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    await unload(hass, r["result"])


async def test_module_load_failure_is_reported(hass: HomeAssistant):
    def broken(client):
        raise mgr.SetupError("can't load the module")
    with patch.object(mgr, "_load_module", broken):
        r = await start(hass)
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_QR: QR})
    failed(r, "user", "protocol module could not be loaded")
    assert not hass.config_entries.async_entries(DOMAIN)


@pytest.mark.parametrize(("rc", "error"), [(-13, "cannot_connect"), (-68, "invalid_auth")])
async def test_flow_connect_errors(hass: HomeAssistant, fake, rc, error):
    fake.fail_connect(rc)
    r = await start(hass)
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_QR: QR})
    shown = failed(r, "user")
    assert f"outcome: {error}" in shown and f"code {rc}" in shown
    assert "credentials: pairing QR" in shown and "version: 0x05" in shown
    assert UID not in shown


async def test_second_camera_dedupes(hass: HomeAssistant):
    entry = await setup_entry(hass)
    r = await start(hass)
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_QR: QR})
    assert r["type"] is FlowResultType.ABORT and r["reason"] == "already_configured"
    await unload(hass, entry)


async def test_reauth(hass: HomeAssistant, fake):
    fake.fail_connect(-68)             # rotated credentials: setup fails
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    fake.heal()
    r = await update_flow(hass, await entry.start_reauth_flow(hass))
    assert r["step_id"] == "update_qr"
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_QR: QR_OTHER})
    shown = failed(r, "update", "different camera")
    assert "compatibility report" not in shown                         # the user can fix this one
    r = await update_flow(hass, r)
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_QR: QR_ROTATED})
    assert r["type"] is FlowResultType.ABORT and r["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert entry.data[CONF_AV_PASSWORD] == "NewPw123"
    assert entry.data[CONF_AUTHKEY] == provision.derive_authkey("NewPw123")
    assert entry.state is ConfigEntryState.LOADED
    await unload(hass, entry)


# ── Plain cameras and QRs with several cameras ───────────────────────────────
QR_V1 = make_v1_qr(V1_CAMERAS)
QR_TWO = make_qr_cameras(V5_CAMERAS)


async def add(hass, qr):
    r = await start(hass)
    return await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_QR: qr})


async def test_v1_qr_adds_a_plain_camera(hass: HomeAssistant, fake):
    fake.plain_camera = True
    r = await add(hass, make_v1_qr(V1_CAMERAS[:1]))
    assert r["type"] is FlowResultType.CREATE_ENTRY
    assert r["data"][CONF_PLAIN] is True and r["data"][CONF_AUTHKEY] == ""
    assert r["data"][CONF_AV_PASSWORD] == "Tok3nAB1"
    await hass.async_block_till_done()
    assert r["result"].state is ConfigEntryState.LOADED
    assert all(c["plain"] and c["authkey"] == "" for c in fake.connects)
    await unload(hass, r["result"])


async def test_several_cameras_are_picked_one_per_entry(hass: HomeAssistant, fake):
    fake.plain_camera = True
    r = await add(hass, QR_V1)
    assert r["type"] is FlowResultType.FORM and r["step_id"] == "pick_camera"
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_UID: "TESTUID0000000000002"})
    assert r["type"] is FlowResultType.CREATE_ENTRY and r["result"].unique_id == "TESTUID0000000000002"
    assert r["title"] == "VTECH_5764_ef01" and r["data"][CONF_AV_PASSWORD] == "Tok3nCD2"
    await hass.async_block_till_done()
    # The same QR again offers only the camera not yet configured, so it is added straight away.
    r = await add(hass, QR_V1)
    assert r["type"] is FlowResultType.CREATE_ENTRY and r["result"].unique_id == "TESTUID0000000000001"
    await hass.async_block_till_done()
    r = await add(hass, QR_V1)
    assert r["type"] is FlowResultType.ABORT and r["reason"] == "already_configured"
    for entry in hass.config_entries.async_entries(DOMAIN):
        await unload(hass, entry)


async def test_v5_qr_with_an_enhanced_and_a_plain_camera(hass: HomeAssistant, fake):
    r = await add(hass, QR_TWO)
    assert r["step_id"] == "pick_camera"
    assert set(r["data_schema"].schema[CONF_UID].container) == {"TESTUID0000000000001", "TESTUID0000000000002"}
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_UID: "TESTUID0000000000001"})
    assert r["type"] is FlowResultType.CREATE_ENTRY and r["data"][CONF_PLAIN] is False
    await hass.async_block_till_done()
    await unload(hass, r["result"])


async def test_pick_camera_shows_connect_errors(hass: HomeAssistant, fake):
    fake.fail_connect(-13)
    r = await add(hass, QR_TWO)
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_UID: "TESTUID0000000000002"})
    assert r["type"] is FlowResultType.FORM and r["step_id"] == "pick_camera"
    assert r["errors"] == {"base": "cannot_connect"}


async def test_model_name_with_credentials_adds(hass: HomeAssistant, fake):
    r = await add(hass, make_qr_cameras([(0, [(3, UID.encode()), (5, b"Pw0rdXyz"), (8, b"RM5754HD")])]))
    assert r["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    await unload(hass, r["result"])


QR_MODELS_ONLY = make_qr_cameras([(0, [(8, b"RM5766V2")]), (1, [(8, b"RM5766V2")])])


async def test_qr_without_credentials_points_at_the_cloud_helpers(hass: HomeAssistant, fake):
    r = await add(hass, QR_MODELS_ONLY)
    shown = failed(r, "user", "lists 2 camera(s), but carries no UID and password for 2 of them",
                   "**MyVTech Baby Pro**", "**MyVTech Baby Plus**", CREDENTIALS_URL, "Compatibility report")
    assert "{" not in shown.split("Compatibility report")[0]


async def test_qr_with_a_camera_without_credentials_offers_the_rest(hass: HomeAssistant, fake):
    qr = make_qr_cameras([(0, [(2, b"VTECH_5754_test"), (3, UID.encode()), (5, b"Pw0rdXyz")]),
                          (1, [(8, b"RM5766V2")])])
    r = await add(hass, qr)
    assert r["type"] is FlowResultType.FORM and r["step_id"] == "pick_camera"
    notice = r["description_placeholders"]["notice"]
    assert "**Not offered: RM5766V2 (camera 2).**" in notice and CREDENTIALS_URL in notice
    assert "Compatibility report" in r["description_placeholders"]["report"]
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_UID: UID})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    # The same QR again: the camera with credentials is set up, the other can't be added.
    r2 = await add(hass, qr)
    failed(r2, "user", "carries no UID and password for 1 of them", "already set up")
    await unload(hass, r["result"])


async def test_untested_qr_version_asks_for_a_report(hass: HomeAssistant, fake):
    from test_provision import CSV_RECORD, encrypt_qr
    qr = encrypt_qr(bytes([3, 0, len(CSV_RECORD)]), CSV_RECORD, provision.QR_V3_KEY, provision.QR_V3_IV)
    failed(await add(hass, qr), "user", "version-3 pairing QR", "could decrypt", ISSUES_URL, COMPATIBILITY_URL,
           "Compatibility report")


async def test_reauth_matches_the_camera_in_a_qr_with_several(hass: HomeAssistant, fake):
    """The entry's camera is the second in the new QR; the camera is plain now."""
    fake.fail_connect(-68)
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    fake.heal()
    fake.plain_camera = True
    r = await update_flow(hass, await entry.start_reauth_flow(hass))
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_QR: make_v1_qr(V1_CAMERAS[1:])})
    failed(r, "update", "different camera")
    r = await update_flow(hass, r)
    r = await hass.config_entries.flow.async_configure(
        r["flow_id"], {CONF_QR: make_v1_qr([V1_CAMERAS[1], ("VTECH_5754_test", UID, "Tok3nZZ9")])})
    assert r["type"] is FlowResultType.ABORT and r["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert (entry.data[CONF_AV_PASSWORD], entry.data[CONF_PLAIN], entry.data[CONF_AUTHKEY]) == ("Tok3nZZ9", True, "")
    assert entry.state is ConfigEntryState.LOADED
    await unload(hass, entry)


async def test_a_camera_without_key_authentication_falls_back_to_plain(hass: HomeAssistant, fake):
    """An enhanced entry whose camera answers "no key authentication" connects plain and is stored so."""
    fake.plain_camera = True
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert [c["plain"] for c in fake.connects] == [False, True]
    assert entry.data[CONF_PLAIN] is True
    assert hass.states.get(f"sensor.{P}_security_mode").state == "plain"
    fake.kill()
    await wait_until(lambda: len(fake.connects) == 3)
    assert fake.connects[-1]["plain"] is True                     # straight to plain from now on
    await unload(hass, entry)


async def test_a_plain_entry_whose_camera_requires_a_key_switches_to_enhanced(hass: HomeAssistant, fake):
    """A plain entry whose camera refuses a keyless connect (-68) connects enhanced, with the key derived from
    its password, and is stored so."""
    data = {**entry_data(), CONF_PLAIN: True, CONF_AUTHKEY: ""}
    entry = await setup_entry(hass, data=data)
    assert entry.state is ConfigEntryState.LOADED
    key = provision.derive_authkey(data[CONF_AV_PASSWORD])
    assert [(c["plain"], c["authkey"]) for c in fake.connects] == [(True, ""), (False, key)]
    assert (entry.data[CONF_PLAIN], entry.data[CONF_AUTHKEY]) == (False, key)
    assert hass.states.get(f"sensor.{P}_security_mode").state == "enhanced"
    fake.kill()
    await wait_until(lambda: len(fake.connects) == 3)
    assert (fake.connects[-1]["plain"], fake.connects[-1]["authkey"]) == (False, key)   # enhanced from now on
    await unload(hass, entry)


async def test_v1_qr_adds_an_enhanced_camera(hass: HomeAssistant, fake):
    """A handset can list an enhanced camera in a version-1 QR: the flow finds it enhanced."""
    r = await add(hass, make_v1_qr(V1_CAMERAS[:1]))
    assert r["type"] is FlowResultType.CREATE_ENTRY
    key = provision.derive_authkey("Tok3nAB1")
    assert (r["data"][CONF_PLAIN], r["data"][CONF_AUTHKEY]) == (False, key)
    await hass.async_block_till_done()
    assert r["result"].state is ConfigEntryState.LOADED
    assert (fake.connects[-1]["plain"], fake.connects[-1]["authkey"]) == (False, key)
    await unload(hass, r["result"])


async def test_reauth_from_a_v1_qr_of_an_enhanced_camera(hass: HomeAssistant, fake):
    fake.fail_connect(-68)
    entry = await setup_entry(hass)
    fake.heal()
    r = await update_flow(hass, await entry.start_reauth_flow(hass))
    r = await hass.config_entries.flow.async_configure(
        r["flow_id"], {CONF_QR: make_v1_qr([("VTECH_5754_test", UID, "Tok3nZZ9")])})
    assert r["type"] is FlowResultType.ABORT and r["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert (entry.data[CONF_AV_PASSWORD], entry.data[CONF_PLAIN], entry.data[CONF_AUTHKEY]) == (
        "Tok3nZZ9", False, provision.derive_authkey("Tok3nZZ9"))
    assert entry.state is ConfigEntryState.LOADED
    await unload(hass, entry)


async def test_flow_probe_falls_back_to_plain(hass: HomeAssistant, fake):
    fake.plain_camera = True
    r = await add(hass, QR)
    assert r["type"] is FlowResultType.CREATE_ENTRY and r["data"][CONF_PLAIN] is True
    await hass.async_block_till_done()
    await unload(hass, r["result"])


# ── Typed credentials and reconfigure ───────────────────────────────────────
async def test_typed_credentials_add_an_enhanced_camera(hass: HomeAssistant, fake):
    r = await start(hass, "manual")
    assert r["step_id"] == "manual"
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_UID: "short", CONF_AV_PASSWORD: "x"})
    assert r["errors"] == {CONF_UID: "invalid_uid"}
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_UID: f" {UID} ", CONF_AV_PASSWORD: "Pw0rdXyz"})
    assert r["type"] is FlowResultType.CREATE_ENTRY and r["result"].unique_id == UID
    assert r["title"] == f"VTech {UID[-4:]}"
    assert r["data"][CONF_AUTHKEY] == provision.derive_authkey("Pw0rdXyz") and r["data"][CONF_PLAIN] is False
    await hass.async_block_till_done()
    await unload(hass, r["result"])


async def test_typed_uid_is_upper_cased_and_deduped(hass: HomeAssistant, fake):
    entry = await setup_entry(hass)
    r = await start(hass, "manual")
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_UID: UID.lower(), CONF_AV_PASSWORD: "x"})
    assert r["type"] is FlowResultType.ABORT and r["reason"] == "already_configured"
    await unload(hass, entry)


async def test_typed_credentials_find_a_plain_camera(hass: HomeAssistant, fake):
    fake.plain_camera = True
    r = await start(hass, "manual")
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_UID: UID, CONF_AV_PASSWORD: "Tok3nAB1"})
    assert r["type"] is FlowResultType.CREATE_ENTRY and r["data"][CONF_PLAIN] is True
    await hass.async_block_till_done()
    await unload(hass, r["result"])


async def test_typed_credentials_wrong_password(hass: HomeAssistant, fake):
    fake.fail_connect(-68)
    r = await start(hass, "manual")
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_UID: UID, CONF_AV_PASSWORD: "nope"})
    failed(r, "user", "rejected these credentials", "compatibility report")


async def test_typed_credentials_bad_uid_stays_on_the_form(hass: HomeAssistant, fake):
    r = await start(hass, "manual")
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_UID: "short", CONF_AV_PASSWORD: "pw"})
    assert r["type"] is FlowResultType.FORM and r["step_id"] == "manual"
    assert r["errors"] == {CONF_UID: "invalid_uid"}
    assert not fake.connects


async def test_reconfigure_with_a_qr(hass: HomeAssistant, fake):
    entry = await setup_entry(hass)
    r = await update_flow(hass, await entry.start_reconfigure_flow(hass))
    assert r["step_id"] == "update_qr"
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_QR: QR_OTHER})
    shown = failed(r, "update", "different camera")
    assert "compatibility report" not in shown                         # the user can fix this one
    r = await update_flow(hass, r)
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_QR: QR_ROTATED})
    assert r["type"] is FlowResultType.ABORT and r["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.data[CONF_AV_PASSWORD] == "NewPw123" and entry.state is ConfigEntryState.LOADED
    await unload(hass, entry)


async def test_reconfigure_typed_password_to_a_plain_camera(hass: HomeAssistant, fake):
    entry = await setup_entry(hass)
    fake.plain_camera = True
    r = await update_flow(hass, await entry.start_reconfigure_flow(hass), "update_manual")
    assert r["step_id"] == "update_manual" and r["description_placeholders"]["uid"] == UID
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_AV_PASSWORD: "Tok3nZZ9"})
    assert r["type"] is FlowResultType.ABORT and r["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert (entry.data[CONF_AV_PASSWORD], entry.data[CONF_PLAIN]) == ("Tok3nZZ9", True)
    assert entry.data[CONF_MAC] == "00:11:22:33:44:ff"               # kept: typed credentials carry none
    assert entry.state is ConfigEntryState.LOADED
    await unload(hass, entry)


async def test_reconfigure_a_failed_typed_password_then_the_qr(hass: HomeAssistant, fake):
    """A rejected typed password goes back to the menu, where the QR can be picked instead."""
    entry = await setup_entry(hass)
    r = await update_flow(hass, await entry.start_reconfigure_flow(hass), "update_manual")
    fake.fail_connect(-68)
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_AV_PASSWORD: "Wr0ngPw1"})
    failed(r, "update", "rejected these credentials")
    assert r["menu_options"] == ["update_qr", "update_manual"]
    fake.heal()
    r = await update_flow(hass, r, "update_qr")
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_QR: QR_ROTATED})
    assert r["type"] is FlowResultType.ABORT and r["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.data[CONF_AV_PASSWORD] == "NewPw123" and entry.state is ConfigEntryState.LOADED
    await unload(hass, entry)


async def test_reauth_typed_password(hass: HomeAssistant, fake):
    fake.fail_connect(-68)
    entry = await setup_entry(hass)
    r = await update_flow(hass, await entry.start_reauth_flow(hass), "update_manual")
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_AV_PASSWORD: "NewPw123"})
    failed(r, "update", "rejected these credentials")                # still rejected
    fake.heal()
    r = await update_flow(hass, r, "update_manual")
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_AV_PASSWORD: "NewPw123"})
    assert r["type"] is FlowResultType.ABORT and r["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert entry.data[CONF_AUTHKEY] == provision.derive_authkey("NewPw123")
    await unload(hass, entry)


# ── Setup and runtime ────────────────────────────────────────────────────────
async def test_setup_offline_retries(hass: HomeAssistant, fake):
    fake.fail_connect(-90)
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_setup_wrong_auth_starts_reauth(hass: HomeAssistant, fake):
    fake.fail_connect(-68)
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert any(f["context"]["source"] == "reauth" for f in hass.config_entries.flow.async_progress())


async def test_pushes_update_state(hass: HomeAssistant, fake):
    entry = await setup_entry(hass)
    assert hass.states.get("sensor.vtech_5754_test_temperature_alert").state == "ok"
    fake.push(0x738, i32(30, 86, 1))
    await wait_until(lambda: hass.states.get(TEMP).state == "30")
    assert hass.states.get("sensor.vtech_5754_test_temperature_alert").state == "too_hot"
    fake.push(0x7AC, i32(0x14, 3))
    await wait_until(lambda: entry.runtime_data.data.params.volume == 3)
    await unload(hass, entry)


async def test_lost_session_goes_unavailable_then_reconnects(hass: HomeAssistant, fake):
    entry = await setup_entry(hass)
    fake.fail_connect(-90)
    fake.kill()
    await wait_until(lambda: hass.states.get(TEMP).state == STATE_UNAVAILABLE)
    await wait_until(lambda: entry.runtime_data.failures >= 1)
    fake.heal()
    await wait_until(lambda: hass.states.get(TEMP).state == "21")
    await unload(hass, entry)


async def test_unreachable_never_starts_reauth(hass: HomeAssistant, fake):
    """A camera that is off the network or still booting gets no search reply; that is not a credentials problem."""
    entry = await setup_entry(hass)
    fake.fail_connect(-13)
    fake.kill()
    await wait_until(lambda: entry.runtime_data.failures >= 6)
    assert not any(f["context"]["source"] == "reauth" for f in hass.config_entries.flow.async_progress())
    fake.heal()
    await wait_until(lambda: hass.states.get(TEMP).state == "21")
    await unload(hass, entry)


async def test_rejected_key_on_reconnect_starts_reauth(hass: HomeAssistant, fake):
    """Rotated credentials: the camera rejects the authKey, and the reconnect loop asks for a fresh QR."""
    entry = await setup_entry(hass)
    fake.fail_connect(-68)
    fake.kill()
    await wait_until(lambda: any(f["context"]["source"] == "reauth"
                                 for f in hass.config_entries.flow.async_progress()))
    assert entry.runtime_data.failures == 0
    await unload(hass, entry)


async def test_diagnostics_redacts(hass: HomeAssistant):
    from custom_components.vtech_baby.diagnostics import async_get_config_entry_diagnostics
    entry = await setup_entry(hass)
    d = await async_get_config_entry_diagnostics(hass, entry)
    text = repr(d)
    for secret in (UID, "Pw0rdXyz", entry.data[CONF_AUTHKEY]):
        assert secret not in text
    assert d["connected"] and d["state"]["params"]["temp_c"] == 21
    assert d["module"]["link"]["version"] == "0.1.0+fake" and d["link"]["info"]["mode"] == "lan"
    assert "stats" in d["link"] and "sdk" not in d and "backend" not in d
    await unload(hass, entry)


# ── Migration ────────────────────────────────────────────────────────────────
async def test_migrate_v1_entry_drops_the_sdk(hass: HomeAssistant, tmp_path):
    hass.config.config_dir = str(tmp_path)
    root = tmp_path / "vtech_baby"
    for sub in ("sdk", "lib"):
        (root / sub).mkdir(parents=True)
        (root / sub / "libIOTCAPIs.so").write_bytes(b"x")
    (root / "notes.txt").write_text("not ours to delete")
    entry = MockConfigEntry(domain=DOMAIN, title="VTECH_5754_test", unique_id=UID, version=1,
                            data={**entry_data(), CONF_SDK_DIR: str(root / "sdk")})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.version == 2 and entry.data == entry_data()
    assert entry.state is ConfigEntryState.LOADED
    assert not (root / "sdk").exists() and not (root / "lib").exists()
    assert (root / "notes.txt").read_text() == "not ours to delete"       # the directory stays
    await unload(hass, entry)


async def test_migrate_removes_the_empty_directory(hass: HomeAssistant, tmp_path):
    hass.config.config_dir = str(tmp_path)
    (tmp_path / "vtech_baby" / "sdk").mkdir(parents=True)
    (tmp_path / "vtech_baby" / "sdk" / "libIOTCAPIs.so").write_bytes(b"x")
    entry = MockConfigEntry(domain=DOMAIN, title="VTECH_5754_test", unique_id=UID, version=1,
                            data={**entry_data(), CONF_SDK_DIR: "/sdk"})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.version == 2 and not (tmp_path / "vtech_baby").exists()
    await unload(hass, entry)


async def test_newer_entry_version_is_refused(hass: HomeAssistant):
    entry = MockConfigEntry(domain=DOMAIN, title="VTECH_5754_test", unique_id=UID, version=3, data=entry_data())
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.MIGRATION_ERROR


# ── Entities ─────────────────────────────────────────────────────────────────
import datetime as dt
import struct

from custom_components.vtech_baby.vtech_lan import ops

P = "vtech_5754_test"


def event_report(code, when=None):
    when = when or dt.datetime.now(dt.UTC)
    return ops.stimeday(when) + struct.pack("<I", int(when.timestamp())) + bytes(4) + i32(code)


async def call(hass, domain, service, entity_id, **data):
    await hass.services.async_call(domain, service, {"entity_id": entity_id, **data}, blocking=True)


async def test_entities_initial_state(hass: HomeAssistant):
    entry = await setup_entry(hass)
    expect = {
        f"light.{P}_night_light": "off", f"select.{P}_night_vision": "auto", f"select.{P}_resolution": "1080p",
        f"select.{P}_motion_sensitivity": "medium", f"select.{P}_alert_interval": "1_min",
        f"select.{P}_lullaby_timer": "30_min", f"switch.{P}_status_led": "on",
        f"switch.{P}_temperature_alerts": "off", f"switch.{P}_sound_detection": "on",
        f"number.{P}_temp_alert_above": "25.0", f"number.{P}_temp_alert_below": "16.0",
        f"binary_sensor.{P}_parent_unit": "on", f"binary_sensor.{P}_motion": "off",
        f"sensor.{P}_sound_sensitivity": "medium", f"sensor.{P}_connection": "lan",
        f"sensor.{P}_security_mode": "enhanced",
    }
    assert {k: hass.states.get(k).state for k in expect} == expect
    await unload(hass, entry)


async def test_writes_round_trip(hass: HomeAssistant, fake):
    entry = await setup_entry(hass)
    cam = fake.camera
    await call(hass, "light", "turn_on", f"light.{P}_night_light", color_temp_kelvin=1000)
    assert cam.night_light == 3 and hass.states.get(f"light.{P}_night_light").state == "on"
    await call(hass, "select", "select_option", f"select.{P}_motion_sensitivity", option="high")
    assert cam.motion == [75, 1]                                   # record flag kept
    await call(hass, "select", "select_option", f"select.{P}_resolution", option="720p")
    assert cam.quality == 1 and hass.states.get(f"select.{P}_resolution").state == "720p"
    await call(hass, "select", "select_option", f"select.{P}_alert_interval", option="never")
    assert cam.notify == 6 and hass.states.get(f"select.{P}_alert_interval").state == "never"
    await call(hass, "select", "select_option", f"select.{P}_lullaby_timer", option="non_stop")
    assert cam.params[3] == 0 and cam.params[7] == 1234          # p28 echoed unchanged
    await call(hass, "switch", "turn_off", f"switch.{P}_status_led")
    assert cam.led_off == 1 and hass.states.get(f"switch.{P}_status_led").state == "off"
    await call(hass, "switch", "turn_off", f"switch.{P}_sound_detection")
    assert cam.sound == 0
    await call(hass, "switch", "turn_on", f"switch.{P}_temperature_alerts")
    assert cam.temp_alert == [1, 250, 160]
    await call(hass, "number", "set_value", f"number.{P}_temp_alert_above", value=23.8)
    assert cam.temp_alert == [1, 238, 160]
    assert hass.states.get(f"number.{P}_temp_alert_above").state == "23.8"  # fake: no quantising
    await unload(hass, entry)


async def test_write_failure_raises(hass: HomeAssistant, fake):
    from homeassistant.exceptions import HomeAssistantError
    entry = await setup_entry(hass)
    fake.camera.fail_acks.add(0x7A2)
    with pytest.raises(HomeAssistantError):
        await call(hass, "light", "turn_on", f"light.{P}_night_light", color_temp_kelvin=1000)
    await unload(hass, entry)


async def test_night_light(hass: HomeAssistant, fake):
    """A warm-only colour-temperature light: requests snap to the presets, brightness is fixed."""
    entry = await setup_entry(hass)
    cam, eid = fake.camera, f"light.{P}_night_light"
    attrs = hass.states.get(eid).attributes
    assert attrs["supported_color_modes"] == ["color_temp"]
    assert (attrs["min_color_temp_kelvin"], attrs["max_color_temp_kelvin"]) == (500, 2900)
    assert hass.states.get(f"select.{P}_night_light") is None          # the old select is gone

    await call(hass, "light", "turn_on", eid)                            # first on: yellow
    st = hass.states.get(eid)
    assert cam.night_light == 1 and st.state == "on"
    assert (st.attributes["color_temp_kelvin"], st.attributes["brightness"]) == (2900, 255)
    # The frontend's default presets (500, 1300, 2100, 2900) give red, orange, orange, yellow.
    for kelvin, preset, shown in ((500, 3, 500), (1300, 2, 1700), (2100, 2, 1700), (2900, 1, 2900),
                                  (1000, 3, 500), (2400, 1, 2900), (100, 3, 500), (6500, 1, 2900)):
        await call(hass, "light", "turn_on", eid, color_temp_kelvin=kelvin)
        assert cam.night_light == preset, kelvin
        assert hass.states.get(eid).attributes["color_temp_kelvin"] == shown

    await call(hass, "light", "turn_on", eid, color_temp_kelvin=1700)
    await asyncio.sleep(0.3)                                             # let the fake's 0x7ac pushes land
    await hass.async_block_till_done()
    changes = []
    hass.bus.async_listen("state_changed", lambda e: changes.append(e) if e.data["entity_id"] == eid else None)
    await call(hass, "light", "turn_on", eid, brightness=10)            # can't dim: no change, but a
    await call(hass, "light", "turn_on", eid, color_temp_kelvin=1500)   # new state resets the sliders
    await hass.async_block_till_done()
    assert [e.data["new_state"].attributes["color_temp_kelvin"] for e in changes] == [1700, 1700]
    assert cam.night_light == 2 and hass.states.get(eid).attributes["brightness"] == 255
    await call(hass, "light", "turn_off", eid)
    assert cam.night_light == 0 and hass.states.get(eid).state == "off"
    await call(hass, "light", "turn_on", eid)                            # restores the last colour
    assert cam.night_light == 2

    fake.push(0x7AC, i32(0, 3) + bytes(16))                              # set to red from the handset
    await wait_until(lambda: hass.states.get(eid).attributes.get("color_temp_kelvin") == 500)
    await call(hass, "light", "turn_off", eid)
    await call(hass, "light", "turn_on", eid)
    assert cam.night_light == 3
    await unload(hass, entry)


async def test_colour_night_light(hass: HomeAssistant, fake):
    """A camera that answers 0x7c6 and not 0x7a0 gets an RGB light on 0x7d4, whatever its DEVINFO says."""
    cam = fake.camera
    cam.model, cam.trailer, cam.rgb = b"RM5766", bytes.fromhex("0001b6640000e700"), [0, 0, 0, 0]
    cam.silent.add(0x7A0)                                                # no preset light
    entry = await setup_entry(hass)
    eid = f"light.{P}_night_light"
    st = hass.states.get(eid)
    assert st.attributes["supported_color_modes"] == ["rgb"] and st.state == "off"
    await call(hass, "light", "turn_on", eid)                            # first on: white
    assert cam.rgb == [1, 255, 255, 255] and hass.states.get(eid).state == "on"
    await call(hass, "light", "turn_on", eid, rgb_color=(255, 0, 128))
    st = hass.states.get(eid)
    assert cam.rgb == [1, 255, 0, 128] and tuple(st.attributes["rgb_color"]) == (255, 0, 128)
    assert st.attributes["brightness"] == 255
    await call(hass, "light", "turn_off", eid)
    assert cam.rgb[0] == 0 and hass.states.get(eid).state == "off"
    await call(hass, "light", "turn_on", eid)                            # restores the last colour
    assert cam.rgb == [1, 255, 0, 128]
    assert cam.night_light == 0                                          # 0x7a2 never sent
    await unload(hass, entry)


async def test_no_night_light(hass: HomeAssistant, fake):
    """A camera that answers neither night-light GET gets no light, though its DEVINFO claims a colour one, and
    isn't asked again."""
    cam = fake.camera
    cam.model, cam.trailer = b"RM5766", bytes.fromhex("0001a6fa8100e700")
    cam.silent.add(0x7A0)
    from homeassistant.helpers import entity_registry as er
    reg = er.async_get(hass)
    old = reg.async_get_or_create("light", DOMAIN, f"{UID}_night_light")    # from an earlier version
    entry = await setup_entry(hass)
    assert 0x7A0 in cam.received and 0x7C6 in cam.received
    assert hass.states.get(f"light.{P}_night_light") is None and reg.async_get(old.entity_id) is None
    assert entry.runtime_data.night_light_kind == "none"
    assert entry.runtime_data._unread_reread is None                     # the timed-out GETs aren't retried
    cam.received.clear()
    await entry.runtime_data.async_refresh()                             # a full re-read
    assert 0x733 in cam.received and not {0x7A0, 0x7C6} & set(cam.received)
    await unload(hass, entry)


async def test_wifi_diagnostics(hass: HomeAssistant, fake):
    """Wi-Fi signal and internet access: read at connect, then polled every WIFI_POLL_S."""
    from custom_components.vtech_baby import manager as mgr_mod
    with patch.object(mgr_mod, "WIFI_POLL_S", 0.05):
        entry = await setup_entry(hass)
        assert hass.states.get(f"sensor.{P}_wi_fi_signal").state == "71"
        assert hass.states.get(f"binary_sensor.{P}_internet_access").state == "on"
        fake.camera.wifi = [40, 1, 0, 0, 7, 0, 3]                        # the WAN went away
        await wait_until(lambda: hass.states.get(f"binary_sensor.{P}_internet_access").state == "off")
        assert hass.states.get(f"sensor.{P}_wi_fi_signal").state == "40"
        await unload(hass, entry)


async def test_old_night_light_select_removed(hass: HomeAssistant):
    from homeassistant.helpers import entity_registry as er
    reg = er.async_get(hass)
    old = reg.async_get_or_create("select", DOMAIN, f"{UID}_night_light")
    entry = await setup_entry(hass)
    assert reg.async_get(old.entity_id) is None
    await unload(hass, entry)


async def test_param_and_state_pushes(hass: HomeAssistant, fake):
    entry = await setup_entry(hass)
    fake.push(0x7AC, i32(8, 1))                                    # LED disabled from the handset
    await wait_until(lambda: hass.states.get(f"switch.{P}_status_led").state == "off")
    fake.push(0x785, i32(1))
    await wait_until(lambda: hass.states.get(f"binary_sensor.{P}_night_vision_active").state == "on")
    fake.push(0x74F, i32(0))
    await wait_until(lambda: hass.states.get(f"binary_sensor.{P}_parent_unit").state == "off")
    await unload(hass, entry)


async def test_alerts_drive_event_and_auto_off(hass: HomeAssistant, fake):
    entry = await setup_entry(hass)
    m = entry.runtime_data
    assert m.event_timeout_s() == 75.0                             # interval 1 min + 15 s
    with patch.object(type(m), "event_timeout_s", lambda self: 0.2):
        fake.push(0x1FFF, event_report(0x01))
        await wait_until(lambda: hass.states.get(f"binary_sensor.{P}_motion").state == "on")
        ev = hass.states.get(f"event.{P}_alert")
        assert ev.attributes["event_type"] == "motion" and ev.attributes["self_triggered"] is False
        await wait_until(lambda: hass.states.get(f"binary_sensor.{P}_motion").state == "off")
        fake.push(0x1FFF, event_report(0x16))
        await wait_until(lambda: hass.states.get(f"event.{P}_alert").attributes["event_type"] == "too_hot")
        # Sound while a lullaby plays is self-triggered: event tagged, sound sensor stays off.
        fake.push(0x7AC, i32(1, 5))
        await wait_until(lambda: m.lullaby_playing)
        fake.push(0x1FFF, event_report(0x15))
        await wait_until(lambda: hass.states.get(f"event.{P}_alert").attributes["event_type"] == "sound")
        assert hass.states.get(f"event.{P}_alert").attributes["self_triggered"] is True
        assert hass.states.get(f"binary_sensor.{P}_sound").state == "off"
    await unload(hass, entry)


async def test_get_motion_events_service(hass: HomeAssistant, fake):
    from test_ops import event_page
    entry = await setup_entry(hass)
    t = dt.datetime(2026, 10, 5, 6, 0, 0, tzinfo=dt.UTC)
    fake.camera.event_pages = [event_page(1, 0, 1, [t])]
    r = await hass.services.async_call(DOMAIN, "get_motion_events", {"config_entry_id": entry.entry_id},
                                       blocking=True, return_response=True)
    assert r == {"events": [{"time": "2026-10-05T06:00:00+00:00", "event": 4, "status": 2}]}
    await unload(hass, entry)


async def test_reread_keeps_values_and_gives_up_on_stall(hass: HomeAssistant, fake):
    entry = await setup_entry(hass)
    m = entry.runtime_data
    m.session.request_timeout_s = 0.2
    fake.camera.silent |= {0x733, 0x7A0, 0x709, 0x713, 0x322}        # camera stops answering
    await m.async_refresh()
    assert hass.states.get(TEMP).state == "21"                        # kept, not unknown
    assert hass.states.get(f"select.{P}_resolution").state == "1080p"
    assert fake.sent_codes().count(0x7A0) == 2                        # setup read + one; then gave up
    assert 0x709 not in fake.sent_codes()[-3:]
    await unload(hass, entry)


async def test_module_panic_loses_the_session_and_reconnects(hass: HomeAssistant, fake):
    """A Rust panic in a module call fails that command, loses the session (its link is never used
    again) and reconnects on a new link."""
    from homeassistant.exceptions import HomeAssistantError
    entry = await setup_entry(hass)
    first = fake.link

    def panic(*_a, **_k):
        raise PanicException("test panic")
    first.exchange = panic
    with pytest.raises(HomeAssistantError, match="panicked"):
        await call(hass, "switch", "turn_off", f"switch.{P}_status_led")
    await wait_until(lambda: hass.states.get(TEMP).state == STATE_UNAVAILABLE)
    await wait_until(lambda: hass.states.get(TEMP).state == "21")
    assert fake.link is not first
    await wait_until(lambda: first.closed is not None)               # closed, never reused
    await unload(hass, entry)


async def test_a_new_module_asks_for_a_restart(hass: HomeAssistant, fake):
    """A different version installed since the module was loaded (an update without a restart) keeps the
    loaded one running and raises a Repairs issue."""
    from homeassistant.helpers import issue_registry as ir
    entry = await setup_entry(hass)
    assert ir.async_get(hass).async_get_issue(DOMAIN, "restart_required") is None
    fake.current = False
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, "restart_required") is not None
    assert hass.states.get(TEMP).state == "21"
    await unload(hass, entry)


# ── Camera ───────────────────────────────────────────────────────────────────
CAM = f"camera.{P}_live_view"


def camera_entity(hass):
    return hass.data["camera"].get_entity(CAM)


async def test_camera_entity_and_snapshot(hass: HomeAssistant, fake):
    pytest.importorskip("av")
    from fake_camera import clip, enable_live_view
    if not clip():
        pytest.skip("needs ffmpeg for the test clip")
    from homeassistant.components.camera import CameraEntityFeature, async_get_image

    enable_live_view(fake.camera)
    entry = await setup_entry(hass)
    st = hass.states.get(CAM)
    assert st.state == "idle"
    assert st.attributes["supported_features"] == CameraEntityFeature.STREAM
    live(hass)._grace_s = 0.2
    image = await async_get_image(hass, CAM)
    assert image.content_type == "image/jpeg" and image.content[:2] == b"\xff\xd8"
    await wait_until(lambda: live(hass)._thread is None)
    assert not fake.camera.streaming                              # started for the snapshot, stopped after
    await unload(hass, entry)


async def test_camera_stream_over_loopback(hass: HomeAssistant, fake, socket_enabled):
    av = pytest.importorskip("av")
    import io

    import aiohttp
    from fake_camera import clip, enable_live_view
    if not clip():
        pytest.skip("needs ffmpeg for the test clip")

    enable_live_view(fake.camera)
    entry = await setup_entry(hass)
    media = live(hass)
    media._grace_s = 0.2
    url = await camera_entity(hass).stream_source()
    h = hub(hass)
    assert url == f"http://127.0.0.1:{h.port}/{h.token}/{UID}.ts"
    async with aiohttp.ClientSession() as http:
        async with http.get(url.replace(h.token, "wrong")) as r:
            assert r.status == 404
        data = b""
        async with http.get(url) as r:
            assert r.status == 200 and r.headers["Content-Type"] == "video/mp2t"
            async for chunk in r.content.iter_chunked(65536):
                data += chunk
                if len(data) > 60_000:
                    break
            await wait_until(lambda: hass.states.get(CAM).state == "streaming")
    with av.open(io.BytesIO(data), format="mpegts") as c:
        assert sorted(s.type for s in c.streams) == ["audio", "video"]
    await wait_until(lambda: media._thread is None)                 # client gone → stopped after the grace
    assert not fake.camera.streaming and media.subscribers == 0
    await wait_until(lambda: hass.states.get(CAM).state == "idle")
    await hass.config_entries.async_reload(entry.entry_id)          # reload keeps the same URL
    await hass.async_block_till_done()
    assert await camera_entity(hass).stream_source() == url
    await unload(hass, entry)
    async with aiohttp.ClientSession() as http:                     # unloaded camera: 404, server stays
        async with http.get(url) as r:
            assert r.status == 404


async def test_camera_without_session_has_no_source(hass: HomeAssistant, fake):
    entry = await setup_entry(hass)
    fake.kill()
    await wait_until(lambda: hass.states.get(CAM).state == STATE_UNAVAILABLE)
    assert await camera_entity(hass).stream_source() is None
    await unload(hass, entry)


async def test_reload_while_streaming_is_prompt(hass: HomeAssistant, fake, socket_enabled):
    """A reload with a client mid-stream must not wait on that client (it hung ~2 min, 2026-10-06)."""
    pytest.importorskip("av")
    import time

    import aiohttp
    from fake_camera import clip, enable_live_view
    if not clip():
        pytest.skip("needs ffmpeg for the test clip")
    enable_live_view(fake.camera)
    entry = await setup_entry(hass)
    url = await camera_entity(hass).stream_source()
    got = asyncio.Event()

    async def client():
        async with aiohttp.ClientSession() as http, http.get(url) as r:
            async for _chunk in r.content.iter_chunked(65536):
                got.set()
    task = asyncio.create_task(client())
    await asyncio.wait_for(got.wait(), 10)
    t = time.monotonic()
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert time.monotonic() - t < 10
    await asyncio.wait_for(task, 10)                                 # the old stream ended for the client
    assert await camera_entity(hass).stream_source() == url
    await unload(hass, entry)


async def test_parent_unit_rereads_resolution_and_blocks_1080p(hass: HomeAssistant, fake):
    """The handset caps the camera to 720p and lifts it, live but unpushed: the select follows by
    re-reading after each parent-unit change, and refuses 1080p while the handset is on (kit 40)."""
    from homeassistant.exceptions import HomeAssistantError
    sel, cam = f"select.{P}_resolution", fake.camera
    with patch.object(mgr, "QUALITY_REREAD_S", (0.05, 0.05)):
        entry = await setup_entry(hass)
        fake.push(0x74F, i32(0))                                   # handset off (the fake starts on)
        await wait_until(lambda: hass.states.get(f"binary_sensor.{P}_parent_unit").state == "off")
        cam.quality = 1                                            # handset on: the camera caps itself
        fake.push(0x74F, i32(1))
        await wait_until(lambda: hass.states.get(sel).state == "720p")
        sent = len(fake.sent)
        with pytest.raises(HomeAssistantError, match="parent unit is on"):
            await call(hass, "select", "select_option", sel, option="1080p")
        assert 0x320 not in [c for c, _ in fake.sent[sent:]]       # nothing reached the camera
        cam.quality = 2                                            # handset off: the camera restores 1080p
        fake.push(0x74F, i32(0))
        await wait_until(lambda: hass.states.get(sel).state == "1080p")
        await unload(hass, entry)


# ── Speaker (talk-back) ──────────────────────────────────────────────────────
SPEAKER = f"media_player.{P}_speaker"


async def play(hass, url):
    await call(hass, "media_player", "play_media", SPEAKER, media_content_id=url, media_content_type="music")


async def test_speaker_plays_media_and_tags_its_own_sound(hass: HomeAssistant, fake):
    pytest.importorskip("av")
    from fake_camera import enable_live_view
    from test_talkback import serve, wav

    enable_live_view(fake.camera)
    entry = await setup_entry(hass)
    assert hass.states.get(SPEAKER).state == "idle"
    with serve({"/tone.wav": wav(0.6, rate=8000, channels=1)}) as base:
        task = hass.async_create_task(play(hass, f"{base}/tone.wav"))
        await wait_until(lambda: hass.states.get(SPEAKER).state == "playing")
        assert fake.camera.speaker_ch == 1
        fake.push(0x1FFF, event_report(0x15))                      # the camera hears its own speaker
        await wait_until(lambda: hass.states.get(f"event.{P}_alert").attributes.get("event_type") == "sound")
        assert hass.states.get(f"event.{P}_alert").attributes["self_triggered"] is True
        assert hass.states.get(f"binary_sensor.{P}_sound").state == "off"
        await asyncio.wait_for(task, 10)                           # returns once it has played
    assert hass.states.get(SPEAKER).state == "idle"
    assert 29 <= len(fake.uplink) <= 31 and fake.camera.speaker_ch is None
    await unload(hass, entry)


async def test_speaker_stop_and_unload_while_playing(hass: HomeAssistant, fake):
    pytest.importorskip("av")
    from fake_camera import enable_live_view
    from test_talkback import serve, wav

    enable_live_view(fake.camera)
    entry = await setup_entry(hass)
    with serve({"/long.wav": wav(30.0, rate=8000, channels=1)}) as base:
        task = hass.async_create_task(play(hass, f"{base}/long.wav"))
        await wait_until(lambda: hass.states.get(SPEAKER).state == "playing")
        await call(hass, "media_player", "media_stop", SPEAKER)
        await asyncio.wait_for(task, 10)                           # a stopped play_media just returns
        assert hass.states.get(SPEAKER).state == "idle" and fake.camera.speaker_ch is None

        hass.async_create_task(play(hass, f"{base}/long.wav"))
        await wait_until(lambda: hass.states.get(SPEAKER).state == "playing")
        closed = fake.talks_closed
        await unload(hass, entry)
    assert fake.talks_closed == closed + 1 and fake.camera.speaker_ch is None


async def test_speaker_bad_media(hass: HomeAssistant, fake):
    pytest.importorskip("av")
    from homeassistant.exceptions import HomeAssistantError
    from test_talkback import serve

    entry = await setup_entry(hass)
    sent = len(fake.sent)
    with serve({"/text": b"not audio " * 100}) as base:
        with pytest.raises(HomeAssistantError, match="can't play the media"):
            await play(hass, f"{base}/text")
    assert 0x350 not in [c for c, _ in fake.sent[sent:]] and hass.states.get(SPEAKER).state == "idle"
    await unload(hass, entry)


async def test_speaker_ends_when_the_link_dies(hass: HomeAssistant, fake):
    pytest.importorskip("av")
    from homeassistant.exceptions import HomeAssistantError
    from fake_camera import enable_live_view
    from test_talkback import serve, wav

    enable_live_view(fake.camera)
    entry = await setup_entry(hass)
    with serve({"/long.wav": wav(30.0, rate=8000, channels=1)}) as base:
        task = hass.async_create_task(play(hass, f"{base}/long.wav"))
        await wait_until(lambda: hass.states.get(SPEAKER).state == "playing")
        fake.kill()
        with pytest.raises(HomeAssistantError, match="talk-back stopped"):
            await asyncio.wait_for(task, 10)
    assert hass.states.get(SPEAKER).state in ("idle", STATE_UNAVAILABLE)
    await unload(hass, entry)


def lullaby_sends(fake, since=0):
    return [struct.unpack("<ii", p)[1] for c, p in fake.sent[since:] if c == 0x735]


async def test_speaker_lullabies(hass: HomeAssistant, fake):
    entry = await setup_entry(hass)
    st = hass.states.get(SPEAKER)
    assert st.state == "idle" and "Brahms' Lullaby" in st.attributes["source_list"]
    await call(hass, "media_player", "select_source", SPEAKER, source="Brahms' Lullaby")
    st = hass.states.get(SPEAKER)
    assert st.state == "playing" and st.attributes["source"] == "Brahms' Lullaby"
    assert st.attributes["media_title"] == "Brahms' Lullaby" and fake.camera.params[1] == 5
    fake.push(0x7AC, i32(1, 3))                                    # changed on the handset
    await wait_until(lambda: hass.states.get(SPEAKER).attributes.get("source") == "Hot Cross Buns")
    await call(hass, "media_player", "media_stop", SPEAKER)
    assert hass.states.get(SPEAKER).state == "idle" and fake.camera.params[1] == -1
    fake.push(0x7AC, i32(1, 0))                                    # Play All, from the handset
    await wait_until(lambda: hass.states.get(SPEAKER).attributes.get("source") == "Play All")
    fake.push(0x7AC, i32(1, -1))                                   # the lullaby timer ran out
    await wait_until(lambda: hass.states.get(SPEAKER).state == "idle")
    with pytest.raises(Exception, match="unknown lullaby"):
        await call(hass, "media_player", "select_source", SPEAKER, source="Baa Baa Black Sheep")
    await unload(hass, entry)


async def test_speaker_volume(hass: HomeAssistant, fake):
    entry = await setup_entry(hass)
    assert hass.states.get(SPEAKER).attributes["volume_level"] == 1.0  # 5 of 5
    await call(hass, "media_player", "volume_set", SPEAKER, volume_level=0.4)
    assert fake.camera.params[5] == 2 and hass.states.get(SPEAKER).attributes["volume_level"] == 0.4
    await call(hass, "media_player", "volume_down", SPEAKER)
    assert fake.camera.params[5] == 1
    await call(hass, "media_player", "volume_up", SPEAKER)
    await call(hass, "media_player", "volume_up", SPEAKER)
    assert fake.camera.params[5] == 3
    fake.push(0x7AC, i32(0x14, 4))                                 # changed on the handset
    await wait_until(lambda: hass.states.get(SPEAKER).attributes["volume_level"] == 0.8)
    assert fake.camera.params[3] == 1800 and fake.camera.params[7] == 1234     # the rest is kept
    await unload(hass, entry)


@pytest.mark.parametrize("announce", [False, True])
async def test_media_stops_a_lullaby_and_an_announcement_resumes_it(hass: HomeAssistant, fake, announce):
    pytest.importorskip("av")
    from fake_camera import enable_live_view
    from test_talkback import serve, wav

    enable_live_view(fake.camera)
    entry = await setup_entry(hass)
    await call(hass, "media_player", "select_source", SPEAKER, source="Crickets")
    sent = len(fake.sent)
    with serve({"/tone.wav": wav(0.3, rate=8000, channels=1)}) as base:
        await call(hass, "media_player", "play_media", SPEAKER, media_content_id=f"{base}/tone.wav",
                   media_content_type="music", announce=announce)
    codes = [c for c, _ in fake.sent[sent:]]
    assert codes.index(0x735) < codes.index(0x350)                 # stopped before talking
    if announce:
        assert lullaby_sends(fake, sent) == [-1, 7]
        assert hass.states.get(SPEAKER).attributes["source"] == "Crickets"
    else:
        assert lullaby_sends(fake, sent) == [-1]
        assert hass.states.get(SPEAKER).state == "idle"
    await unload(hass, entry)


async def test_choosing_a_lullaby_stops_media(hass: HomeAssistant, fake):
    pytest.importorskip("av")
    from fake_camera import enable_live_view
    from test_talkback import serve, wav

    enable_live_view(fake.camera)
    entry = await setup_entry(hass)
    with serve({"/long.wav": wav(30.0, rate=8000, channels=1)}) as base:
        task = hass.async_create_task(play(hass, f"{base}/long.wav"))
        await wait_until(lambda: hass.states.get(SPEAKER).attributes.get("media_title") == "Talk-back")
        await call(hass, "media_player", "select_source", SPEAKER, source="Birds")
        await asyncio.wait_for(task, 10)
    st = hass.states.get(SPEAKER)
    assert st.attributes["source"] == "Birds" and fake.camera.speaker_ch is None and not entry.runtime_data.talking
    await unload(hass, entry)


# ── Review fixes: unanswered password checks, a session lost during the read, unread fields ──
SILENT = LinkError("av_auth_failed", "dtls_silent", -20009)


async def test_setup_unanswered_password_check_is_retried_before_reauth(hass: HomeAssistant, fake):
    fake.connect_error = SILENT
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert len(fake.connects) == 3
    assert any(f["context"]["source"] == "reauth" for f in hass.config_entries.flow.async_progress())


async def test_one_unanswered_password_check_on_reconnect_is_not_reauth(hass: HomeAssistant, fake):
    entry = await setup_entry(hass)
    connect = fake.connect

    def once(*a, **k):
        fake.connect = connect
        raise SILENT
    fake.connect = once
    fake.kill()
    await wait_until(lambda: entry.runtime_data.failures == 1)
    await wait_until(lambda: hass.states.get(TEMP).state == "21")
    assert not any(f["context"]["source"] == "reauth" for f in hass.config_entries.flow.async_progress())
    await unload(hass, entry)


async def test_repeated_unanswered_password_checks_on_reconnect_start_reauth(hass: HomeAssistant, fake):
    entry = await setup_entry(hass)
    before = len(fake.connects)
    fake.connect_error = SILENT
    fake.kill()
    await wait_until(lambda: any(f["context"]["source"] == "reauth"
                                 for f in hass.config_entries.flow.async_progress()))
    assert len(fake.connects) - before == 3
    await unload(hass, entry)


async def test_session_lost_during_the_first_read_is_a_failed_connect(hass: HomeAssistant, fake):
    real = mgr._connect_and_read

    def lost_after_read(session, previous, kind=None):
        out = real(session, previous, kind)
        fake.kill()
        while session.connected:
            time.sleep(0.01)
        return out
    with patch.object(mgr, "_connect_and_read", lost_after_read):
        entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    await wait_until(lambda: fake.link.closed is not None and fake.link.close_calls == 1)
    await unload(hass, entry)


async def test_fields_a_read_timed_out_on_are_read_again(hass: HomeAssistant, fake):
    entry = await setup_entry(hass)
    m = entry.runtime_data
    m.session.request_timeout_s = 0.2
    fake.camera.silent |= {0x733, 0x7A0}                              # camera stops answering
    with patch.object(mgr, "UNREAD_REREAD_S", (0.3,)):
        await m.async_refresh()
        assert 0x709 not in fake.sent_codes()[-2:]                    # skipped
        before = fake.sent_codes().count(0x709)
        fake.camera.silent.clear()
        await wait_until(lambda: fake.sent_codes().count(0x709) == before + 1)
        await wait_until(lambda: m._unread_reread.done())
    assert hass.states.get(TEMP).state == "21"
    await unload(hass, entry)


# ── Enhanced security (enhanced.py, docs/enhanced-opt-in.md) ─────────────────
import threading

from homeassistant.components.repairs import repairs_flow_manager
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component

from custom_components.vtech_baby.const import (
    ISSUE_ENHANCED_AVAILABLE,
    ISSUE_ENHANCED_FAILED,
    ISSUE_PARENT_NOT_BACK,
)

KEY = provision.derive_authkey(entry_data()[CONF_AV_PASSWORD])


@pytest.fixture(autouse=True)
def quick_enhanced():
    with patch.object(mgr, "ENHANCED_RETRY_S", 0.05), patch.object(mgr, "ENHANCED_VERIFY_S", 1.0), \
         patch.object(mgr, "PARENT_RECONNECT_S", 0.3), patch.object(mgr, "PARENT_CHECK_S", 0.05):
        yield


async def plain_entry(hass, fake):
    fake.plain_camera = True
    return await setup_entry(hass, data={**entry_data(), CONF_PLAIN: True, CONF_AUTHKEY: ""})


def camera_switches(fake, *, key_matches=True):
    """The camera takes the switch: from now on it wants a key (ours, or another one), and it restarts its
    sessions just after replying."""
    def activate():
        fake.plain_camera = False
        if not key_matches:
            fake.connect_error = LinkError("iotc_rejected", "auth_key", -68)
        links = list(fake.opened)
        threading.Timer(0.05, lambda: [link.kill() for link in links]).start()
    fake.camera.on_activate = activate


def issue(hass, kind, entry):
    return ir.async_get(hass).async_get_issue(DOMAIN, kind.format(entry.entry_id))


async def configure(hass, r, data=None):
    return await hass.config_entries.flow.async_configure(r["flow_id"], data)


async def reconfigure_to_enhanced(hass, entry):
    r = await entry.start_reconfigure_flow(hass)
    assert r["menu_options"] == ["update_qr", "update_manual", "enhanced"]
    r = await configure(hass, r, {"next_step_id": "enhanced"})
    assert r["type"] is FlowResultType.FORM and r["step_id"] == "enhanced"
    assert r["description_placeholders"]["firmware"] == "4.2.5.9"
    return r


async def up_to_switch(hass, r, configure=configure, parent="supported"):
    """From the intro: the parent and confirmation steps; returns the progress result."""
    r = await configure(hass, r, {})
    assert r["step_id"] == "enhanced_parent"
    r = await configure(hass, r, {"parent": parent})
    assert r["step_id"] == "enhanced_confirm"
    r = await configure(hass, r, {"can_repair": False})
    assert r["errors"] == {"can_repair": "must_confirm"}
    r = await configure(hass, r, {"can_repair": True})
    assert r["type"] is FlowResultType.SHOW_PROGRESS and r["step_id"] == "enhanced_run"
    return r


async def through_to_switch(hass, r, configure=configure, parent="supported"):
    """From the intro to the switch's result."""
    r = await up_to_switch(hass, r, configure, parent)
    await hass.async_block_till_done()
    return await configure(hass, r)


def sent_after_switch(fake):
    """Opcodes sent on links opened after the one that carried the switch."""
    first = next(i for i, link in enumerate(fake.opened) if 0x7EF in [c for c, _ in link.sent])
    return [c for link in fake.opened[first + 1:] for c, _ in link.sent]


async def test_plain_camera_is_offered_enhanced_security(hass: HomeAssistant, fake):
    entry = await plain_entry(hass, fake)
    offer = issue(hass, ISSUE_ENHANCED_AVAILABLE, entry)
    assert offer is not None and offer.is_fixable and offer.data == {"entry_id": entry.entry_id}
    await unload(hass, entry)


async def test_no_offer_for_an_enhanced_camera_or_firmware_without_it(hass: HomeAssistant, fake):
    entry = await setup_entry(hass)
    assert issue(hass, ISSUE_ENHANCED_AVAILABLE, entry) is None
    r = await entry.start_reconfigure_flow(hass)
    assert r["menu_options"] == ["update_qr", "update_manual"]
    await unload(hass, entry)
    await hass.config_entries.async_remove(entry.entry_id)
    fake.camera.trailer = bytes.fromhex("0001b6f08000c800")      # firmware without enhanced security
    entry = await plain_entry(hass, fake)
    assert issue(hass, ISSUE_ENHANCED_AVAILABLE, entry) is None
    await unload(hass, entry)


async def test_an_ignored_offer_stays_ignored_across_reconnects(hass: HomeAssistant, fake):
    entry = await plain_entry(hass, fake)
    ir.async_ignore_issue(hass, DOMAIN, ISSUE_ENHANCED_AVAILABLE.format(entry.entry_id), True)
    fake.kill()
    await wait_until(lambda: len(fake.opened) == 2 and entry.runtime_data.session is not None)
    offer = issue(hass, ISSUE_ENHANCED_AVAILABLE, entry)
    assert offer is not None and offer.dismissed_version is not None
    await unload(hass, entry)


async def test_reconfigure_switches_to_enhanced(hass: HomeAssistant, fake):
    entry = await plain_entry(hass, fake)
    camera_switches(fake)
    r = await through_to_switch(hass, await reconfigure_to_enhanced(hass, entry))
    assert r["type"] is FlowResultType.ABORT and r["reason"] == "enhanced_enabled"
    assert 0x7EF in [c for link in fake.opened for c, _ in link.sent]
    assert (entry.data[CONF_PLAIN], entry.data[CONF_AUTHKEY]) == (False, KEY)
    assert issue(hass, ISSUE_ENHANCED_AVAILABLE, entry) is None
    await wait_until(lambda: hass.states.get(f"sensor.{P}_security_mode").state == "enhanced")
    assert (fake.connects[-1]["plain"], fake.connects[-1]["authkey"]) == (False, KEY)
    await wait_until(lambda: sent_after_switch(fake).count(0x75A) >= 2)   # the reconnect's read, then the check
    await asyncio.sleep(0.1)
    assert issue(hass, ISSUE_PARENT_NOT_BACK, entry) is None
    await unload(hass, entry)


async def test_the_handset_must_be_connected_during_the_switch(hass: HomeAssistant, fake):
    entry = await plain_entry(hass, fake)
    fake.camera.parent = 0
    r = await reconfigure_to_enhanced(hass, entry)
    r = await configure(hass, r, {})
    r = await configure(hass, r, {"parent": "accept_risk"})
    assert r["step_id"] == "enhanced_parent" and r["errors"] == {"base": "parent_not_connected"}
    r = await configure(hass, r, {"parent": "none"})                # no handset: nothing to check
    assert r["step_id"] == "enhanced_confirm"
    assert 0x7EF not in [c for link in fake.opened for c, _ in link.sent]
    await unload(hass, entry)


async def test_a_handset_that_does_not_come_back_is_reported(hass: HomeAssistant, fake):
    entry = await plain_entry(hass, fake)
    camera_switches(fake)
    switch = fake.camera.on_activate

    def handset_gone():
        switch()
        fake.camera.parent = 0
    fake.camera.on_activate = handset_gone
    r = await through_to_switch(hass, await reconfigure_to_enhanced(hass, entry))
    assert r["reason"] == "enhanced_enabled"
    await wait_until(lambda: issue(hass, ISSUE_PARENT_NOT_BACK, entry) is not None)
    fake.push(0x74F, i32(1))                                       # the handset connects again
    await wait_until(lambda: issue(hass, ISSUE_PARENT_NOT_BACK, entry) is None)
    await unload(hass, entry)


async def test_a_camera_that_does_not_switch_is_left_plain(hass: HomeAssistant, fake):
    entry = await plain_entry(hass, fake)
    fake.camera.silent.add(0x7EF)
    r = await through_to_switch(hass, await reconfigure_to_enhanced(hass, entry))
    assert r["type"] is FlowResultType.ABORT and r["reason"] == "enhanced_still_plain"
    assert (entry.data[CONF_PLAIN], entry.data[CONF_AUTHKEY]) == (True, "")
    assert issue(hass, ISSUE_ENHANCED_AVAILABLE, entry) is not None
    await unload(hass, entry)


async def test_a_camera_keyed_to_another_password_is_reported_locked_out(hass: HomeAssistant, fake):
    entry = await plain_entry(hass, fake)
    camera_switches(fake, key_matches=False)
    r = await through_to_switch(hass, await reconfigure_to_enhanced(hass, entry))
    assert r["type"] is FlowResultType.ABORT and r["reason"] == "enhanced_locked_out"
    failed = issue(hass, ISSUE_ENHANCED_FAILED, entry)
    assert failed is not None and failed.translation_key == "enhanced_locked_out"
    await unload(hass, entry)


async def test_closing_the_dialog_leaves_the_switch_running(hass: HomeAssistant, fake):
    entry = await plain_entry(hass, fake)
    camera_switches(fake, key_matches=False)
    r = await up_to_switch(hass, await reconfigure_to_enhanced(hass, entry))
    hass.config_entries.flow.async_abort(r["flow_id"])            # the user closes the dialog
    await wait_until(lambda: issue(hass, ISSUE_ENHANCED_FAILED, entry) is not None)
    assert issue(hass, ISSUE_ENHANCED_FAILED, entry).translation_key == "enhanced_locked_out"
    await unload(hass, entry)


async def test_no_answer_after_the_switch_is_reported_until_the_camera_connects(hass: HomeAssistant, fake):
    entry = await plain_entry(hass, fake)
    camera_switches(fake)
    switch = fake.camera.on_activate

    def then_gone():
        switch()
        fake.fail_connect(-13)
    fake.camera.on_activate = then_gone
    r = await through_to_switch(hass, await reconfigure_to_enhanced(hass, entry))
    assert r["type"] is FlowResultType.ABORT and r["reason"] == "enhanced_unknown"
    assert issue(hass, ISSUE_ENHANCED_FAILED, entry).translation_key == "enhanced_unknown"
    fake.heal()
    await wait_until(lambda: issue(hass, ISSUE_ENHANCED_FAILED, entry) is None)
    assert hass.states.get(f"sensor.{P}_security_mode").state == "enhanced"
    await unload(hass, entry)


async def test_a_late_switch_without_a_reply_counts(hass: HomeAssistant, fake):
    """No reply to 0x7ef: a plain answer isn't final before the deadline (kit 09 §3)."""
    entry = await plain_entry(hass, fake)
    fake.camera.silent.add(0x7EF)
    r = await up_to_switch(hass, await reconfigure_to_enhanced(hass, entry))
    await asyncio.sleep(0.3)
    links = list(fake.opened)
    fake.plain_camera = False                                      # the camera switches late
    for link in links:
        link.kill()
    await hass.async_block_till_done()
    r = await configure(hass, r)
    assert r["reason"] == "enhanced_enabled"
    assert (entry.data[CONF_PLAIN], entry.data[CONF_AUTHKEY]) == (False, KEY)
    await unload(hass, entry)


async def test_a_handset_gone_before_the_switch_stops_it(hass: HomeAssistant, fake):
    entry = await plain_entry(hass, fake)
    r = await reconfigure_to_enhanced(hass, entry)
    r = await configure(hass, r, {})
    r = await configure(hass, r, {"parent": "supported"})
    fake.camera.parent = 0                                         # switched off while reading the last page
    r = await configure(hass, r, {"can_repair": True})
    if r["type"] is FlowResultType.SHOW_PROGRESS:                   # a quick refusal can skip the spinner
        await hass.async_block_till_done()
        r = await configure(hass, r)
    assert r["type"] is FlowResultType.ABORT and r["reason"] == "enhanced_parent_not_connected"
    assert 0x7EF not in [c for link in fake.opened for c, _ in link.sent]
    assert entry.data[CONF_PLAIN] is True
    await unload(hass, entry)


async def test_removing_the_entry_drops_its_issues(hass: HomeAssistant, fake):
    assert await async_setup_component(hass, "repairs", {})
    entry = await plain_entry(hass, fake)
    offer = ISSUE_ENHANCED_AVAILABLE.format(entry.entry_id)
    ir.async_create_issue(hass, DOMAIN, ISSUE_ENHANCED_FAILED.format(entry.entry_id), is_fixable=False,
                          is_persistent=True, severity=ir.IssueSeverity.ERROR, translation_key="enhanced_unknown")
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert issue(hass, ISSUE_ENHANCED_AVAILABLE, entry) is None and issue(hass, ISSUE_ENHANCED_FAILED, entry) is None
    # An offer that outlived its entry anyway ends cleanly when fixed.
    ir.async_create_issue(hass, DOMAIN, offer, is_fixable=True, is_persistent=False,
                          severity=ir.IssueSeverity.WARNING, translation_key="enhanced_available",
                          data={"entry_id": entry.entry_id})
    r = await repairs_flow_manager(hass).async_init(DOMAIN, data={"issue_id": offer})
    assert r["type"] is FlowResultType.ABORT and r["reason"] == "entry_removed"
    assert issue(hass, ISSUE_ENHANCED_AVAILABLE, entry) is None


async def test_firmware_without_enhanced_security_is_not_offered_the_switch(hass: HomeAssistant, fake):
    fake.camera.trailer = bytes.fromhex("0001b6f08000c800")
    entry = await plain_entry(hass, fake)
    assert issue(hass, ISSUE_ENHANCED_AVAILABLE, entry) is None
    r = await entry.start_reconfigure_flow(hass)
    assert r["menu_options"] == ["update_qr", "update_manual"]          # not offered
    await unload(hass, entry)


async def test_any_model_whose_firmware_supports_enhanced_security_is_offered_the_switch(hass: HomeAssistant, fake):
    fake.camera.model = b"RM5766"
    entry = await plain_entry(hass, fake)
    assert issue(hass, ISSUE_ENHANCED_AVAILABLE, entry) is not None
    r = await configure(hass, await reconfigure_to_enhanced(hass, entry), {})
    assert r["step_id"] == "enhanced_parent"
    await unload(hass, entry)


async def test_firmware_that_does_not_say_needs_the_owner_to_vouch_for_the_camera(hass: HomeAssistant, fake):
    fake.camera.trailer = b""
    entry = await plain_entry(hass, fake)
    assert issue(hass, ISSUE_ENHANCED_AVAILABLE, entry) is None
    r = await entry.start_reconfigure_flow(hass)
    r = await configure(hass, r, {"next_step_id": "enhanced"})
    r = await configure(hass, r, {})
    assert r["step_id"] == "enhanced_camera"
    r = await configure(hass, r, {"prior_enhanced": False})
    assert r["type"] is FlowResultType.ABORT and r["reason"] == "enhanced_camera_unsupported"
    r = await entry.start_reconfigure_flow(hass)
    r = await configure(hass, r, {"next_step_id": "enhanced"})
    r = await configure(hass, r, {})
    r = await configure(hass, r, {"prior_enhanced": True})
    assert r["step_id"] == "enhanced_parent"
    await unload(hass, entry)


async def test_the_repairs_offer_runs_the_same_switch(hass: HomeAssistant, fake):
    assert await async_setup_component(hass, "repairs", {})
    entry = await plain_entry(hass, fake)
    camera_switches(fake)
    flows = repairs_flow_manager(hass)
    r = await flows.async_init(DOMAIN, data={"issue_id": ISSUE_ENHANCED_AVAILABLE.format(entry.entry_id)})
    assert r["type"] is FlowResultType.FORM and r["step_id"] == "enhanced"

    async def fix(hass, r, data=None):
        return await flows.async_configure(r["flow_id"], data)
    r = await through_to_switch(hass, r, configure=fix, parent="none")
    assert r["type"] is FlowResultType.FORM and r["step_id"] == "enhanced_enabled"
    r = await fix(hass, r, {})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    assert (entry.data[CONF_PLAIN], entry.data[CONF_AUTHKEY]) == (False, KEY)
    assert issue(hass, ISSUE_ENHANCED_AVAILABLE, entry) is None
    await unload(hass, entry)


# ── Pairing mode: the camera takes only the factory default for a few minutes ──
def reauth_started(hass):
    return any(f["context"]["source"] == "reauth" for f in hass.config_entries.flow.async_progress())


def factory_logins(fake):
    return [c for c in fake.connects if c["password"] == provision.FACTORY_AV_PASSWORD]


@pytest.fixture
def quick_pairing_retry():
    with patch.object(mgr, "PAIRING_MODE_RETRY_S", 0.05):
        yield


async def test_pairing_mode_on_reconnect_is_waited_out(hass: HomeAssistant, fake, quick_pairing_retry):
    """A camera in pairing mode refuses the stored password; Home Assistant checks the factory default is
    taken, closes that session unused, and retries until pairing mode ends, without asking for credentials."""
    entry = await setup_entry(hass)
    opened = len(fake.opened)
    fake.pairing_mode = True
    fake.kill()
    await wait_until(lambda: entry.runtime_data.failures >= 3)
    assert not reauth_started(hass)
    probes = factory_logins(fake)
    assert probes and all(c["plain"] and c["account"] == "admin" for c in probes)
    probe_links = fake.opened[opened:]                              # the only logins pairing mode takes
    assert probe_links and all(link.closed and not link.sent for link in probe_links)
    assert "pairing mode" in entry.runtime_data.last_error
    fake.pairing_mode = False
    await wait_until(lambda: hass.states.get(TEMP).state == "21")
    assert not reauth_started(hass)
    assert entry.data[CONF_PLAIN] is False                          # still enhanced
    assert mgr.DATA_PAIRING_SINCE not in hass.data or entry.entry_id not in hass.data[mgr.DATA_PAIRING_SINCE]
    await unload(hass, entry)


async def test_pairing_mode_that_lasts_starts_reauth(hass: HomeAssistant, fake, quick_pairing_retry):
    """A camera that keeps taking only the factory default is not coming back to the stored password."""
    entry = await setup_entry(hass)
    with patch.object(mgr, "PAIRING_MODE_GRACE_S", 0.3):
        fake.pairing_mode = True
        fake.kill()
        await wait_until(lambda: reauth_started(hass))
    assert entry.runtime_data.failures >= 2
    await unload(hass, entry)


async def test_setup_in_pairing_mode_retries(hass: HomeAssistant, fake):
    fake.pairing_mode = True
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert not reauth_started(hass)
    assert entry.entry_id in hass.data[mgr.DATA_PAIRING_SINCE]
    await unload(hass, entry)


async def test_setup_in_pairing_mode_past_the_grace_starts_reauth(hass: HomeAssistant, fake):
    fake.pairing_mode = True
    hass.data[mgr.DATA_PAIRING_SINCE] = {}
    entry = MockConfigEntry(domain=DOMAIN, title="VTECH_5754_test", unique_id=UID, data=entry_data(), version=2)
    entry.add_to_hass(hass)
    hass.data[mgr.DATA_PAIRING_SINCE][entry.entry_id] = time.monotonic() - mgr.PAIRING_MODE_GRACE_S - 1
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert reauth_started(hass)


async def test_a_refused_plain_password_still_starts_reauth(hass: HomeAssistant, fake):
    """A plain camera that refuses the stored password and the factory default has a new password."""
    fake.plain_camera = True
    entry = await setup_entry(hass, data={**entry_data(), CONF_PLAIN: True, CONF_AUTHKEY: ""})
    fake.connect_error = LinkError("av_auth_failed", "login_rejected:3", -20009)
    fake.kill()
    await wait_until(lambda: reauth_started(hass))
    assert factory_logins(fake)                                     # pairing mode was ruled out first
    await unload(hass, entry)


async def test_flow_in_pairing_mode_says_so(hass: HomeAssistant, fake):
    fake.pairing_mode = True
    r = await start(hass)
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_QR: QR})
    shown = failed(r, "user", "pairing mode", "three minutes")
    assert "Compatibility report" not in shown


async def test_a_second_pairing_mode_gets_the_full_grace(hass: HomeAssistant, fake, quick_pairing_retry):
    """Pairing mode, then the camera off the network for longer than the grace, then pairing mode again:
    the second episode is waited out too."""
    entry = await setup_entry(hass)
    with patch.object(mgr, "PAIRING_MODE_GRACE_S", 0.5):
        fake.pairing_mode = True
        fake.kill()
        await wait_until(lambda: entry.entry_id in hass.data.get(mgr.DATA_PAIRING_SINCE, {}))
        fake.fail_connect(-13)
        await wait_until(lambda: entry.entry_id not in hass.data[mgr.DATA_PAIRING_SINCE])
        await asyncio.sleep(0.6)
        fake.heal()
        before = len(factory_logins(fake))
        await wait_until(lambda: len(factory_logins(fake)) > before)
        assert not reauth_started(hass)
    fake.pairing_mode = False
    await wait_until(lambda: hass.states.get(TEMP).state == "21")
    await unload(hass, entry)


async def test_no_factory_login_for_a_refused_key(hass: HomeAssistant, fake):
    """An enhanced camera refusing the key is not pairing mode: no default-password login."""
    fake.fail_connect(-68)
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.SETUP_ERROR and not factory_logins(fake)


async def test_no_factory_login_when_the_stored_password_is_the_default(hass: HomeAssistant, fake):
    fake.plain_camera = True
    fake.connect_error = LinkError("av_auth_failed", "login_rejected:3", -20009)
    data = {**entry_data(), CONF_PLAIN: True, CONF_AUTHKEY: "", CONF_AV_PASSWORD: provision.FACTORY_AV_PASSWORD}
    entry = await setup_entry(hass, data=data)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert len(fake.connects) == 1


async def test_a_failed_factory_login_other_than_a_refusal_is_not_reauth(hass: HomeAssistant, fake):
    """The default-password login fails for another reason (no free session): retry, don't ask."""
    fake.pairing_mode = True
    connect = fake.connect

    def busy(*a, **k):
        if k.get("plain") and a[2] == provision.FACTORY_AV_PASSWORD:
            raise LinkError("iotc_rejected", "max_sessions", -48)
        return connect(*a, **k)
    fake.connect = busy
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert not reauth_started(hass)
    await unload(hass, entry)


async def test_a_panic_in_the_factory_login_is_not_reauth(hass: HomeAssistant, fake):
    fake.pairing_mode = True
    connect = fake.connect

    def panics(*a, **k):
        if k.get("plain") and a[2] == provision.FACTORY_AV_PASSWORD:
            raise PanicException("boom")
        return connect(*a, **k)
    fake.connect = panics
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert not reauth_started(hass)
    await unload(hass, entry)


async def test_a_panic_closing_the_factory_login_still_means_pairing_mode(hass: HomeAssistant, fake):
    fake.pairing_mode = True
    connect = fake.connect

    def close_panics(*a, **k):
        link = connect(*a, **k)

        def close():
            raise PanicException("boom")
        link.close = close
        return link
    fake.connect = close_panics
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.entry_id in hass.data[mgr.DATA_PAIRING_SINCE]
    await unload(hass, entry)


async def test_pairing_mode_is_logged_once_per_episode(hass: HomeAssistant, fake, quick_pairing_retry, caplog):
    entry = await setup_entry(hass)
    fake.pairing_mode = True
    fake.kill()
    await wait_until(lambda: entry.runtime_data.failures >= 3)
    assert caplog.text.count("the camera is in pairing mode; waiting") == 1
    await unload(hass, entry)


# ── Pan and tilt (button.py) ──────────────────────────────────────────────────
MOVE_BUTTONS = {"pan_left": 3, "pan_right": 6, "tilt_up": 1, "tilt_down": 2}
PAN_TILT = bytes.fromhex("0001a6f88100c900")              # DEVINFO @48..55 of a pan-tilt camera


async def test_movement_buttons_move_one_step_then_stop(hass: HomeAssistant, fake):
    from custom_components.vtech_baby import button
    fake.camera.model, fake.camera.trailer = b"RM5764V2", PAN_TILT
    fake.camera.silent.add(0x7A0)                                    # no night-light
    entry = await setup_entry(hass)
    with patch.object(button, "MOVE_STEP_S", 0.01):
        for key, control in MOVE_BUTTONS.items():
            fake.camera.moves.clear()
            await call(hass, "button", "press", f"button.{P}_{key}")
            assert fake.camera.moves == [(control, 4), (0, 0)]
    await unload(hass, entry)


async def test_movement_buttons_are_disabled_unless_devinfo_reports_movement(hass: HomeAssistant, fake):
    from homeassistant.helpers import entity_registry as er
    entry = await setup_entry(hass)
    reg = er.async_get(hass)
    for key in MOVE_BUTTONS:
        entity_id = reg.async_get_entity_id("button", DOMAIN, f"{UID}_{key}")
        assert reg.async_get(entity_id).disabled_by is er.RegistryEntryDisabler.INTEGRATION
        assert hass.states.get(entity_id) is None
    assert fake.camera.moves == []
    await unload(hass, entry)


@pytest.mark.parametrize(("model", "trailer", "moves"), [
    ("RM5754", "0001a6f88100c900", True),         # DEVINFO says pan-tilt, whatever the model
    ("RM5764", "0001b6f08100c800", False),        # DEVINFO says fixed
    ("RM5756", "0001a6f28100ef00", False),
    # Firmware whose DEVINFO doesn't say.
    ("RM5764", "0001a6100000c900", False), ("RM5766", "0001b6640000e700", False), ("RM5764V2", "", False),
])
def test_movement_follows_devinfo(model, trailer, moves):
    from custom_components.vtech_baby import button
    from custom_components.vtech_baby.vtech_lan import ops
    r = model.encode().ljust(16, b"\0") + bytes(16) + bytes(16) + bytes.fromhex(trailer)
    assert button.moves(ops.dec_devinfo(r)) is moves
    assert button.moves(None) is False
