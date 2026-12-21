"""CameraManager: owns one camera session, keeps its state cache, reconnects, and feeds entities.

Runtime rules: docs/vtech-lan-kit/docs/90-ha-runtime.md.
- The native module is loaded once per process by the hub (`vtech_lan/hub.py`), which hands out the
  sessions and runs each camera's live view and talk-back.
- Every session call runs in the executor; pushes arrive on the session's reader thread and are
  marshalled to the event loop with `call_soon_threadsafe`.
- Pushes drive state (`local_push`); a full re-read happens on every (re)connect, and what it times
  out on is read again later.
- After a lost session or a failed connect, reconnect with backoff 10 s → 5 min.
"""
from __future__ import annotations

import asyncio
import dataclasses
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any, Callable

from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import (
    AUTH_UNANSWERED_TRIES,
    CONF_ACCOUNT,
    CONF_AUTHKEY,
    CONF_AV_PASSWORD,
    CONF_PLAIN,
    CONF_UID,
    DOMAIN,
    ENHANCED_RETRY_S,
    ENHANCED_VERIFY_S,
    ISSUE_ENHANCED_AVAILABLE,
    ISSUE_ENHANCED_FAILED,
    ISSUE_PARENT_NOT_BACK,
    ISSUE_RESTART_REQUIRED,
    KEEPALIVE_S,
    NOTIFY_INTERVAL_S,
    PAIRING_MODE_GRACE_S,
    PAIRING_MODE_RETRY_S,
    PARENT_CHECK_S,
    PARENT_RECONNECT_S,
    QUALITY_REREAD_S,
    RECONNECT_MAX_S,
    RECONNECT_MIN_S,
    RECOVERY_URL,
    SELF_TRIGGER_S,
    SIGNAL_EVENT,
    UNREAD_REREAD_S,
    WIFI_POLL_S,
)
from .vtech_lan import ops, provision
from .vtech_lan.audio import LiveAudio
from .vtech_lan.errors import (
    AuthFailed,
    AuthUnanswered,
    MediaError,
    PairingMode,
    ProtocolError,
    RequestTimeout,
    SessionGone,
    VtechError,
)
from .vtech_lan.hub import Hub
from .vtech_lan.session import PARAMS_UPDATE, LinkSession, Push

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

_LOG = logging.getLogger(__name__)


# ── The hub (shared by setup and the config flow) ────────────────────────────
class SetupError(Exception):
    """The native module can't be found or loaded; the message is user-presentable."""


DATA_HUB = f"{DOMAIN}_hub"
DATA_PAIRING_SINCE = f"{DOMAIN}_pairing_since"   # entry_id -> when its camera was first seen in pairing mode


def get_hub(hass: HomeAssistant) -> Hub:
    """The process-wide hub, stopped with Home Assistant."""
    hub: Hub | None = hass.data.get(DATA_HUB)
    if hub is None:
        hub = hass.data[DATA_HUB] = make_hub()

        async def _stop(_event: Event) -> None:
            await hass.async_add_executor_job(hub.stop)
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _stop)
    return hub


def make_hub() -> Hub:
    """Separate so tests can load a fake module."""
    return Hub()


def _load_module(hub: Hub) -> bool:
    """Load the module. False if the loaded one differs from the version now installed."""
    try:
        return hub.load()
    except (VtechError, OSError) as err:
        raise SetupError(str(err)) from err


async def async_load(hass: HomeAssistant) -> Hub:
    """Make sure the hub has the module loaded. Serialised, so one setup loads it. An update
    installed since it was loaded raises a Repairs issue: it takes effect after a restart."""
    lock = hass.data.setdefault(f"{DOMAIN}_load_lock", asyncio.Lock())
    hub = get_hub(hass)
    async with lock:
        current = await hass.async_add_executor_job(_load_module, hub)
    if not current:
        ir.async_create_issue(hass, DOMAIN, ISSUE_RESTART_REQUIRED, is_fixable=False, is_persistent=False,
                              severity=ir.IssueSeverity.WARNING, translation_key=ISSUE_RESTART_REQUIRED)
    return hub


@dataclass(frozen=True)
class ProbeResult:
    devinfo: ops.DevInfo
    plain: bool                 # connected in plain mode: asked for, or switched to
    authkey: str                # the key an enhanced connect used ("" when plain)
    path: str | None            # lan / p2p / relay


def _probe(hub: Hub, uid: str, authkey: str, password: str, account: str, plain: bool) -> ProbeResult:
    s = hub.session(uid, authkey, password, account, name=f"probe {uid[-4:]}", keepalive_s=0, plain=plain)
    try:
        dev = s.connect()
        return ProbeResult(dev, s.plain, "" if s.plain else s.authkey, s.connection_mode())
    except VtechError as err:
        err.plain = s.plain     # the mode at failure, for the compatibility report
        raise
    finally:
        s.close()


async def async_probe(hass: HomeAssistant, hub: Hub, creds: dict[str, Any]) -> ProbeResult:
    """Connect once and disconnect: the config flow's credential test. Raises VtechError subclasses,
    with `plain` set to the mode the failure happened in."""
    return await hass.async_add_executor_job(
        _probe, hub, creds[CONF_UID], creds[CONF_AUTHKEY], creds[CONF_AV_PASSWORD], creds[CONF_ACCOUNT],
        creds.get(CONF_PLAIN, False))


# ── State ────────────────────────────────────────────────────────────────────
NIGHT_LIGHT_PRESET, NIGHT_LIGHT_RGB, NIGHT_LIGHT_NONE = "preset", "rgb", "none"


@dataclass
class CameraState:
    """The manager's state cache. None = not read yet (or the read failed)."""
    devinfo: ops.DevInfo | None = None
    params: ops.Params | None = None
    temp_state: int | None = None          # ops.TempState
    night_light: int | None = None
    night_light_rgb: tuple[int, int, int] | None = None     # (0, 0, 0) = off
    status_led: bool | None = None
    night_vision: int | None = None        # mode setting
    night_active: bool | None = None       # IR currently on (push 0x785 only)
    quality: int | None = None
    temp_alert: ops.TempAlert | None = None
    motion: ops.MotionSetting | None = None
    sound_detect: bool | None = None
    notify_interval: int | None = None
    parent_active: bool | None = None
    connection_mode: str | None = None     # lan / p2p / relay (IOTC_Session_Check)
    security_mode: str | None = None       # enhanced (authKey + DTLS) / plain, as the session connected
    wifi: ops.WifiStatus | None = None     # polled: nothing pushes it


def derive_temp_state(temp_c: int, alert: ops.TempAlert) -> int:
    """Initial temperature state before the first 0x738 push. The camera's own comparison
    (strict or not, °C or °F) is unverified; 0x738 pushes overwrite this."""
    if temp_c > alert.max_c:
        return ops.TempState.TOO_HOT
    if temp_c < alert.min_c:
        return ops.TempState.TOO_COLD
    return ops.TempState.IN_RANGE


_READS: tuple[tuple[str, str], ...] = (
    ("params", "get_params"), ("night_light", "get_night_light"), ("night_light_rgb", "get_night_light_rgb"),
    ("status_led", "get_status_led"),
    ("night_vision", "get_night_vision"), ("quality", "get_quality"), ("temp_alert", "get_temp_alert"),
    ("motion", "get_motion"), ("sound_detect", "get_sound_detect"),
    ("notify_interval", "get_notify_interval"), ("parent_active", "get_parent_active"),
    ("wifi", "get_wifi_status"),
)


def read_fields(session: LinkSession, fields: Sequence[str]) -> tuple[dict[str, Any], list[str]]:
    """GET each of `fields`. Returns the values read, and the fields a timeout left unread. A lost
    session raises.

    After two timeouts in a row the rest is skipped: the camera has stopped answering for now, and the
    keepalive decides whether the session is lost.
    """
    getters = dict(_READS)
    values: dict[str, Any] = {}
    unread: list[str] = []
    timeouts = 0
    for i, field in enumerate(fields):
        getter = getters[field]
        try:
            values[field] = getattr(session, getter)()
            timeouts = 0
        except RequestTimeout as err:
            timeouts += 1
            unread.append(field)
            _LOG.warning("%s: %s failed: %s", session.name, getter, err)
            if timeouts >= 2:
                _LOG.warning("%s: camera not answering; skipping the rest of this re-read", session.name)
                unread.extend(fields[i + 1:])
                break
        except ProtocolError as err:
            _LOG.warning("%s: %s failed: %s", session.name, getter, err)
    return values, unread


_NIGHT_LIGHT_FIELDS = {NIGHT_LIGHT_PRESET: "night_light", NIGHT_LIGHT_RGB: "night_light_rgb"}


def probe_night_light(session: LinkSession) -> dict[str, Any]:
    """Read each kind of night-light until one answers, and return its field and value; empty if none
    does. A camera ignores the GET of a light its firmware doesn't implement."""
    getters = dict(_READS)
    for field in _NIGHT_LIGHT_FIELDS.values():
        try:
            return {field: getattr(session, getters[field])()}
        except (RequestTimeout, ProtocolError) as err:
            _LOG.debug("%s: no answer from %s: %s", session.name, getters[field], err)
    return {}


def night_light_kind(st: CameraState) -> str:
    """Which night-light the camera has: the one that answered `probe_night_light`."""
    return next((kind for kind, field in _NIGHT_LIGHT_FIELDS.items() if getattr(st, field) is not None),
                NIGHT_LIGHT_NONE)


def state_fields(kind: str | None) -> list[str]:
    """The fields a full read GETs, with only the night-light of this `kind`."""
    skip = {field for k, field in _NIGHT_LIGHT_FIELDS.items() if k != kind}
    return [field for field, _ in _READS if field not in skip]


def read_state(session: LinkSession, previous: CameraState | None = None, kind: str | None = None
               ) -> tuple[CameraState, list[str]]:
    """All GETs. Returns the state, and the fields a timeout left unread (`read_fields`). A failed read
    keeps the previous value (None on a first read). `kind`: the night-light, once settled; until then the
    camera is probed for it."""
    st = dataclasses.replace(previous) if previous is not None else CameraState()
    st.devinfo, st.connection_mode = session.devinfo, session.connection_mode()
    st.security_mode = "plain" if session.plain else "enhanced"
    values, unread = read_fields(session, state_fields(kind))
    if kind is None:
        values |= probe_night_light(session)
    for field, value in values.items():
        setattr(st, field, value)
    if st.params is not None and st.temp_alert is not None:
        st.temp_state = derive_temp_state(st.params.temp_c, st.temp_alert)
    return st, unread


def _connect_and_read(session: LinkSession, previous: CameraState | None, kind: str | None = None
                      ) -> tuple[CameraState, list[str]]:
    """Connect and read everything. What a timeout left unread keeps its value from `previous`, the
    state before the session was lost; what only pushes report starts unknown."""
    session.connect()
    st, unread = read_state(session, kind=kind)
    if previous is not None:
        for field in unread:
            setattr(st, field, getattr(previous, field))
        if st.temp_state is None and st.params is not None and st.temp_alert is not None:
            st.temp_state = derive_temp_state(st.params.temp_c, st.temp_alert)
    return st, unread


def apply_push(st: CameraState, push: Push) -> bool:
    """Fold a push into the state. Returns False if it carries no state (e.g. an event report)."""
    c, v = push.code, push.value
    if c == PARAMS_UPDATE:
        st.params = v
        if st.motion is not None and st.motion.sensitivity != v.motion_sensitivity:
            st.motion = dataclasses.replace(st.motion, sensitivity=v.motion_sensitivity)
    elif c == ops.TEMP_NOTIFY:
        st.temp_state = v.state
        if st.params is not None:
            st.params = dataclasses.replace(st.params, temp_c=v.temp_c, temp_f=v.temp_f)
    elif c == ops.DAYNIGHT_NOTIFY:
        st.night_active = v
    elif c == ops.PARENT_NOTIFY:
        st.parent_active = v
    elif c == ops.PARAM_NOTIFY:
        sub, val = v.subtype, v.value
        if sub == ops.ParamSubtype.NIGHT_LIGHT:
            st.night_light = val
        elif sub == ops.ParamSubtype.STATUS_LED:
            st.status_led = not val                    # the wire flag means "LED disabled"
        elif sub == ops.ParamSubtype.TEMP_DETECT_ENABLE and st.temp_alert is not None:
            st.temp_alert = dataclasses.replace(st.temp_alert, enabled=bool(val))
        elif st.params is not None and sub == ops.ParamSubtype.LULLABY_TRACK:
            st.params = dataclasses.replace(st.params, lullaby_track=val)
        elif st.params is not None and sub == ops.ParamSubtype.SPEAKER_VOLUME:
            st.params = dataclasses.replace(st.params, volume=val)
        elif st.params is not None and sub == ops.ParamSubtype.LULLABY_TIMER:
            st.params = dataclasses.replace(st.params, lullaby_timer_s=val)
        else:
            return False
    else:
        return False
    return True


# ── Manager ──────────────────────────────────────────────────────────────────
class CameraManager(DataUpdateCoordinator[CameraState]):
    """One per config entry. `data` is the CameraState; availability follows the session."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, hub: Hub) -> None:
        super().__init__(hass, _LOG, config_entry=entry, name=f"{DOMAIN} {entry.title}",
                         update_interval=None, always_update=True)
        self.hub = hub
        self.uid: str = entry.data[CONF_UID]
        self.session: LinkSession | None = None
        self.night_light_kind: str | None = None     # NIGHT_LIGHT_*, settled by the first connect
        self.failures = 0                       # consecutive failed connects
        self.last_error: str | None = None
        self._reconnect: asyncio.Task | None = None
        self._quality_reread: asyncio.Task | None = None
        self._unread_reread: asyncio.Task | None = None
        self._parent_watch: asyncio.Task | None = None
        self._wifi_poll: asyncio.Task | None = None
        self._switch: asyncio.Task[str] | None = None   # the switch to enhanced security
        self._auth_unanswered = 0               # consecutive connects the password check went unanswered
        self._closing = False
        self._lullaby_stopped = float("-inf")
        self.talking = False
        self._talk_stopped = float("-inf")
        # The live view and talk-back run on this camera's current session; they end when it goes.
        self.media = hub.media(self.uid, on_running=lambda _r: hass.loop.call_soon_threadsafe(
            self.async_update_listeners))
        self.talk = hub.talk(self.uid)

    # Connection lifecycle
    def _new_session(self) -> LinkSession:
        d = self.config_entry.data
        s: LinkSession
        s = self.hub.session(
            d[CONF_UID], d[CONF_AUTHKEY], d[CONF_AV_PASSWORD], d[CONF_ACCOUNT], media=True,
            plain=d.get(CONF_PLAIN, False),
            name=self.uid[-4:], keepalive_s=KEEPALIVE_S,
            on_push=lambda p: self.hass.loop.call_soon_threadsafe(self._on_push, s, p),
            on_lost=lambda e: self.hass.loop.call_soon_threadsafe(self._on_lost, s, e))
        return s

    async def _async_connect(self) -> None:
        session = self._new_session()
        try:
            state, unread = await self.hass.async_add_executor_job(_connect_and_read, session, self.data,
                                                                   self.night_light_kind)
        except BaseException:
            await self.hass.async_add_executor_job(session.close)
            raise
        if self._closing:
            await self.hass.async_add_executor_job(session.close)
            return
        if not session.connected:
            # Lost during the read: `_on_lost` ignores a session that isn't the current one yet.
            await self.hass.async_add_executor_job(session.close)
            raise SessionGone("session lost while reading the camera's state", call="connect")
        self.session, self.failures, self.last_error, self._auth_unanswered = session, 0, None, 0
        self._pairing_mode_ended()
        _LOG.info("%s: connected via %s (%s)", self.name, state.connection_mode, state.devinfo)
        if session.plain != self.config_entry.data.get(CONF_PLAIN, False):
            # The camera is in the other security mode: connect that way from the start next time.
            mode = "plain" if session.plain else "enhanced"
            _LOG.warning("%s: the camera is in %s mode; it is set up that way now", self.name, mode)
            data = {**self.config_entry.data, CONF_PLAIN: session.plain}
            if not session.plain:
                data[CONF_AUTHKEY] = session.authkey
            self.hass.config_entries.async_update_entry(self.config_entry, data=data)
        # The credentials work: withdraw any reauth prompt still open.
        for flow in self.config_entry.async_get_active_flows(self.hass, {SOURCE_REAUTH}):
            self.hass.config_entries.flow.async_abort(flow["flow_id"])
        if self.night_light_kind is None:
            # Settled once per setup: the light platform creates the matching entity, or none.
            self.night_light_kind = night_light_kind(state)
        self.async_set_updated_data(state)
        self._update_security_issues(session)
        self._schedule_unread_reread(unread)
        if self._wifi_poll is None or self._wifi_poll.done():
            self._wifi_poll = self.config_entry.async_create_background_task(
                self.hass, self._async_poll_wifi(), f"{DOMAIN} wifi {self.uid[-4:]}")

    async def async_first_connect(self) -> None:
        """Setup-time connect: maps failures to HA's setup exceptions. An unanswered password check is
        tried again here, since each setup attempt starts a new manager with no count."""
        while True:
            try:
                await self._async_connect()
                return
            except AuthUnanswered as err:
                self._pairing_mode_ended()
                self._auth_unanswered += 1
                if self._auth_unanswered >= AUTH_UNANSWERED_TRIES:
                    raise ConfigEntryAuthFailed(f"camera rejected the credentials: {err}") from err
                _LOG.debug("%s: password check unanswered (%d/%d); trying again", self.name,
                           self._auth_unanswered, AUTH_UNANSWERED_TRIES)
            except AuthFailed as err:
                self._pairing_mode_ended()
                raise ConfigEntryAuthFailed(f"camera rejected the credentials: {err}") from err
            except PairingMode as err:
                self.last_error = str(err)
                if self._pairing_mode_outlasted():
                    raise ConfigEntryAuthFailed(f"camera rejected the credentials: {err}") from err
                raise ConfigEntryNotReady("the camera is in pairing mode") from err
            except VtechError as err:
                self._pairing_mode_ended()
                self.last_error = str(err)
                raise ConfigEntryNotReady(f"cannot connect to the camera: {err}") from err

    def _pairing_mode_outlasted(self) -> bool:
        """Note that the camera is in pairing mode. True once it has been for longer than pairing mode
        lasts: then the stored password is wrong. Kept per entry, across setup attempts."""
        since = self.hass.data.setdefault(DATA_PAIRING_SINCE, {})
        if self.config_entry.entry_id not in since:
            _LOG.info("%s: the camera is in pairing mode; waiting for it to end", self.name)
            since[self.config_entry.entry_id] = time.monotonic()
        return time.monotonic() - since[self.config_entry.entry_id] > PAIRING_MODE_GRACE_S

    def _pairing_mode_ended(self) -> None:
        """Any outcome but pairing mode ends an episode: the next one gets the full grace."""
        self.hass.data.get(DATA_PAIRING_SINCE, {}).pop(self.config_entry.entry_id, None)

    async def _async_update_data(self) -> CameraState:
        """A full re-read (homeassistant.update_entity). Never polled: update_interval is None."""
        if self.session is None:
            raise HomeAssistantError("camera not connected")
        try:
            state, unread = await self.hass.async_add_executor_job(read_state, self.session, self.data,
                                                                   self.night_light_kind)
        except VtechError as err:
            raise HomeAssistantError(str(err)) from err
        self._schedule_unread_reread(unread)
        return state

    @callback
    def _schedule_unread_reread(self, unread: Sequence[str]) -> None:
        """Read `unread` again later; nothing else would, short of the next reconnect."""
        if self._unread_reread is not None:
            self._unread_reread.cancel()            # the full read just done replaces it
            self._unread_reread = None
        if unread and not self._closing:
            self._unread_reread = self.config_entry.async_create_background_task(
                self.hass, self._async_reread_unread(self.session, list(unread)),
                f"{DOMAIN} re-read {self.uid[-4:]}")

    async def _async_reread_unread(self, session: LinkSession | None, unread: list[str]) -> None:
        for delay in UNREAD_REREAD_S:
            await asyncio.sleep(delay)
            if session is None or session is not self.session or self._closing or self.data is None:
                return                              # a reconnect reads everything again
            try:
                values, unread = await self.hass.async_add_executor_job(read_fields, session, unread)
            except VtechError as err:
                _LOG.debug("%s: re-read failed: %s", self.name, err)
                return
            if values and session is self.session and self.data is not None:
                st = self.data
                if st.temp_state is None and (params := values.get("params", st.params)) is not None \
                        and (alert := values.get("temp_alert", st.temp_alert)) is not None:
                    values["temp_state"] = derive_temp_state(params.temp_c, alert)
                self.async_patch_state(**values)
            if not unread:
                return
        _LOG.warning("%s: still unread after %d tries: %s", self.name, len(UNREAD_REREAD_S), ", ".join(unread))

    @callback
    def _on_push(self, session: LinkSession, push: Push) -> None:
        if session is not self.session or self.data is None:
            return                              # a stale session, or before the first full read
        if push.code == ops.EVENT_REPORT:
            self._dispatch_event(push.value)
            return
        was_playing, parent = self.lullaby_playing, self.data.parent_active
        if apply_push(self.data, push):
            if was_playing and not self.lullaby_playing:
                self._lullaby_stopped = time.monotonic()
            if push.code == ops.PARENT_NOTIFY and self.data.parent_active != parent:
                self._schedule_quality_reread()
                if self.data.parent_active:
                    self._delete_issue(ISSUE_PARENT_NOT_BACK)
            self.async_set_updated_data(self.data)

    @callback
    def _schedule_quality_reread(self) -> None:
        if self._quality_reread is not None:
            self._quality_reread.cancel()           # only the latest handset change matters
        self._quality_reread = self.config_entry.async_create_background_task(
            self.hass, self._async_reread_quality(), f"{DOMAIN} quality {self.uid[-4:]}")

    async def _async_reread_quality(self) -> None:
        """Follow the handset's 720p cap being applied or lifted (it isn't pushed; kit 40)."""
        for delay in QUALITY_REREAD_S:
            await asyncio.sleep(delay)
            session = self.session
            if session is None or self._closing or self.data is None:
                return
            try:
                quality = int(await self.hass.async_add_executor_job(session.get_quality))
            except VtechError as err:
                _LOG.debug("%s: resolution re-read failed: %s", self.name, err)
                continue
            if self.data is not None and self.data.quality != quality:
                self.async_patch_state(quality=quality)

    @property
    def lullaby_playing(self) -> bool:
        return self.lullaby_track is not None

    @property
    def lullaby_track(self) -> ops.LullabyTrack | None:
        """The lullaby playing (PLAY_ALL while cycling through them all), or None."""
        p = self.data.params if self.data else None
        if p is None or p.lullaby_track < 0:
            return None
        try:
            return ops.LullabyTrack(p.lullaby_track)
        except ValueError:
            return None

    async def async_play_lullaby(self, track: ops.LullabyTrack) -> None:
        """Audible in the room."""
        await self.async_command(lambda s: s.play_lullaby(track))
        self._patch_lullaby(int(track))

    async def async_stop_lullaby(self) -> None:
        await self.async_command(lambda s: s.stop_lullaby())
        self._patch_lullaby(int(ops.LullabyTrack.STOP))

    async def async_set_volume(self, volume: int) -> None:
        """Set the speaker volume on the camera's scale (ops.VOLUME_MIN..VOLUME_MAX)."""
        volume = min(max(volume, ops.VOLUME_MIN), ops.VOLUME_MAX)
        await self.async_command(lambda s: s.update_params(volume=volume))
        if self.data is not None and self.data.params is not None:
            self.async_patch_state(params=dataclasses.replace(self.data.params, volume=volume))

    @callback
    def _patch_lullaby(self, track: int) -> None:
        """Apply an acked 0x735 now; the camera's push confirms it later."""
        if self.data is None or self.data.params is None:
            return
        if self.lullaby_playing and track < 0:
            self._lullaby_stopped = time.monotonic()
        self.async_patch_state(params=dataclasses.replace(self.data.params, lullaby_track=track))

    @callback
    def _dispatch_event(self, report: ops.EventReport) -> None:
        """Sound alerts while a lullaby or talk-back plays, or within SELF_TRIGGER_S after it stops, are
        tagged self-triggered (the camera hears its own speaker)."""
        self_triggered = report.code == ops.EventCode.SOUND and (
            self.lullaby_playing or self.talking
            or time.monotonic() - max(self._lullaby_stopped, self._talk_stopped) < SELF_TRIGGER_S)
        async_dispatcher_send(self.hass, SIGNAL_EVENT.format(self.config_entry.entry_id), report, self_triggered)

    def event_timeout_s(self) -> float:
        """How long a motion/sound binary_sensor stays on after a push: the notification interval
        (which rate-limits the pushes) + 15 s, minimum 30 s."""
        idx = self.data.notify_interval if self.data else None
        return max(30.0, NOTIFY_INTERVAL_S.get(idx, 60.0) + 15.0)

    @callback
    def _on_lost(self, session: LinkSession, err: VtechError) -> None:
        if session is not self.session:
            return
        _LOG.warning("%s: session lost: %s", self.name, err)
        self.session, self.last_error = None, str(err)
        self.hass.async_add_executor_job(session.close)
        self.last_update_success = False
        self.async_update_listeners()
        self._schedule_reconnect()

    @callback
    def _schedule_reconnect(self) -> None:
        if self._closing or (self._reconnect is not None and not self._reconnect.done()):
            return
        self._reconnect = self.config_entry.async_create_background_task(
            self.hass, self._reconnect_loop(), f"{DOMAIN} reconnect {self.uid[-4:]}")

    async def _reconnect_loop(self) -> None:
        delay = RECONNECT_MIN_S
        while not self._closing:
            await asyncio.sleep(delay)
            try:
                await self._async_connect()
                return
            except PairingMode as err:
                self._auth_unanswered = 0
                self.failures += 1
                self.last_error = str(err)
                if self._pairing_mode_outlasted():
                    _LOG.warning("%s: the camera has accepted only the factory default password for over %d "
                                 "minutes; starting re-authentication", self.name, PAIRING_MODE_GRACE_S // 60)
                    self.config_entry.async_start_reauth(self.hass)
                    return
                delay = PAIRING_MODE_RETRY_S
                continue
            except AuthFailed as err:
                self._pairing_mode_ended()
                self.last_error = str(err)
                if isinstance(err, AuthUnanswered):
                    self._auth_unanswered += 1
                if not isinstance(err, AuthUnanswered) or self._auth_unanswered >= AUTH_UNANSWERED_TRIES:
                    _LOG.warning("%s: credentials rejected (%s); starting re-authentication", self.name, err)
                    self.config_entry.async_start_reauth(self.hass)
                    return
                self.failures += 1
                _LOG.debug("%s: password check unanswered (%d/%d); trying again", self.name,
                           self._auth_unanswered, AUTH_UNANSWERED_TRIES)
            except VtechError as err:
                self._pairing_mode_ended()
                self._auth_unanswered = 0
                self.failures += 1
                self.last_error = str(err)
                _LOG.debug("%s: reconnect failed: %s", self.name, err)
            delay = min(delay * 2, RECONNECT_MAX_S)

    async def async_close(self) -> None:
        """Unload: close this entry's talk-back, live view and session. The hub stays for other entries."""
        self._closing = True
        for task in (self._reconnect, self._quality_reread, self._unread_reread, self._parent_watch, self._switch,
                     self._wifi_poll):
            if task is not None:
                task.cancel()
        session, self.session = self.session, None
        # Before the session: they use its channels.
        await self.hass.async_add_executor_job(self.hub.release, self.uid)
        if session is not None:
            await self.hass.async_add_executor_job(session.close)

    # Enhanced security (kit 09)
    @property
    def enhanced_support(self) -> bool | None:
        """Whether the camera's firmware supports enhanced security, as its DEVINFO says (None: unknown)."""
        dev = self.session.devinfo if self.session is not None else None
        return dev.enhanced if dev is not None else None

    @property
    def enhanced_supported(self) -> bool:
        """The camera's DEVINFO says its firmware supports enhanced security: the switch is offered."""
        return self.enhanced_support is True

    @callback
    def _update_security_issues(self, session: LinkSession) -> None:
        """After a connect: offer enhanced security while a supported camera connects plain, and withdraw
        the offer once it connects enhanced. The offer is never deleted while the camera is plain, so one
        the user ignored stays ignored. A lockout report ends with any successful connect, and a handset
        report when the handset is seen."""
        self._delete_issue(ISSUE_ENHANCED_FAILED)
        if self.data is not None and self.data.parent_active:
            self._delete_issue(ISSUE_PARENT_NOT_BACK)
        if not session.plain:
            self._delete_issue(ISSUE_ENHANCED_AVAILABLE)
        elif self.enhanced_supported:
            entry = self.config_entry
            ir.async_create_issue(self.hass, DOMAIN, ISSUE_ENHANCED_AVAILABLE.format(entry.entry_id),
                                  is_fixable=True, is_persistent=False, severity=ir.IssueSeverity.WARNING,
                                  translation_key="enhanced_available",
                                  translation_placeholders={"name": entry.title}, data={"entry_id": entry.entry_id})

    @callback
    def _delete_issue(self, issue: str) -> None:
        ir.async_delete_issue(self.hass, DOMAIN, issue.format(self.config_entry.entry_id))

    def async_start_enhanced(self, watch_parent: bool) -> asyncio.Task[str]:
        """Start the switch to enhanced security, or join the one running. The task belongs to the entry, not
        to the flow that asked for it, so closing the flow leaves it running."""
        if self._switch is None or self._switch.done():
            self._switch = self.config_entry.async_create_background_task(
                self.hass, self._async_enable_enhanced(watch_parent), f"{DOMAIN} enhanced {self.uid[-4:]}")
        return self._switch

    @property
    def switching(self) -> bool:
        return self._switch is not None and not self._switch.done()

    async def _async_enable_enhanced(self, watch_parent: bool) -> str:
        """Switch the camera to enhanced security and check the result. Returns:
        - "enhanced";
        - "still_plain": nothing changed;
        - "locked_out": the camera refuses the key derived from our password;
        - "unknown": no answer either way within ENHANCED_VERIFY_S;
        - "not_connected" or "parent_not_connected": nothing was sent.
        Every outcome but "enhanced" and "not_connected" leaves a Repairs issue with what to do, since the
        flow showing it may be closed. `watch_parent`: a handset must be connected now, and is reported if
        it doesn't connect again."""
        session = self.session
        if session is None or not session.plain:
            return "not_connected"
        if watch_parent:
            try:
                connected = await self.hass.async_add_executor_job(session.get_parent_active)
            except VtechError:
                return "not_connected"
            if not connected:
                return "parent_not_connected"
        data = dict(self.config_entry.data)
        authkey = provision.derive_authkey(data[CONF_AV_PASSWORD])
        try:
            await self.hass.async_add_executor_job(partial(session.request, ops.ACTIVATE_ENHANCED, timeout=5.0))
            _LOG.warning("%s: the camera accepted the switch to enhanced security", self.name)
            replied = True
        except VtechError as err:
            _LOG.warning("%s: no answer to the switch to enhanced security (%s); checking its mode", self.name, err)
            replied = False
        # The camera restarts its sessions; the reconnect goes straight to enhanced.
        self.hass.config_entries.async_update_entry(
            self.config_entry, data={**data, CONF_PLAIN: False, CONF_AUTHKEY: authkey})
        outcome = await self._async_check_enhanced({**data, CONF_PLAIN: False, CONF_AUTHKEY: authkey}, replied)
        _LOG.warning("%s: enhanced security: %s", self.name, outcome)
        if outcome == "still_plain":
            self.hass.config_entries.async_update_entry(self.config_entry, data=data)
        elif outcome in ("locked_out", "unknown"):
            # Deleted by the next successful connect (`_update_security_issues`).
            ir.async_create_issue(self.hass, DOMAIN, ISSUE_ENHANCED_FAILED.format(self.config_entry.entry_id),
                                  is_fixable=False, is_persistent=True, severity=ir.IssueSeverity.ERROR,
                                  translation_key=f"enhanced_{outcome}",
                                  translation_placeholders={"name": self.config_entry.title,
                                                            "recovery": RECOVERY_URL})
        elif outcome == "enhanced":
            self._delete_issue(ISSUE_ENHANCED_AVAILABLE)
            if self.session is not None and self.session.plain:     # the camera kept our plain session
                self._on_lost(self.session, SessionGone("switched to enhanced security", call="enhanced"))
            if watch_parent and not self._closing:
                self._parent_watch = self.config_entry.async_create_background_task(
                    self.hass, self._async_watch_parent(), f"{DOMAIN} handset {self.uid[-4:]}")
        return outcome

    async def _async_check_enhanced(self, creds: dict[str, Any], replied: bool) -> str:
        """Connect with the derived key until the camera answers one way or the other. Without a reply to
        the switch, the camera's state isn't known (kit 09 §3), so a plain answer is final only at the
        deadline. Only an IOTC refusal of the key is a lockout: an AV-layer refusal is tried again."""
        deadline = time.monotonic() + ENHANCED_VERIFY_S
        while True:
            await asyncio.sleep(ENHANCED_RETRY_S)
            last = time.monotonic() >= deadline
            try:
                probe = await async_probe(self.hass, self.hub, creds)
                if not probe.plain:
                    return "enhanced"
                if replied or last:
                    return "still_plain"                # it answered -69: no key in use
            except AuthFailed as err:
                if err.kind == "iotc_rejected":
                    return "locked_out"
                _LOG.debug("%s: enhanced check: %s", self.name, err)
            except VtechError as err:
                _LOG.debug("%s: enhanced check: %s", self.name, err)
            if last:
                return "unknown"

    async def _async_poll_wifi(self) -> None:
        """Read the Wi-Fi status every WIFI_POLL_S while a session is up; a reconnect reads it anyway."""
        while not self._closing:
            await asyncio.sleep(WIFI_POLL_S)
            session = self.session
            if session is None or self._closing:
                continue
            try:
                wifi = await self.hass.async_add_executor_job(session.get_wifi_status)
            except VtechError as err:
                _LOG.debug("%s: Wi-Fi status read failed: %s", self.name, err)
                continue
            if session is self.session:
                self.async_patch_state(wifi=wifi)

    async def _async_watch_parent(self) -> None:
        """Report a handset that hasn't connected again PARENT_RECONNECT_S after the switch. Without a
        session at that point, keep checking until there is one. The report ends when the handset is seen
        (`_update_security_issues`, `_on_push`)."""
        await asyncio.sleep(PARENT_RECONNECT_S)
        while not self._closing:
            session = self.session
            if session is not None:
                try:
                    if await self.hass.async_add_executor_job(session.get_parent_active):
                        return
                    break
                except VtechError:
                    pass
            await asyncio.sleep(PARENT_CHECK_S)
        if self._closing:
            return
        _LOG.warning("%s: the parent handset hasn't connected since the switch to enhanced security", self.name)
        ir.async_create_issue(self.hass, DOMAIN, ISSUE_PARENT_NOT_BACK.format(self.config_entry.entry_id),
                              is_fixable=False, is_persistent=True, severity=ir.IssueSeverity.WARNING,
                              translation_key="parent_not_reconnected",
                              translation_placeholders={"name": self.config_entry.title, "recovery": RECOVERY_URL})

    # Commands
    async def async_command(self, fn: Callable[..., Any], *args: Any) -> Any:
        """Run a blocking session call in the executor; map failures to HomeAssistantError."""
        session = self.session
        if session is None:
            raise HomeAssistantError("camera not connected")
        try:
            return await self.hass.async_add_executor_job(partial(fn, session, *args))
        except SessionGone as err:
            raise HomeAssistantError(f"camera connection lost: {err}") from err
        except VtechError as err:
            raise HomeAssistantError(f"camera command failed: {err}") from err

    async def async_talk(self, media: str | LiveAudio) -> None:
        """Play `media` (a URL, or live audio) through the camera's speaker and return when it has played.
        Cancelling stops it."""
        if self.session is None:
            raise HomeAssistantError("camera not connected")
        loop = self.hass.loop
        ended: asyncio.Future[VtechError | None] = loop.create_future()

        def on_end(err: VtechError | None) -> None:               # the talk-back thread
            loop.call_soon_threadsafe(lambda: ended.done() or ended.set_result(err))

        try:
            await self.hass.async_add_executor_job(self.talk.start, media, on_end)
        except asyncio.CancelledError:
            await self.hass.async_add_executor_job(self.talk.stop)     # it may have started regardless
            raise
        except MediaError as err:
            raise HomeAssistantError(f"can't play the media: {err}") from err
        except VtechError as err:
            raise HomeAssistantError(f"talk-back failed: {err}") from err
        self.talking = True
        self.async_update_listeners()
        try:
            err = await asyncio.shield(ended)                     # a cancel must leave `ended` pending
        finally:
            if not ended.done():
                await self.hass.async_add_executor_job(self.talk.stop)
            self.talking, self._talk_stopped = False, time.monotonic()
            self.async_update_listeners()
        if err is not None:
            raise HomeAssistantError(f"talk-back stopped: {err}")

    @callback
    def async_patch_state(self, **changes: Any) -> None:
        """Apply a confirmed write to the cache and notify entities."""
        if self.data is None:
            return
        for k, v in changes.items():
            setattr(self.data, k, v)
        self.async_set_updated_data(self.data)
