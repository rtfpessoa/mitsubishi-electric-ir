"""Diagnostics for the Mitsubishi Electric IR integration."""

from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant

from .device import MitsubishiConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: MitsubishiConfigEntry
) -> dict[str, Any]:
    """Return the setup and, once it is loaded, the settings and last frames."""
    report: dict[str, Any] = {
        "data": dict(entry.data),
        "options": dict(entry.options),
    }
    if entry.state is not ConfigEntryState.LOADED:
        return report
    ac = entry.runtime_data
    return report | {
        "settings": ac.state.as_dict(),
        "timers": ac.timers.as_dict(),
        "last_frame_sent": ac.last_frame_sent and ac.last_frame_sent.hex(),
        "last_frame_heard": ac.last_frame_heard and ac.last_frame_heard.hex(),
    }
