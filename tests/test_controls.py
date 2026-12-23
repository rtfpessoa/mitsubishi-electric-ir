"""Tests for the switches, select, button and sensors."""

from datetime import UTC, datetime

import pytest
from homeassistant.components.sensor import SensorExtraStoredData
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from infrared_protocols.commands.mitsubishi import (
    MitsubishiFanSpeed,
    MitsubishiMode,
    MitsubishiPreset,
)
from pytest_homeassistant.common import (
    MockConfigEntry,
    mock_restore_cache_with_extra_data,
)
from pytest_homeassistant.components.infrared.common import MockInfraredEmitterEntity

from custom_components.mitsubishi_electric_ir.const import CONF_EMITTER

from .conftest import CLIMATE, COMMAND_SENSOR, HANDSET_SENSOR, call_climate, sent

ECONO = "switch.mitsubishi_ac_econo_cool"
NIGHT = "switch.mitsubishi_ac_night_mode"
VANE = "select.mitsubishi_ac_horizontal_vane"
POWERFUL = "button.mitsubishi_ac_powerful"

# Byte 14 of a frame has one bit per program.
ECONO_BIT = 0x20
NIGHT_BIT = 0x40


async def switch(hass: HomeAssistant, entity_id: str, *, on: bool) -> None:
    """Turn a switch on or off."""
    action = "turn_on" if on else "turn_off"
    await hass.services.async_call(
        "switch", action, {"entity_id": entity_id}, blocking=True
    )


async def choose_vane(hass: HomeAssistant, option: str) -> None:
    """Move the horizontal vane."""
    await hass.services.async_call(
        "select", "select_option", {"entity_id": VANE, "option": option}, blocking=True
    )


async def press_powerful(hass: HomeAssistant) -> None:
    """Press the Powerful button."""
    await hass.services.async_call(
        "button", "press", {"entity_id": POWERFUL}, blocking=True
    )


async def test_should_disable_model_dependent_controls(
    hass: HomeAssistant, setup_defaults: MockInfraredEmitterEntity
) -> None:
    """Not every unit has these, so the owner opts in."""
    registry = er.async_get(hass)
    for entity_id in (ECONO, NIGHT, VANE, POWERFUL):
        found = registry.async_get(entity_id)
        assert found is not None
        assert found.disabled_by is er.RegistryEntryDisabler.INTEGRATION


async def test_should_switch_econo_cool(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """Econo cool runs in cool mode and ends with it."""
    await call_climate(hass, "set_hvac_mode", hvac_mode="heat")
    await switch(hass, ECONO, on=True)
    command = sent(setup)[-1]
    assert command.data[14] == ECONO_BIT
    assert command.state.mode is MitsubishiMode.COOL
    assert hass.states.get(CLIMATE).state == "cool"
    assert hass.states.get(ECONO).state == "on"
    await call_climate(hass, "set_hvac_mode", hvac_mode="cool")
    assert hass.states.get(ECONO).state == "on"
    await call_climate(hass, "set_hvac_mode", hvac_mode="dry")
    assert sent(setup)[-1].data[14] == 0
    assert hass.states.get(ECONO).state == "off"


async def test_should_match_captured_handset_programs(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """The owner's handset sent these frames, and the unit followed both."""
    await call_climate(hass, "set_temperature", temperature=24, hvac_mode="cool")
    await switch(hass, ECONO, on=True)
    assert sent(setup)[-1].data.hex() == "23cb260100201808364000000000200000eb"
    await switch(hass, NIGHT, on=True)
    assert sent(setup)[-1].data.hex() == "23cb260100201808360000000000600000eb"


async def test_should_run_both_programs_together(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """Each switch changes its own program only."""
    await call_climate(hass, "set_hvac_mode", hvac_mode="cool")
    await switch(hass, ECONO, on=True)
    await switch(hass, NIGHT, on=True)
    assert (hass.states.get(ECONO).state, hass.states.get(NIGHT).state) == ("on", "on")
    await switch(hass, ECONO, on=False)
    assert sent(setup)[-1].data[14] == NIGHT_BIT
    assert (hass.states.get(ECONO).state, hass.states.get(NIGHT).state) == ("off", "on")
    await switch(hass, NIGHT, on=False)
    assert sent(setup)[-1].data[14] == 0
    assert hass.states.get(NIGHT).state == "off"


async def test_should_end_econo_cool_when_vane_moves(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """Econo cool moves the vane itself, so choosing a position ends it."""
    await call_climate(hass, "set_hvac_mode", hvac_mode="cool")
    await switch(hass, ECONO, on=True)
    await call_climate(hass, "set_fan_mode", fan_mode="3")
    assert hass.states.get(ECONO).state == "on"
    await call_climate(hass, "set_swing_mode", swing_mode="2")
    assert hass.states.get(ECONO).state == "off"
    assert sent(setup)[-1].data[14] == 0


async def test_should_keep_fan_and_vane_in_night_mode(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """Night mode silences the beep and leaves the airflow alone."""
    await call_climate(hass, "set_hvac_mode", hvac_mode="heat")
    await switch(hass, NIGHT, on=True)
    await call_climate(hass, "set_fan_mode", fan_mode="3")
    await call_climate(hass, "set_swing_mode", swing_mode="2")
    command = sent(setup)[-1]
    assert command.data[14] == NIGHT_BIT
    assert command.data[9] & 0xC0 == 0
    assert command.state.fan is MitsubishiFanSpeed.LEVEL_3
    assert command.vertical_position == 2
    assert command.checksum(command.data[:-1]) == command.data[-1]
    assert hass.states.get(NIGHT).state == "on"


@pytest.mark.parametrize(
    ("option", "position"),
    [
        ("left", 1),
        ("center_left", 2),
        ("center", 3),
        ("center_right", 4),
        ("right", 5),
        ("split", 8),
        ("swing", 12),
    ],
)
async def test_should_move_horizontal_vane(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, option: str, position: int
) -> None:
    """Each position reaches the frame."""
    assert hass.states.get(VANE).state == "center"
    await call_climate(hass, "set_hvac_mode", hvac_mode="cool")
    await choose_vane(hass, option)
    assert sent(setup)[-1].horizontal_position == position
    assert hass.states.get(VANE).state == option


async def test_should_send_powerful_once(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """Powerful keeps the settings, ends Econo cool and is not repeated."""
    await call_climate(hass, "set_temperature", temperature=20, hvac_mode="cool")
    await switch(hass, ECONO, on=True)
    await press_powerful(hass)
    command = sent(setup)[-1]
    assert command.preset is MitsubishiPreset.POWERFUL
    assert (command.state.mode, command.state.temperature) == (MitsubishiMode.COOL, 20)
    assert hass.states.get(ECONO).state == "off"
    await call_climate(hass, "set_fan_mode", fan_mode="1")
    assert sent(setup)[-1].preset is MitsubishiPreset.NONE


async def test_should_refuse_powerful_when_off(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """There is nothing to boost while the AC is off."""
    with pytest.raises(ServiceValidationError) as error:
        await press_powerful(hass)
    assert error.value.translation_key == "powerful_needs_power"
    assert sent(setup) == []


async def test_should_match_real_handsets_in_fan_only_mode(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """Captured handsets clear the low half of byte 8 here, the library does not."""
    await call_climate(hass, "set_hvac_mode", hvac_mode="fan_only")
    command = sent(setup)[-1]
    assert command.data[8] == 0x30
    assert command.checksum(command.data[:-1]) == command.data[-1]


async def test_should_record_last_command(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    entry: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only commands that were really sent count."""
    assert hass.states.get(COMMAND_SENSOR).state == "unknown"
    await call_climate(hass, "set_temperature", temperature=25)
    assert hass.states.get(COMMAND_SENSOR).state == "unknown"
    await call_climate(hass, "turn_on")
    recorded = hass.states.get(COMMAND_SENSOR).state
    assert datetime.fromisoformat(recorded).tzinfo is not None

    async def fail(command: object) -> None:
        raise HomeAssistantError("offline")

    before = entry.runtime_data.last_command, entry.runtime_data.last_frame_sent
    monkeypatch.setattr(setup, "async_send_command", fail)
    with pytest.raises(HomeAssistantError, match="offline"):
        await call_climate(hass, "turn_off")
    after = entry.runtime_data.last_command, entry.runtime_data.last_frame_sent
    assert after == before
    assert hass.states.get(COMMAND_SENSOR).state == recorded


async def test_should_restore_last_command_after_restart(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    mock_infrared_emitter_entity: MockInfraredEmitterEntity,
) -> None:
    """The time survives a restart."""
    when = datetime(2026, 12, 22, 18, 0, tzinfo=UTC)
    extra = SensorExtraStoredData(when, None).as_dict()
    mock_restore_cache_with_extra_data(hass, [(State(COMMAND_SENSOR, "x"), extra)])
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(COMMAND_SENSOR).state == when.isoformat()


async def test_should_hide_handset_sensor_without_receiver(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """Without a receiver the handset is never heard."""
    assert hass.states.get(HANDSET_SENSOR) is None


async def test_should_send_off_when_program_is_assumed_off(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """The handset may have started the program unnoticed."""
    await call_climate(hass, "set_hvac_mode", hvac_mode="cool")
    await switch(hass, ECONO, on=False)
    assert len(sent(setup)) == 2
    assert sent(setup)[-1].data[14] == 0


async def test_should_remove_handset_sensor_when_receiver_is_cleared(
    hass: HomeAssistant,
    setup_with_receiver: MockInfraredEmitterEntity,
    entry: MockConfigEntry,
) -> None:
    """A sensor that can never update again must not stay behind."""
    registry = er.async_get(hass)
    assert registry.async_get(HANDSET_SENSOR) is not None
    hass.config_entries.async_update_entry(
        entry, data={CONF_EMITTER: entry.data[CONF_EMITTER]}
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get(HANDSET_SENSOR) is None
    assert registry.async_get(COMMAND_SENSOR) is not None
