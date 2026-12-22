"""Settings that turn the air conditioner off after a while and back on later."""

from typing import override

from homeassistant.components.number import NumberDeviceClass, NumberEntity
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .device import MitsubishiConfigEntry
from .entity import MitsubishiEntity
from .timers import MAX_HOURS

# The air conditioner puts the commands of all platforms in order.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MitsubishiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a setting per timer."""
    async_add_entities(
        [
            TimerNumber(entry, "turn_off_after", power=False),
            TimerNumber(entry, "turn_back_on_after", power=True),
        ]
    )


class TimerNumber(MitsubishiEntity, NumberEntity):
    """Hours until a timer switches the unit. Zero means never."""

    _attr_device_class = NumberDeviceClass.DURATION
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_max_value = MAX_HOURS
    _attr_native_min_value = 0
    _attr_native_step = 0.5
    _attr_native_unit_of_measurement = UnitOfTime.HOURS

    def __init__(self, entry: MitsubishiConfigEntry, key: str, *, power: bool) -> None:
        """Set the timer that switches to this power."""
        super().__init__(entry, key)
        self._power = power

    @property
    @override
    def native_value(self) -> float:
        """Return the setting."""
        return self._ac.timers.hours[self._power]

    @override
    async def async_set_native_value(self, value: float) -> None:
        """Change the setting."""
        await self._ac.timers.async_set_hours(power=self._power, hours=value)
