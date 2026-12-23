"""Settings of the timers that turn the unit off after a while and back on later."""

from typing import override

from homeassistant.components.number import NumberDeviceClass, NumberEntity
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .device import MitsubishiConfigEntry
from .entity import MitsubishiEntity
from .timers import MAX_MINUTES, STEP_MINUTES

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
    """Minutes until the unit switches itself. Zero means never."""

    _attr_device_class = NumberDeviceClass.DURATION
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_max_value = MAX_MINUTES
    _attr_native_min_value = 0
    _attr_native_step = STEP_MINUTES
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES

    def __init__(self, entry: MitsubishiConfigEntry, key: str, *, power: bool) -> None:
        """Set the timer that switches to this power."""
        super().__init__(entry, key)
        self._power = power

    @property
    @override
    def native_value(self) -> int:
        """Return the setting."""
        return self._ac.timers.after[self._power] * STEP_MINUTES

    @override
    async def async_set_native_value(self, value: float) -> None:
        """Change the setting."""
        await self._ac.async_set_timer(self._context, power=self._power, minutes=value)
