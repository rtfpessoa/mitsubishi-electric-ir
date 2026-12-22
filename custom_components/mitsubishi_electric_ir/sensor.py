"""Times of the last signals and of the next automatic switch."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import override

from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .device import AirConditioner, MitsubishiConfigEntry
from .entity import MitsubishiEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class TimeDescription(SensorEntityDescription):
    """Describes a time that the air conditioner object keeps."""

    value: Callable[[AirConditioner], datetime | None]


LAST_COMMAND = TimeDescription(
    key="last_command",
    device_class=SensorDeviceClass.TIMESTAMP,
    entity_category=EntityCategory.DIAGNOSTIC,
    value=lambda ac: ac.last_command,
)
LAST_HANDSET_SIGNAL = TimeDescription(
    key="last_handset_signal",
    device_class=SensorDeviceClass.TIMESTAMP,
    entity_category=EntityCategory.DIAGNOSTIC,
    value=lambda ac: ac.last_handset_signal,
)


def _next_switch(ac: AirConditioner, *, power: bool) -> datetime | None:
    """Return when a timer turns the unit on or off, if one is running."""
    switch = ac.timers.next
    return switch.at if switch is not None and switch.power is power else None


TIMERS = (
    TimeDescription(
        key="turns_off_at",
        device_class=SensorDeviceClass.TIMESTAMP,
        value=lambda ac: _next_switch(ac, power=False),
    ),
    TimeDescription(
        key="turns_back_on_at",
        device_class=SensorDeviceClass.TIMESTAMP,
        value=lambda ac: _next_switch(ac, power=True),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MitsubishiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the times that this setup can know."""
    sensors = [TimeSensor(entry, description) for description in TIMERS]
    sensors.append(LastTimeSensor(entry, LAST_COMMAND))
    handset = LastTimeSensor(entry, LAST_HANDSET_SIGNAL)
    if entry.runtime_data.receiver is not None:
        sensors.append(handset)
    elif left_over := er.async_get(hass).async_get_entity_id(
        SENSOR_DOMAIN, DOMAIN, str(handset.unique_id)
    ):
        er.async_get(hass).async_remove(left_over)
    async_add_entities(sensors)


class TimeSensor(MitsubishiEntity, SensorEntity):
    """One of the times."""

    entity_description: TimeDescription

    def __init__(
        self, entry: MitsubishiConfigEntry, description: TimeDescription
    ) -> None:
        """Show one of the times."""
        super().__init__(entry, description.key)
        self.entity_description = description

    @property
    @override
    def native_value(self) -> datetime | None:
        """Return the time."""
        return self.entity_description.value(self._ac)


class LastTimeSensor(TimeSensor, RestoreSensor):
    """A time that survives a restart."""

    _restored: datetime | None = None

    @override
    async def async_added_to_hass(self) -> None:
        """Restore the time from before the restart."""
        await super().async_added_to_hass()
        saved = await self.async_get_last_sensor_data()
        if saved is not None and isinstance(saved.native_value, datetime):
            self._restored = saved.native_value

    @property
    @override
    def native_value(self) -> datetime | None:
        """Return the time."""
        return super().native_value or self._restored
