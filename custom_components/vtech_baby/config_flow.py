"""Config flow: the camera's pairing QR (a picker when it holds several cameras), or typed credentials.
Reauth and reconfigure take either for the same camera. Reconfigure also offers the switch to enhanced
security for a camera connected in plain mode (`enhanced.py`).

Credentials come from the pairing-QR text (docs/vtech-lan-kit/docs/05-provisioning.md); the QR text itself is
never stored.
"""
from __future__ import annotations

import dataclasses
import importlib.metadata
import logging
import re
from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_RECONFIGURE, ConfigEntry, ConfigFlow, ConfigFlowResult
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType
from homeassistant.helpers.translation import async_get_translations
from homeassistant.loader import async_get_integration

from .const import (
    CONF_ACCOUNT,
    CONF_AUTHKEY,
    CONF_AV_PASSWORD,
    CONF_MAC,
    CONF_PLAIN,
    CONF_QR,
    CONF_UID,
    COMPATIBILITY_URL,
    CREDENTIALS_URL,
    DOMAIN,
    ISSUES_URL,
    TESTED_MODELS,
    TESTED_PRODUCT,
)
from .enhanced import EnhancedSteps, can_offer
from .manager import SetupError, async_load, async_probe
from .vtech_lan import provision, report
from .vtech_lan.errors import AuthFailed, PairingMode, Unreachable, VtechError
from .vtech_lan.hub import Hub

_LOG = logging.getLogger(__name__)

QR_SCHEMA = vol.Schema({vol.Required(CONF_QR): TextSelector(TextSelectorConfig(multiline=True))})
_PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
MANUAL_SCHEMA = vol.Schema({vol.Required(CONF_UID): str, vol.Required(CONF_AV_PASSWORD): _PASSWORD})
PASSWORD_SCHEMA = vol.Schema({vol.Required(CONF_AV_PASSWORD): _PASSWORD})
_UID_RE = re.compile(r"[A-Z0-9]{20}")          # the 20-character Kalay UID, upper case
_NO_REPORT = {"invalid_uid", "wrong_camera", "pairing_mode"}  # errors the user can fix without telling us
_STAY = {"invalid_uid"}                       # errors the form shows itself; the rest go back to the menu
_LINKS = {"credentials": CREDENTIALS_URL, "compatibility": COMPATIBILITY_URL, "issues": ISSUES_URL}


class _Keep(dict):
    """Placeholders for str.format_map that leave an unknown {name} as it is."""

    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


class VtechBabyConfigFlow(EnhancedSteps, ConfigFlow, domain=DOMAIN):
    VERSION = 2

    def __init__(self) -> None:
        self._hub: Hub | None = None
        self._model: str | None = None                    # from the connection test
        self._cameras: list[provision.Credentials] = []   # a QR's cameras not yet configured, to pick from
        self._skipped: list[provision.Skipped] = []        # a QR's cameras that can't be provisioned from it
        self._error_args: dict[str, str] = {}              # placeholders for the last decode error's text
        self._pending: tuple[str, dict[str, Any]] | None = None   # entry awaiting the model warning
        self._qr_report: list[str] = []                   # the last pasted QR, for the compatibility report
        self._connect_report: list[str] = []              # the last connection test
        self._report = ""                                 # the report block the next form shows
        self._failure = ""                                # why the last attempt failed, for the menu

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self._menu("user", ["camera", "manual"], {})

    def _menu(self, step_id: str, options: list[str], placeholders: dict[str, str]) -> ConfigFlowResult:
        """The method menu, with why the last attempt failed (and its report) when it did. A failed
        attempt comes back here so the user can try again or pick the other method."""
        failure, self._failure, self._report = self._failure, "", ""
        return self.async_show_menu(step_id=step_id, menu_options=options,
                                    description_placeholders={**placeholders, "failure": failure})

    async def _async_failed(self, errors: dict[str, str], menu: str) -> ConfigFlowResult:
        """Back to the method menu, saying what went wrong."""
        messages = [await self._text(e) for e in sorted(set(errors.values()))]
        self._failure = f"**That didn't work.** {' '.join(messages)}{self._report}\n\n"
        return await (self.async_step_user() if menu == "user" else self.async_step_update())

    async def _text(self, key: str, **args: str) -> str:
        """An error string, with the guide links and the last decode error's placeholders filled in."""
        strings = await async_get_translations(self.hass, self.hass.config.language, "config", {DOMAIN})
        text = strings.get(f"component.{DOMAIN}.config.error.{key}", key)
        return text.format_map(_Keep({**_LINKS, **self._error_args, **args}))

    async def _skipped_notice(self) -> str:
        """What the picker says about the QR's cameras it can't offer."""
        notice = ""
        for reason in ("no_credentials", "repeated_records"):
            names = [f"{s.label} (camera {s.position})" if s.label else f"camera {s.position}"
                     for s in self._skipped if s.reason == reason]
            if names:
                notice += "\n\n" + await self._text(f"skipped_{reason}", cameras=", ".join(names))
        return notice

    # The pairing QR; a QR with several cameras, or with cameras it can't add, goes on to the picker
    async def async_step_camera(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            decoded, errors = self._decode(user_input[CONF_QR])
            if errors:
                await self._async_set_report(errors)
                return await self._async_failed(errors, "user")
            assert decoded is not None
            configured = self._async_current_ids()
            self._cameras = [c for c in decoded.cameras if c.uid not in configured]
            self._skipped = decoded.skipped
            missing = [s for s in self._skipped if s.reason == "no_credentials"]
            if not self._cameras and missing:
                # The cameras with credentials are set up; the rest can't be added from this QR.
                self._error_args = {"total": str(len(decoded.cameras) + len(self._skipped)),
                                    "count": str(len(missing))}
                errors = {CONF_QR: "no_credentials", "base": "others_configured"}
                await self._async_set_report(errors)
                return await self._async_failed(errors, "user")
            if not self._cameras:
                return self.async_abort(reason="already_configured")   # rotated credentials: reauth
            if self._skipped:
                await self._async_set_report({"base": "skipped_cameras"})   # shown with the picker
                return await self.async_step_pick_camera()
            if len(self._cameras) > 1:
                return await self.async_step_pick_camera()
            result, errors = await self._async_add(self._cameras[0])
            if result is not None:
                return result
            return await self._async_failed(errors, "user")
        return self.async_show_form(step_id="camera", data_schema=QR_SCHEMA)

    async def async_step_pick_camera(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            creds = next(c for c in self._cameras if c.uid == user_input[CONF_UID])
            result, errors = await self._async_add(creds)
            if result is not None:
                return result
        choices = {c.uid: f"{c.name or 'VTech'} ({c.uid[-4:]})" for c in self._cameras}
        return self.async_show_form(step_id="pick_camera", errors=errors,
                                    data_schema=vol.Schema({vol.Required(CONF_UID): vol.In(choices)}),
                                    description_placeholders={"report": self._report,
                                                              "notice": await self._skipped_notice()})

    # Typed credentials: the UID and AV password, e.g. from the cloud helper
    async def async_step_manual(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            uid = user_input[CONF_UID].strip().upper()
            self._qr_report, self._report = [], ""
            if not _UID_RE.fullmatch(uid):
                errors = {CONF_UID: "invalid_uid"}
            else:
                result, errors = await self._async_add(_typed(uid, user_input[CONF_AV_PASSWORD]))
                if result is not None:
                    return result
                if set(errors.values()) - _STAY:
                    return await self._async_failed(errors, "user")
        suggested = {CONF_UID: user_input[CONF_UID]} if user_input else {}
        return self.async_show_form(step_id="manual", errors=errors,
                                    data_schema=self.add_suggested_values_to_schema(MANUAL_SCHEMA, suggested),
                                    description_placeholders={"credentials": CREDENTIALS_URL})

    async def _async_add(self, creds: provision.Credentials
                         ) -> tuple[ConfigFlowResult | None, dict[str, str]]:
        """Test one camera and create its entry (after the model warning, if needed). Returns the flow
        result, or the form errors."""
        await self.async_set_unique_id(creds.uid)
        self._abort_if_unique_id_configured()
        creds, errors = await self._async_test(creds)
        if errors:
            return None, errors
        self._pending = (creds.name or f"VTech {creds.uid[-4:]}", _entry_creds(creds))
        if (self._model or "").strip().upper() not in TESTED_MODELS:
            return await self.async_step_untested_model(), {}
        return self.async_create_entry(title=self._pending[0], data=self._pending[1]), {}

    # Only after a successful connection whose model isn't one we've tested: warn, let the user go on.
    async def async_step_untested_model(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._pending is not None
        if user_input is not None:
            return self.async_create_entry(title=self._pending[0], data=self._pending[1])
        _LOG.warning("camera %s reports model %r, which this integration has not been tested with",
                     self._pending[0], self._model)
        await self._async_set_report({"base": "untested_model"})
        return self.async_show_form(step_id="untested_model", data_schema=vol.Schema({}),
                                    description_placeholders={"report": self._report,
                                                              "model": self._model or "unknown",
                                                              "tested": TESTED_PRODUCT})

    # Reauth (the camera rejected the stored credentials) and reconfigure (on demand): new credentials for
    # the same camera, from a QR or typed
    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_update()

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self.async_step_update()

    async def async_step_update(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._entry()
        options = ["update_qr", "update_manual"]
        if self.source == SOURCE_RECONFIGURE and can_offer(entry):
            options.append("enhanced")
        return self._menu("update", options, {"name": entry.title})

    async def async_step_update_qr(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._entry()
        if user_input is not None:
            decoded, errors = self._decode(user_input[CONF_QR])
            if errors:
                await self._async_set_report(errors)
            found = decoded.cameras if decoded else []
            creds = next((c for c in found if c.uid == entry.unique_id), None)
            missing = [s for s in decoded.skipped if s.reason == "no_credentials"] if decoded else []
            if not errors and creds is None and missing:
                # The camera may be one the QR lists without credentials.
                assert decoded is not None
                self._error_args = {"total": str(len(found) + len(decoded.skipped)),
                                    "count": str(len(missing))}
                errors = {CONF_QR: "no_credentials"}
                await self._async_set_report(errors)
            elif not errors and creds is None:
                errors = {CONF_QR: "wrong_camera"}
            if creds is not None:
                result, errors = await self._async_update(entry, creds)
                if result is not None:
                    return result
            return await self._async_failed(errors, "update")
        return self.async_show_form(step_id="update_qr", data_schema=QR_SCHEMA,
                                    description_placeholders={"name": entry.title})

    async def async_step_update_manual(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._entry()
        if user_input is not None:
            assert entry.unique_id is not None
            self._qr_report, self._report = [], ""
            result, errors = await self._async_update(entry, _typed(entry.unique_id, user_input[CONF_AV_PASSWORD]))
            if result is not None:
                return result
            return await self._async_failed(errors, "update")
        return self.async_show_form(step_id="update_manual", data_schema=PASSWORD_SCHEMA,
                                    description_placeholders={"name": entry.title, "uid": entry.unique_id or ""})

    def _entry(self) -> ConfigEntry:
        return self._get_reauth_entry() if self.source == SOURCE_REAUTH else self._get_reconfigure_entry()

    def _enhanced_entry(self) -> ConfigEntry:
        return self._get_reconfigure_entry()

    def _enhanced_finish(self, outcome: str) -> ConfigFlowResult:
        reason = "enhanced_enabled" if outcome == "enabled" else outcome
        return self.async_abort(reason=reason, description_placeholders=self._placeholders())

    async def _async_update(self, entry: ConfigEntry, creds: provision.Credentials
                            ) -> tuple[ConfigFlowResult | None, dict[str, str]]:
        creds, errors = await self._async_test(creds)
        if errors:
            return None, errors
        updates = _entry_creds(creds)
        if not creds.mac:
            del updates[CONF_MAC]                   # typed credentials carry none; keep the stored one
        return self.async_update_reload_and_abort(entry, data_updates=updates), {}

    def _decode(self, text: str) -> tuple[provision.Decoded | None, dict[str, str]]:
        self._qr_report, self._connect_report, self._report = report.qr_lines(text), [], ""
        self._error_args = {}
        try:
            return provision.decode(text), {}
        except provision.NoCredentials as err:
            _LOG.debug("pairing QR: %s", err)
            self._error_args = {"total": str(err.total), "count": str(len(err.skipped))}
            return None, {CONF_QR: "no_credentials"}
        except provision.UntestedFormat as err:
            _LOG.debug("pairing QR: %s", err)
            self._error_args = {"version": str(err.version)}
            return None, {CONF_QR: "untested_format" if err.key else "untested_format_unreadable"}
        except provision.InvalidQr as err:
            _LOG.debug("invalid pairing QR: %s", err)
            return None, {CONF_QR: "invalid_qr"}

    async def _async_test(self, creds: provision.Credentials
                          ) -> tuple[provision.Credentials, dict[str, str]]:
        """Connect once with the decoded credentials. Returns them in the security mode the camera turned
        out to use, and form errors (empty = OK)."""
        if self._hub is None:
            try:
                self._hub = await async_load(self.hass)
            except SetupError as err:
                _LOG.warning("the protocol module is not usable: %s", err)
                return creds, {"base": "module_unavailable"}
        source = "pairing QR" if self._qr_report else "typed UID and AV password"
        try:
            probe = await async_probe(self.hass, self._hub, _entry_creds(creds))
        except VtechError as err:
            self._connect_report = report.connect_lines(source=source, tried_plain=creds.plain,
                                                        plain=getattr(err, "plain", None), error=err)
            if isinstance(err, AuthFailed):
                errors = {"base": "invalid_auth"}
            elif isinstance(err, Unreachable):
                errors = {"base": "cannot_connect"}
            elif isinstance(err, PairingMode):
                errors = {"base": "pairing_mode"}
            else:
                _LOG.exception("unexpected error testing the camera connection")
                errors = {"base": "unknown"}
            await self._async_set_report(errors)
            return creds, errors
        self._connect_report = report.connect_lines(
            source=source, tried_plain=creds.plain, plain=probe.plain, model=probe.devinfo.model,
            firmware=probe.devinfo.firmware, path=probe.path)
        self._model, self._report = probe.devinfo.model, ""
        return dataclasses.replace(creds, plain=probe.plain, authkey=probe.authkey or creds.authkey), {}

    async def _async_set_report(self, errors: dict[str, str]) -> None:
        """Build the compatibility report the next form shows, for errors worth reporting, and log it."""
        if not set(errors.values()) - _NO_REPORT:
            self._report = ""
            return
        integration = await async_get_integration(self.hass, DOMAIN)
        try:
            link = await self.hass.async_add_executor_job(importlib.metadata.version, "vtech-link")
        except importlib.metadata.PackageNotFoundError:
            link = "not installed"
        outcome = [f"outcome: {', '.join(sorted(set(errors.values())))}"]
        text = report.render(f"integration {integration.version}; vtech-link {link}",
                             [outcome, self._qr_report, self._connect_report])
        _LOG.warning("pairing: compatibility report\n%s", text)
        self._report = ("\n\n**Compatibility report.** It describes the pairing QR's shape and the connection "
                        "attempt, with every value masked (each letter shown as A or a, each digit as 9), so it "
                        "contains none of your camera's credentials. Copy it into a GitHub issue:"
                        f"\n```\n{text}\n```")


def _typed(uid: str, password: str) -> provision.Credentials:
    """Typed credentials: tried as an enhanced camera, which falls back to plain if the camera says so."""
    return provision.Credentials(uid=uid, av_password=password, authkey=provision.derive_authkey(password))


def _entry_creds(creds: provision.Credentials) -> dict[str, Any]:
    return {CONF_UID: creds.uid, CONF_ACCOUNT: creds.account, CONF_AV_PASSWORD: creds.av_password,
            CONF_AUTHKEY: creds.authkey, CONF_MAC: creds.mac, CONF_PLAIN: creds.plain}
