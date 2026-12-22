"""Position of the horizontal vane."""

from typing import override

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .ac_state import WIDE_VANES
from .device import MitsubishiConfigEntry
from .entity import MitsubishiControl

# The air conditioner puts the commands of all platforms in order.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MitsubishiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the horizontal vane."""
    async_add_entities([HorizontalVane(entry)])


class HorizontalVane(MitsubishiControl, SelectEntity):
    """The left and right vane, which some units move by hand only."""

    _attr_assumed_state = True
    _attr_entity_registry_enabled_default = False

    def __init__(self, entry: MitsubishiConfigEntry) -> None:
        """Offer the positions a frame can carry."""
        super().__init__(entry, "horizontal_vane")
        self._attr_options = list(WIDE_VANES)

    @property
    @override
    def current_option(self) -> str:
        """Return the assumed position."""
        return self._ac.state.wide_vane

    @override
    async def async_select_option(self, option: str) -> None:
        """Move the vane."""
        await self._ac.async_change(self._context, wide_vane=option)
