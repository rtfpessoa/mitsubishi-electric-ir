"""Thermostat for a Mitsubishi Electric air conditioner."""

import asyncio
from dataclasses import replace
from typing import Any, override

from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.components.infrared import InfraredEmitterConsumerEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .ac_state import FANS, MAX_TEMP, MIN_TEMP, MODES, VANES, AcState
from .const import CONF_EMITTER, DOMAIN

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the thermostat."""
    async_add_entities([MitsubishiElectricAc(entry)])


def _mode_changes(hvac_mode: HVACMode) -> dict[str, Any]:
    """Return the settings a mode changes. Off keeps the last active mode."""
    if hvac_mode == HVACMode.OFF:
        return {"power": False}
    return {"power": True, "mode": HVACMode(hvac_mode)}


class MitsubishiElectricAc(InfraredEmitterConsumerEntity, RestoreEntity, ClimateEntity):
    """Air conditioner that listens to infrared but never answers."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_translation_key = "ac"
    _attr_should_poll = False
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

    def __init__(self, entry: ConfigEntry) -> None:
        """Start from the default settings."""
        self._infrared_emitter_entity_id = entry.data[CONF_EMITTER]
        self._send_lock = asyncio.Lock()
        self._attr_hvac_modes = [HVACMode.OFF, *MODES]
        self._attr_fan_modes = list(FANS)
        self._attr_swing_modes = list(VANES)
        self._attr_unique_id = entry.entry_id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Mitsubishi Electric",
        )
        self._show(AcState())

    @override
    async def async_added_to_hass(self) -> None:
        """Restore the settings, since infrared cannot read them back."""
        await super().async_added_to_hass()
        if (saved := await self.async_get_last_extra_data()) and (
            state := AcState.from_dict(saved.as_dict())
        ):
            self._show(state)

    @property
    @override
    def extra_restore_state_data(self) -> AcState:
        """Return the settings to save for the next restart."""
        return self._state

    @callback
    def _show(self, state: AcState) -> None:
        """Make these the assumed settings."""
        self._state = state
        self._attr_hvac_mode = state.mode if state.power else HVACMode.OFF
        self._attr_native_target_temperature = float(state.temperature)
        self._attr_fan_mode = state.fan
        self._attr_swing_mode = state.vane

    async def _change(self, *, send_when_off: bool = False, **changes: Any) -> None:
        """Send the changed settings, and assume them only if sending worked."""
        async with self._send_lock:
            state = replace(self._state, **changes)
            if state.power or send_when_off:
                await self._send_command(state.to_command())
            self._show(state)
        self.async_write_ha_state()

    @override
    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Change the mode. Off is always sent, as the handset may have changed it."""
        await self._change(send_when_off=True, **_mode_changes(hvac_mode))

    @override
    async def async_turn_on(self) -> None:
        """Turn on in the last active mode."""
        await self._change(power=True)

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
        await self._change(send_when_off=hvac_mode is not None, **changes)

    @override
    async def async_set_fan_mode(self, fan_mode: str) -> None:
        """Change the fan speed."""
        await self._change(fan=fan_mode)

    @override
    async def async_set_swing_mode(self, swing_mode: str) -> None:
        """Change the vertical vane."""
        await self._change(vane=swing_mode)
