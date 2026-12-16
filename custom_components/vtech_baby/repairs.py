"""Repairs: the fix flow for the offer of enhanced security runs the same steps as reconfigure."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.components.repairs import RepairsFlow
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN

from .enhanced import EnhancedSteps


class EnhancedRepairFlow(EnhancedSteps, RepairsFlow):
    def __init__(self, entry: ConfigEntry) -> None:
        self._entry = entry

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        return await self.async_step_enhanced()

    async def async_step_enhanced_enabled(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """The last page after a switch: success alone would show only Home Assistant's own text."""
        return self.async_create_entry(data={})                  # Repairs deletes the issue

    def _enhanced_entry(self) -> ConfigEntry:
        return self._entry

    def _enhanced_finish(self, outcome: str) -> FlowResult:
        if outcome == "enabled":
            return self.async_show_form(step_id="enhanced_enabled", data_schema=vol.Schema({}),
                                        description_placeholders=self._placeholders())
        return self.async_abort(reason=outcome, description_placeholders=self._placeholders())


class EntryGoneFlow(RepairsFlow):
    """The issue outlived its camera's entry: drop it."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        ir.async_delete_issue(self.hass, DOMAIN, self.issue_id)
        return self.async_abort(reason="entry_removed")


async def async_create_fix_flow(hass: HomeAssistant, issue_id: str,
                                data: dict[str, Any] | None) -> RepairsFlow:
    entry = hass.config_entries.async_get_entry((data or {}).get("entry_id", ""))
    return EnhancedRepairFlow(entry) if entry is not None else EntryGoneFlow()
