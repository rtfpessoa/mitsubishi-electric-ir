"""Setup form for the Mitsubishi Electric IR integration."""

from typing import Any, override

import probatio
from homeassistant.components.infrared import DOMAIN as INFRARED_DOMAIN
from homeassistant.components.infrared import async_get_emitters
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.selector import EntitySelector, EntitySelectorConfig

from .const import CONF_EMITTER, DOMAIN


class MitsubishiElectricIrConfigFlow(ConfigFlow, domain=DOMAIN):
    """Ask which emitter points at the air conditioner."""

    VERSION = 1

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the emitter choice."""
        emitters = async_get_emitters(self.hass)
        if not emitters:
            return self.async_abort(reason="no_infrared_emitters")
        if user_input is not None:
            self._async_abort_entries_match(user_input)
            return self.async_create_entry(title="Mitsubishi AC", data=user_input)
        selector = EntitySelector(
            EntitySelectorConfig(domain=INFRARED_DOMAIN, include_entities=emitters)
        )
        return self.async_show_form(
            step_id="user",
            data_schema=probatio.Schema({probatio.Required(CONF_EMITTER): selector}),
        )
