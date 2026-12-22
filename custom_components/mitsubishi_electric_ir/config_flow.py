"""Setup and settings forms for the Mitsubishi Electric IR integration."""

from collections.abc import Mapping
from typing import Any, override

import probatio
from homeassistant.components.infrared import DOMAIN as INFRARED_DOMAIN
from homeassistant.components.infrared import async_get_emitters, async_get_receivers
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
    OptionsFlowWithReload,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    SelectSelector,
    SelectSelectorConfig,
)

from .const import (
    CONF_EMITTER,
    CONF_FAN_SPEEDS,
    CONF_HUMIDITY_SENSOR,
    CONF_RECEIVER,
    CONF_TEMPERATURE_SENSOR,
    DOMAIN,
    FOUR_SPEEDS,
    THREE_SPEEDS,
)
from .device import async_entity_exists


def _infrared_selector(entities: list[str]) -> EntitySelector:
    """Return a picker for these infrared entities."""
    return EntitySelector(
        EntitySelectorConfig(domain=INFRARED_DOMAIN, include_entities=entities)
    )


def _sensor_selector(device_class: SensorDeviceClass) -> EntitySelector:
    """Return a picker for sensors of one kind."""
    return EntitySelector(
        EntitySelectorConfig(domain=SENSOR_DOMAIN, device_class=device_class)
    )


def _with_current(
    hass: HomeAssistant, loaded: list[str], current: str | None
) -> list[str]:
    """Return the loaded entities and the current one, unless it was deleted.

    The integration of the current one may be reloading or disabled for now.
    """
    if current is None or current in loaded or not async_entity_exists(hass, current):
        return loaded
    return [*loaded, current]


def _infrared_schema(
    hass: HomeAssistant, current: Mapping[str, Any]
) -> probatio.Schema:
    """Return the form for the infrared entities. A receiver is optional."""
    emitters = _with_current(hass, async_get_emitters(hass), current.get(CONF_EMITTER))
    receivers = _with_current(
        hass, async_get_receivers(hass), current.get(CONF_RECEIVER)
    )
    fields: dict[probatio.Marker, EntitySelector] = {
        probatio.Required(CONF_EMITTER): _infrared_selector(emitters)
    }
    if receivers:
        fields[probatio.Optional(CONF_RECEIVER)] = _infrared_selector(receivers)
    return probatio.Schema(fields)


OPTIONS_SCHEMA = probatio.Schema(
    {
        probatio.Optional(CONF_TEMPERATURE_SENSOR): _sensor_selector(
            SensorDeviceClass.TEMPERATURE
        ),
        probatio.Optional(CONF_HUMIDITY_SENSOR): _sensor_selector(
            SensorDeviceClass.HUMIDITY
        ),
        probatio.Required(CONF_FAN_SPEEDS, default=FOUR_SPEEDS): SelectSelector(
            SelectSelectorConfig(
                options=[THREE_SPEEDS, FOUR_SPEEDS], translation_key=CONF_FAN_SPEEDS
            )
        ),
    }
)


class MitsubishiElectricIrConfigFlow(ConfigFlow, domain=DOMAIN):
    """Ask which infrared entities reach the air conditioner."""

    VERSION = 1

    @staticmethod
    @callback
    @override
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the settings form."""
        return MitsubishiElectricIrOptionsFlow()

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Set up an air conditioner."""
        if not async_get_emitters(self.hass):
            return self.async_abort(reason="no_infrared_emitters")
        if user_input is not None:
            self._abort_if_emitter_used(user_input)
            return self.async_create_entry(title="Mitsubishi AC", data=user_input)
        return self.async_show_form(
            step_id="user", data_schema=_infrared_schema(self.hass, {})
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose other infrared entities."""
        entry = self._get_reconfigure_entry()
        if not _with_current(
            self.hass, async_get_emitters(self.hass), entry.data[CONF_EMITTER]
        ):
            return self.async_abort(reason="no_infrared_emitters")
        if user_input is not None:
            self._abort_if_emitter_used(user_input)
            # Replacing the data removes a receiver that was cleared.
            return self.async_update_reload_and_abort(entry, data=user_input)
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                _infrared_schema(self.hass, entry.data),
                {
                    k: v
                    for k, v in entry.data.items()
                    if async_entity_exists(self.hass, v)
                },
            ),
        )

    @callback
    def _abort_if_emitter_used(self, user_input: dict[str, Any]) -> None:
        """Abort when another entry already sends through this emitter."""
        self._async_abort_entries_match({CONF_EMITTER: user_input[CONF_EMITTER]})


class MitsubishiElectricIrOptionsFlow(OptionsFlowWithReload):
    """Ask for the sensors and the features of the unit."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the settings."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                OPTIONS_SCHEMA, self.config_entry.options
            ),
        )
