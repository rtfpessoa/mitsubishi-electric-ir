"""Tests for the setup form."""

import pytest
from homeassistant.components.infrared import DOMAIN as INFRARED_DOMAIN
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.infrared import EMITTER_ENTITY_ID

from custom_components.mitsubishi_electric_ir.const import CONF_EMITTER, DOMAIN


@pytest.mark.usefixtures("mock_infrared_emitter_entity")
async def test_should_create_entry_when_emitter_chosen(hass: HomeAssistant) -> None:
    """Choosing the emitter is all the setup there is."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert (result["type"], result["step_id"]) == (FlowResultType.FORM, "user")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EMITTER: EMITTER_ENTITY_ID}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_EMITTER: EMITTER_ENTITY_ID}


@pytest.mark.usefixtures("mock_infrared_emitter_entity")
async def test_should_abort_when_emitter_already_used(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """One emitter drives one Mitsubishi AC."""
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EMITTER: EMITTER_ENTITY_ID}
    )
    assert (result["type"], result["reason"]) == (
        FlowResultType.ABORT,
        "already_configured",
    )


async def test_should_abort_when_no_emitter(hass: HomeAssistant) -> None:
    """Without an emitter there is nothing to choose."""
    assert await async_setup_component(hass, INFRARED_DOMAIN, {})
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert (result["type"], result["reason"]) == (
        FlowResultType.ABORT,
        "no_infrared_emitters",
    )
