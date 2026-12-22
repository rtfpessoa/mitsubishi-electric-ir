"""Thermostat for a Mitsubishi Electric air conditioner."""

import math
from typing import Any, override

from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.const import (
    ATTR_TEMPERATURE,
    ATTR_UNIT_OF_MEASUREMENT,
    UnitOfTemperature,
)
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util.unit_conversion import TemperatureConverter

from .ac_state import MAX_TEMP, MIN_TEMP, MODES, VANES, AcState
from .const import CONF_HUMIDITY_SENSOR, CONF_TEMPERATURE_SENSOR
from .device import MitsubishiConfigEntry
from .entity import MitsubishiControl

# The air conditioner puts the commands of all platforms in order.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MitsubishiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the thermostat."""
    async_add_entities([MitsubishiElectricAc(entry)])


def _mode_changes(hvac_mode: HVACMode) -> dict[str, Any]:
    """Return the settings a mode changes. Off keeps the last active mode."""
    if hvac_mode == HVACMode.OFF:
        return {"power": False}
    return {"power": True, "mode": HVACMode(hvac_mode)}


class MitsubishiElectricAc(MitsubishiControl, RestoreEntity, ClimateEntity):
    """Air conditioner that listens to infrared but never answers."""

    _attr_name = None
    _attr_assumed_state = True
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_target_temperature_step = 1.0
    _attr_min_temp = float(MIN_TEMP)
    _attr_max_temp = float(MAX_TEMP)
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.FAN_MODE
        | ClimateEntityFeature.SWING_MODE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )

    def __init__(self, entry: MitsubishiConfigEntry) -> None:
        """Offer what the frames can carry."""
        super().__init__(entry, "ac")
        # Version 0.1.0 used the entry ID alone.
        self._attr_unique_id = entry.entry_id
        self._attr_hvac_modes = [HVACMode.OFF, *MODES]
        self._attr_fan_modes = self._ac.fan_modes
        self._attr_swing_modes = list(VANES)
        self._temperature_sensor = entry.options.get(CONF_TEMPERATURE_SENSOR)
        self._humidity_sensor = entry.options.get(CONF_HUMIDITY_SENSOR)

    @override
    async def async_added_to_hass(self) -> None:
        """Restore the settings when an older version saved them here."""
        await super().async_added_to_hass()
        if (
            self._ac.needs_restore
            and (saved := await self.async_get_last_extra_data())
            and (state := AcState.from_dict(saved.as_dict()))
        ):
            self._ac.async_update(state)
        if sensors := [
            s for s in (self._temperature_sensor, self._humidity_sensor) if s
        ]:
            self.async_on_remove(
                async_track_state_change_event(self.hass, sensors, self._room_changed)
            )
            self._read_room()

    @property
    @override
    def extra_restore_state_data(self) -> AcState:
        """Save them here too, so that an older version can still go on."""
        return self._ac.state

    @callback
    def _room_changed(self, _: Event[EventStateChangedData]) -> None:
        """Show a new reading."""
        self._read_room()
        self.async_write_ha_state()

    @callback
    def _read_room(self) -> None:
        """Take the room readings from the linked sensors."""
        value, unit = self._reading(self._temperature_sensor)
        if value is not None:
            value = TemperatureConverter.convert(
                value,
                unit or self.hass.config.units.temperature_unit,
                UnitOfTemperature.CELSIUS,
            )
        self._attr_native_current_temperature = value
        self._attr_current_humidity, _ = self._reading(self._humidity_sensor)

    def _reading(self, sensor: str | None) -> tuple[float | None, str | None]:
        """Return a sensor's number and unit, or nothing when it has no number."""
        if sensor is None or (state := self.hass.states.get(sensor)) is None:
            return None, None
        try:
            value = float(state.state)
        except ValueError:
            return None, None
        if not math.isfinite(value):
            return None, None
        return value, state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)

    @property
    @override
    def hvac_mode(self) -> HVACMode:
        """Return the assumed mode."""
        return self._ac.state.mode if self._ac.state.power else HVACMode.OFF

    @property
    @override
    def native_target_temperature(self) -> float:
        """Return the assumed target."""
        return self._ac.state.temperature

    @property
    @override
    def fan_mode(self) -> str:
        """Return the assumed fan speed."""
        return self._ac.state.fan

    @property
    @override
    def swing_mode(self) -> str:
        """Return the assumed vertical vane position."""
        return self._ac.state.vane

    @override
    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Change the mode. Off is always sent, as the handset may have changed it."""
        await self._ac.async_change(
            self._context, send_when_off=True, **_mode_changes(hvac_mode)
        )

    @override
    async def async_turn_on(self) -> None:
        """Turn on in the last active mode."""
        await self._ac.async_change(self._context, power=True)

    @override
    async def async_turn_off(self) -> None:
        """Turn off."""
        await self.async_set_hvac_mode(HVACMode.OFF)

    @override
    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Change the temperature, and the mode when one is given."""
        changes: dict[str, Any] = {"temperature": round(kwargs[ATTR_TEMPERATURE])}
        hvac_mode: HVACMode | None = kwargs.get(ATTR_HVAC_MODE)
        if hvac_mode is not None:
            self._valid_mode_or_raise("hvac", hvac_mode, self.hvac_modes)
            changes |= _mode_changes(hvac_mode)
        await self._ac.async_change(
            self._context, send_when_off=hvac_mode is not None, **changes
        )

    @override
    async def async_set_fan_mode(self, fan_mode: str) -> None:
        """Change the fan speed."""
        await self._ac.async_change(self._context, fan=fan_mode)

    @override
    async def async_set_swing_mode(self, swing_mode: str) -> None:
        """Change the vertical vane."""
        await self._ac.async_change(self._context, vane=swing_mode)
