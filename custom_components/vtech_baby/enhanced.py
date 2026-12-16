"""The opt-in switch to enhanced security (kit 09; design: docs/enhanced-opt-in.md).

The same steps run from the reconfigure menu and from the Repairs issue that offers the switch. The user
sees what it adds, that undoing it needs the camera's pair button, and how to recover, before any choice.
The steps then settle camera support, the parent handset and a final confirmation, and only then send the
switch.
"""
from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.data_entry_flow import FlowResult
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.selector import SelectSelector, SelectSelectorConfig, SelectSelectorMode

from .const import MIN_PARENT_FW, RECOVERY_URL

if TYPE_CHECKING:
    from .manager import CameraManager

PARENT_NONE, PARENT_SUPPORTED, PARENT_ACCEPT_RISK = "none", "supported", "accept_risk"
PARENT_SCHEMA = vol.Schema({vol.Required("parent"): SelectSelector(SelectSelectorConfig(
    options=[PARENT_NONE, PARENT_SUPPORTED, PARENT_ACCEPT_RISK], mode=SelectSelectorMode.LIST,
    translation_key="parent"))})
CAMERA_SCHEMA = vol.Schema({vol.Required("prior_enhanced", default=False): bool})
CONFIRM_SCHEMA = vol.Schema({vol.Required("can_repair", default=False): bool})


def manager_of(entry: ConfigEntry) -> CameraManager | None:
    return entry.runtime_data if entry.state is ConfigEntryState.LOADED else None


def can_offer(entry: ConfigEntry) -> bool:
    """The camera is connected, in plain mode, and doesn't report its firmware lacks enhanced mode: the switch
    can be offered."""
    manager = manager_of(entry)
    return (manager is not None and manager.session is not None and manager.session.plain
            and manager.enhanced_support is not False)


class EnhancedSteps:
    """Flow steps for the switch. The flow supplies `_enhanced_entry` and `_enhanced_finish`."""

    hass: Any
    _parent: str = PARENT_NONE
    _task: asyncio.Task[str] | None = None
    _outcome = ""

    def _enhanced_entry(self) -> ConfigEntry:
        raise NotImplementedError

    def _enhanced_finish(self, outcome: str) -> FlowResult:
        """End the flow: `outcome` is "enabled" or the abort reason."""
        raise NotImplementedError

    def _placeholders(self) -> dict[str, str]:
        entry = self._enhanced_entry()
        manager = manager_of(entry)
        dev = manager.session.devinfo if manager is not None and manager.session is not None else None
        return {"name": entry.title, "firmware": (dev.firmware if dev else None) or "unknown",
                "min_parent": MIN_PARENT_FW, "recovery": RECOVERY_URL}

    async def async_step_enhanced(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        entry = self._enhanced_entry()
        manager = manager_of(entry)
        if manager is not None and manager.switching:
            return await self.async_step_enhanced_run()           # follow the switch already running
        if manager is None or manager.session is None:
            return self._enhanced_finish("enhanced_not_connected")
        if not manager.session.plain:
            return self._enhanced_finish("enhanced_already")
        if manager.enhanced_support is False:
            return self._enhanced_finish("enhanced_firmware_unsupported")
        if user_input is not None:
            if manager.enhanced_supported:
                return await self.async_step_enhanced_parent()
            return await self.async_step_enhanced_camera()
        return self.async_show_form(step_id="enhanced", data_schema=vol.Schema({}),  # type: ignore[attr-defined]
                                    description_placeholders=self._placeholders())

    async def async_step_enhanced_camera(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """A model the switch hasn't been tried on, or firmware that doesn't say whether it supports it: only
        a camera known to have run enhanced goes on."""
        if user_input is not None:
            if not user_input["prior_enhanced"]:
                return self._enhanced_finish("enhanced_camera_unsupported")
            return await self.async_step_enhanced_parent()
        return self.async_show_form(step_id="enhanced_camera", data_schema=CAMERA_SCHEMA,  # type: ignore[attr-defined]
                                    description_placeholders=self._placeholders())

    async def async_step_enhanced_parent(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """A handset in use must be connected now: then it holds the password the new key derives from."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._parent = user_input["parent"]
            if self._parent == PARENT_NONE:
                return await self.async_step_enhanced_confirm()
            manager = manager_of(self._enhanced_entry())
            try:
                if manager is None:
                    raise HomeAssistantError("not loaded")
                active = await manager.async_command(lambda s: s.get_parent_active())
            except HomeAssistantError:
                errors["base"] = "cannot_connect"
            else:
                if active:
                    return await self.async_step_enhanced_confirm()
                errors["base"] = "parent_not_connected"
        return self.async_show_form(step_id="enhanced_parent", data_schema=PARENT_SCHEMA, errors=errors,  # type: ignore[attr-defined]
                                    description_placeholders=self._placeholders())

    async def async_step_enhanced_confirm(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input["can_repair"]:
                return await self.async_step_enhanced_run()
            errors["can_repair"] = "must_confirm"
        return self.async_show_form(step_id="enhanced_confirm", data_schema=CONFIRM_SCHEMA, errors=errors,  # type: ignore[attr-defined]
                                    description_placeholders=self._placeholders())

    async def async_step_enhanced_run(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if self._task is None:
            manager = manager_of(self._enhanced_entry())
            if manager is None:
                return self._enhanced_finish("enhanced_not_connected")
            # The switch belongs to the manager; the flow only waits for it, so closing the flow (which
            # cancels this task) leaves the switch running.
            switch = manager.async_start_enhanced(watch_parent=self._parent != PARENT_NONE)
            self._task = self.hass.async_create_task(_wait(switch))
        if not self._task.done():
            return self.async_show_progress(step_id="enhanced_run", progress_action="enhanced_run",  # type: ignore[attr-defined]
                                            progress_task=self._task,
                                            description_placeholders=self._placeholders())
        try:
            self._outcome = self._task.result()
        except (HomeAssistantError, asyncio.CancelledError):
            self._outcome = "not_connected"
        return self.async_show_progress_done(next_step_id="enhanced_done")  # type: ignore[attr-defined]

    async def async_step_enhanced_done(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        return self._enhanced_finish("enabled" if self._outcome == "enhanced" else f"enhanced_{self._outcome}")


async def _wait(switch: asyncio.Task[str]) -> str:
    return await asyncio.shield(switch)
