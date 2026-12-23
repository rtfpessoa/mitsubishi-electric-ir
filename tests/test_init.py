"""Tests for setup, linked entities and diagnostics."""

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.diagnostics import (
    get_diagnostics_for_config_entry,
)
from pytest_homeassistant.components.infrared import (
    EMITTER_ENTITY_ID,
    RECEIVER_ENTITY_ID,
)
from pytest_homeassistant.components.infrared.common import MockInfraredEmitterEntity
from pytest_homeassistant.typing import ClientSessionGenerator

from custom_components.mitsubishi_electric_ir.const import (
    CONF_EMITTER,
    CONF_RECEIVER,
    CONF_TEMPERATURE_SENSOR,
)

from .conftest import CLIMATE, call_climate, sent, set_up


@pytest.mark.usefixtures("mock_infrared_receiver_entity")
async def test_should_retry_when_emitter_is_gone(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """A removed Broadlink is reported on the integration card."""
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.error_reason_translation_key == "emitter_missing"
    assert entry.error_reason_translation_placeholders == {"entity": EMITTER_ENTITY_ID}


async def test_should_follow_renamed_entities(
    hass: HomeAssistant,
    setup_with_receiver: MockInfraredEmitterEntity,
    entry: MockConfigEntry,
) -> None:
    """Renaming a linked entity must not break the AC."""
    registry = er.async_get(hass)
    sensor = registry.async_get_or_create("sensor", "test", "room")
    hass.config_entries.async_update_entry(
        entry, options={CONF_TEMPERATURE_SENSOR: sensor.entity_id}
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    registry.async_update_entity(EMITTER_ENTITY_ID, new_entity_id="infrared.blaster")
    await hass.async_block_till_done()
    registry.async_update_entity(RECEIVER_ENTITY_ID, new_entity_id="infrared.ear")
    await hass.async_block_till_done()
    registry.async_update_entity(sensor.entity_id, new_entity_id="sensor.lounge")
    await hass.async_block_till_done()
    assert entry.data == {
        CONF_EMITTER: "infrared.blaster",
        CONF_RECEIVER: "infrared.ear",
    }
    assert entry.options == {CONF_TEMPERATURE_SENSOR: "sensor.lounge"}
    await call_climate(hass, "set_hvac_mode", hvac_mode="cool")
    assert len(sent(setup_with_receiver)) == 1


async def test_should_report_problem_when_emitter_is_removed(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, entry: MockConfigEntry
) -> None:
    """Removing the emitter shows up without a restart."""
    er.async_get(hass).async_remove(EMITTER_ENTITY_ID)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_should_ignore_other_registry_changes(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, entry: MockConfigEntry
) -> None:
    """A new icon on the emitter is no reason to reload."""
    before = entry.runtime_data
    er.async_get(hass).async_update_entity(EMITTER_ENTITY_ID, icon="mdi:remote")
    await hass.async_block_till_done()
    assert entry.runtime_data is before


async def test_should_describe_state_in_diagnostics(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    entry: MockConfigEntry,
    mock_infrared_emitter_entity: MockInfraredEmitterEntity,
) -> None:
    """Diagnostics hold the settings and the last frames."""
    await set_up(hass, entry)
    await call_climate(hass, "set_temperature", temperature=22, hvac_mode="cool")
    report = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert report == {
        "data": {CONF_EMITTER: EMITTER_ENTITY_ID},
        "options": {},
        "settings": {
            "power": True,
            "mode": "cool",
            "temperature": 22,
            "fan": "auto",
            "vane": "auto",
            "wide_vane": "center",
            "econo_cool": False,
            "night_mode": False,
        },
        "timers": {
            "off_after": 0,
            "on_after": 0,
            "wanted": {"off": None, "on": None},
            "expected": {"off": None, "on": None},
        },
        "last_frame_sent": "23cb260100201806364000000000000000c9",
        "last_frame_heard": None,
    }
    assert hass.states.get(CLIMATE).state == "cool"


async def test_should_release_entities_when_unloaded(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, entry: MockConfigEntry
) -> None:
    """Removed entities must not be called again."""
    ac = entry.runtime_data
    assert ac._listeners
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert not ac._listeners


@pytest.mark.usefixtures("mock_infrared_receiver_entity")
async def test_should_give_diagnostics_when_emitter_is_gone(
    hass: HomeAssistant, hass_client: ClientSessionGenerator, entry: MockConfigEntry
) -> None:
    """That is when someone needs them."""
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    report = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert report == {"data": {CONF_EMITTER: EMITTER_ENTITY_ID}, "options": {}}


async def test_should_set_up_when_emitter_loads_later(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """At startup the emitter is registered before its integration is ready."""
    er.async_get(hass).async_get_or_create(
        "infrared", "broadlink", "rm4", suggested_object_id="test_ir_emitter"
    )
    assert hass.states.get(EMITTER_ENTITY_ID) is None
    await set_up(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(CLIMATE).state == "unavailable"


async def test_should_pass_on_who_sent_the_command(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """The logbook shows who used the emitter."""
    context = Context()
    await hass.services.async_call(
        "climate", "turn_on", {"entity_id": CLIMATE}, blocking=True, context=context
    )
    assert hass.states.get(EMITTER_ENTITY_ID).context.id == context.id
