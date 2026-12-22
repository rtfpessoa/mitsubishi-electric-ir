"""Tests for the setup and settings forms."""

from typing import Any

import pytest
from homeassistant.components.infrared import DOMAIN as INFRARED_DOMAIN
from homeassistant.components.infrared import async_get_emitters, async_get_receivers
from homeassistant.components.infrared.const import DATA_COMPONENT
from homeassistant.config_entries import SOURCE_USER, ConfigFlowResult
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.infrared import (
    EMITTER_ENTITY_ID,
    RECEIVER_ENTITY_ID,
)
from pytest_homeassistant.components.infrared.common import (
    MockInfraredEmitterEntity,
    MockInfraredReceiverEntity,
)

from custom_components.mitsubishi_electric_ir.const import (
    CONF_EMITTER,
    CONF_FAN_SPEEDS,
    CONF_RECEIVER,
    CONF_TEMPERATURE_SENSOR,
    DOMAIN,
)

from .conftest import CLIMATE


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


@pytest.mark.usefixtures(
    "mock_infrared_emitter_entity", "mock_infrared_receiver_entity"
)
async def test_should_store_receiver_when_chosen(hass: HomeAssistant) -> None:
    """A receiver is optional and offered when there is one."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert CONF_RECEIVER in result["data_schema"].schema
    data = {CONF_EMITTER: EMITTER_ENTITY_ID, CONF_RECEIVER: RECEIVER_ENTITY_ID}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], data)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == data


@pytest.mark.usefixtures("mock_infrared_emitter_entity")
async def test_should_not_offer_receiver_when_none_exists(hass: HomeAssistant) -> None:
    """An empty picker would only confuse."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert CONF_RECEIVER not in result["data_schema"].schema


async def test_should_add_and_clear_receiver_when_reconfigured(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    setup_defaults: MockInfraredEmitterEntity,
    mock_infrared_receiver_entity: MockInfraredReceiverEntity,
) -> None:
    """A receiver can be added later and taken away again."""
    both = {CONF_EMITTER: EMITTER_ENTITY_ID, CONF_RECEIVER: RECEIVER_ENTITY_ID}
    for data in (both, {CONF_EMITTER: EMITTER_ENTITY_ID}):
        result = await entry.start_reconfigure_flow(hass)
        assert (result["type"], result["step_id"]) == (
            FlowResultType.FORM,
            "reconfigure",
        )
        result = await hass.config_entries.flow.async_configure(result["flow_id"], data)
        await hass.async_block_till_done()
        assert (result["type"], result["reason"]) == (
            FlowResultType.ABORT,
            "reconfigure_successful",
        )
        assert entry.data == data


async def test_should_refuse_emitter_of_another_ac_when_reconfigured(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    setup_defaults: MockInfraredEmitterEntity,
) -> None:
    """Two entries on one emitter would fight over the same AC."""
    other = MockConfigEntry(domain=DOMAIN, data={CONF_EMITTER: "infrared.other"})
    other.add_to_hass(hass)
    result = await other.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EMITTER: EMITTER_ENTITY_ID}
    )
    assert (result["type"], result["reason"]) == (
        FlowResultType.ABORT,
        "already_configured",
    )
    assert other.data == {CONF_EMITTER: "infrared.other"}


async def test_should_apply_options_and_clear_them(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    setup_defaults: MockInfraredEmitterEntity,
) -> None:
    """Options take effect at once, and a cleared sensor is removed."""
    hass.states.async_set(
        "sensor.room",
        "21",
        {"device_class": "temperature", "unit_of_measurement": "°C"},
    )
    options = {CONF_TEMPERATURE_SENSOR: "sensor.room", CONF_FAN_SPEEDS: "3"}
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert (result["type"], result["step_id"]) == (FlowResultType.FORM, "init")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], options
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == options
    attributes = hass.states.get(CLIMATE).attributes
    assert attributes["current_temperature"] == 21
    assert "4" not in attributes["fan_modes"]

    result = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_FAN_SPEEDS: "4"}
    )
    await hass.async_block_till_done()
    assert entry.options == {CONF_FAN_SPEEDS: "4"}
    assert hass.states.get(CLIMATE).attributes["current_temperature"] is None


async def test_should_abort_reconfigure_when_no_emitter(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """There is nothing to choose once every emitter is gone."""
    assert await async_setup_component(hass, INFRARED_DOMAIN, {})
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    assert (result["type"], result["reason"]) == (
        FlowResultType.ABORT,
        "no_infrared_emitters",
    )


def suggested(result: ConfigFlowResult) -> dict[str, Any]:
    """Return what a form is prefilled with."""
    return {
        str(field): field.description["suggested_value"]
        for field in result["data_schema"].schema
        if field.description and "suggested_value" in field.description
    }


async def test_should_keep_receiver_when_reconfigured_while_it_is_not_loaded(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    setup_with_receiver: MockInfraredEmitterEntity,
    mock_infrared_receiver_entity: MockInfraredReceiverEntity,
) -> None:
    """Its integration may be reloading. The form must not drop it silently."""
    await mock_infrared_receiver_entity.async_remove()
    assert async_get_receivers(hass) == []
    result = await entry.start_reconfigure_flow(hass)
    prefilled = suggested(result)
    assert prefilled == dict(entry.data)
    assert prefilled[CONF_RECEIVER] == RECEIVER_ENTITY_ID
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], prefilled
    )
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_RECEIVER] == RECEIVER_ENTITY_ID


async def test_should_not_offer_receiver_that_was_deleted(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    setup_with_receiver: MockInfraredEmitterEntity,
) -> None:
    """A deleted receiver would only make the form fail."""
    er.async_get(hass).async_remove(RECEIVER_ENTITY_ID)
    await hass.async_block_till_done()
    result = await entry.start_reconfigure_flow(hass)
    assert suggested(result) == {CONF_EMITTER: EMITTER_ENTITY_ID}
    assert CONF_RECEIVER not in result["data_schema"].schema


@pytest.mark.usefixtures("mock_infrared_receiver_entity")
async def test_should_abort_when_emitter_used_and_receiver_given(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    setup_defaults: MockInfraredEmitterEntity,
) -> None:
    """Adding a receiver does not make it another air conditioner."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_EMITTER: EMITTER_ENTITY_ID, CONF_RECEIVER: RECEIVER_ENTITY_ID},
    )
    assert result["reason"] == "already_configured"


async def test_should_prefill_options(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    setup_defaults: MockInfraredEmitterEntity,
) -> None:
    """Opening the settings shows what is set."""
    options = {CONF_TEMPERATURE_SENSOR: "sensor.room", CONF_FAN_SPEEDS: "3"}
    hass.config_entries.async_update_entry(entry, options=options)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert suggested(result) == options


async def test_should_keep_emitter_when_reconfigured_while_it_is_not_loaded(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    setup_defaults: MockInfraredEmitterEntity,
) -> None:
    """The Broadlink integration may be reloading, even when it has the only one."""
    await setup_defaults.async_remove()
    assert async_get_emitters(hass) == []
    result = await entry.start_reconfigure_flow(hass)
    assert suggested(result) == {CONF_EMITTER: EMITTER_ENTITY_ID}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], suggested(result)
    )
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {CONF_EMITTER: EMITTER_ENTITY_ID}


async def test_should_not_prefill_deleted_receiver_when_another_exists(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    setup_with_receiver: MockInfraredEmitterEntity,
) -> None:
    """Submitting the form unchanged must work."""
    other = MockInfraredReceiverEntity("other", "Other receiver")
    await hass.data[DATA_COMPONENT].async_add_entities([other])
    er.async_get(hass).async_remove(RECEIVER_ENTITY_ID)
    await hass.async_block_till_done()
    result = await entry.start_reconfigure_flow(hass)
    assert CONF_RECEIVER in result["data_schema"].schema
    assert suggested(result) == {CONF_EMITTER: EMITTER_ENTITY_ID}
