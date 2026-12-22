"""Buttons that start Powerful mode and cancel the timers."""

from typing import override

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .device import MitsubishiConfigEntry
from .entity import MitsubishiControl, MitsubishiEntity

# The air conditioner puts the commands of all platforms in order.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MitsubishiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the buttons."""
    async_add_entities(
        [PowerfulButton(entry, "powerful"), CancelTimersButton(entry, "cancel_timers")]
    )


class PowerfulButton(MitsubishiControl, ButtonEntity):
    """A button, not a switch, because the unit ends Powerful by itself."""

    _attr_entity_registry_enabled_default = False

    @override
    async def async_press(self) -> None:
        """Start Powerful mode."""
        await self._ac.async_start_powerful(self._context)


class CancelTimersButton(MitsubishiEntity, ButtonEntity):
    """Stops the running timer. It works without the emitter."""

    @override
    async def async_press(self) -> None:
        """Cancel both timers and keep their settings."""
        self._ac.timers.async_cancel()
