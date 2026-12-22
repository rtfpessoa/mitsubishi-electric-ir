"""Button that starts Powerful mode."""

from typing import override

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .device import MitsubishiConfigEntry
from .entity import MitsubishiControl

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MitsubishiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the Powerful button."""
    async_add_entities([PowerfulButton(entry, "powerful")])


class PowerfulButton(MitsubishiControl, ButtonEntity):
    """A button, not a switch, because the unit ends Powerful by itself."""

    _attr_entity_registry_enabled_default = False

    @override
    async def async_press(self) -> None:
        """Start Powerful mode."""
        await self._ac.async_start_powerful(self._context)
