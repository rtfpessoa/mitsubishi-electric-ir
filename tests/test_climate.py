"""Tests for the climate entity."""

from typing import Any

import pytest
from broadlink_async.remote import pulses_to_data
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.restore_state import STORAGE_KEY
from infrared_protocols.commands.mitsubishi import (
    MitsubishiCommand,
    MitsubishiFanSpeed,
    MitsubishiMode,
)
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_mock_restore_state_shutdown_restart,
    mock_restore_cache_with_extra_data,
)
from pytest_homeassistant.components.infrared import EMITTER_ENTITY_ID
from pytest_homeassistant.components.infrared.common import MockInfraredEmitterEntity

from custom_components.mitsubishi_electric_ir.const import (
    CONF_FAN_SPEEDS,
    CONF_HUMIDITY_SENSOR,
    CONF_TEMPERATURE_SENSOR,
)

from .conftest import CLIMATE, call_climate, sent, set_up, unpack

FLAG_BYTE, CHECKSUM_BYTE = 9, 17
BEEP_FLAGS = 0x40 | 0x80
COPY = 291  # Pulses and spaces in one of the two copies of a frame.


async def test_should_start_off_with_handset_settings(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """A new AC is assumed off and nothing is sent."""
    state = hass.states.get(CLIMATE)
    assert state.state == "off"
    assert state.attributes["temperature"] == 22
    assert (state.attributes["min_temp"], state.attributes["max_temp"]) == (16, 31)
    assert state.attributes["fan_mode"] == "auto"
    assert state.attributes["swing_mode"] == "auto"
    assert state.attributes["assumed_state"] is True
    assert sent(setup) == []


async def test_should_match_handset_when_same_settings(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, handset_timings: list[int]
) -> None:
    """Our frame equals the real handset's, apart from its beep flag."""
    await call_climate(hass, "set_hvac_mode", hvac_mode="cool")
    ours = sent(setup)[0]
    first, second = (
        MitsubishiCommand.from_raw_timings(handset_timings[start : start + COPY])
        for start in (0, COPY + 1)
    )
    assert first is not None
    assert second is not None
    assert ours.state == first.state == second.state
    pairs = zip(ours.data, first.data, strict=True)
    different = [i for i, (mine, theirs) in enumerate(pairs) if mine != theirs]
    assert different == [FLAG_BYTE, CHECKSUM_BYTE]
    assert ours.data[FLAG_BYTE] ^ first.data[FLAG_BYTE] == BEEP_FLAGS
    assert ours.get_raw_timings()[COPY] == pytest.approx(handset_timings[COPY], abs=50)


async def test_should_survive_broadlink_packing(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """The packet that Broadlink transmits still holds both intact copies."""
    await call_climate(hass, "set_temperature", temperature=23, hvac_mode="heat")
    command = sent(setup)[0]
    packet = pulses_to_data([abs(t) for t in command.get_raw_timings()])
    timings = unpack(packet)
    for start in (0, COPY + 1):
        copy = MitsubishiCommand.from_raw_timings(timings[start : start + COPY])
        assert copy is not None
        assert copy.data == command.data


@pytest.mark.parametrize(
    ("mode", "lib_mode", "temperature"),
    [
        ("cool", MitsubishiMode.COOL, 25),
        ("heat", MitsubishiMode.HEAT, 25),
        ("heat_cool", MitsubishiMode.AUTO, 25),
        ("fan_only", MitsubishiMode.FAN_ONLY, 24),
        ("dry", MitsubishiMode.DRY, None),
    ],
)
async def test_should_send_mode(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    mode: str,
    lib_mode: MitsubishiMode,
    temperature: int | None,
) -> None:
    """Each mode reaches the frame together with the temperature."""
    await call_climate(hass, "set_temperature", temperature=25, hvac_mode=mode)
    state = sent(setup)[-1].state
    assert (state.power, state.mode, state.temperature) == (True, lib_mode, temperature)
    assert hass.states.get(CLIMATE).state == mode
    assert hass.states.get(CLIMATE).attributes["temperature"] == 25


@pytest.mark.parametrize(
    ("fan", "speed"),
    [
        ("auto", MitsubishiFanSpeed.AUTO),
        ("quiet", MitsubishiFanSpeed.QUIET),
        ("1", MitsubishiFanSpeed.LEVEL_1),
        ("2", MitsubishiFanSpeed.LEVEL_2),
        ("3", MitsubishiFanSpeed.LEVEL_3),
        ("4", MitsubishiFanSpeed.LEVEL_4),
    ],
)
async def test_should_send_fan_speed(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    fan: str,
    speed: MitsubishiFanSpeed,
) -> None:
    """Fan speeds keep the running mode."""
    await call_climate(hass, "set_hvac_mode", hvac_mode="heat")
    await call_climate(hass, "set_fan_mode", fan_mode=fan)
    state = sent(setup)[-1].state
    assert (state.fan, state.mode, state.power) == (speed, MitsubishiMode.HEAT, True)


@pytest.mark.parametrize(
    ("swing", "position"),
    [("auto", 0), ("1", 1), ("3", 3), ("5", 5), ("swing", 7)],
)
async def test_should_send_vane(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, swing: str, position: int
) -> None:
    """Vane positions reach the frame."""
    await call_climate(hass, "set_hvac_mode", hvac_mode="cool")
    await call_climate(hass, "set_swing_mode", swing_mode=swing)
    assert sent(setup)[-1].vertical_position == position


async def test_should_wait_when_changed_while_off(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """Changes made while off are only sent with the next power-on."""
    await call_climate(hass, "set_temperature", temperature=27)
    await call_climate(hass, "set_fan_mode", fan_mode="2")
    await call_climate(hass, "set_swing_mode", swing_mode="1")
    assert sent(setup) == []
    await call_climate(hass, "turn_on")
    assert len(sent(setup)) == 1
    command = sent(setup)[0]
    assert command.state.temperature == 27
    assert command.state.fan is MitsubishiFanSpeed.LEVEL_2
    assert command.vertical_position == 1


async def test_should_resume_last_mode_when_turned_on_again(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """Off keeps the mode in the frame and on goes back to it."""
    await call_climate(hass, "set_hvac_mode", hvac_mode="heat")
    await call_climate(hass, "turn_off")
    assert sent(setup)[-1].state.power is False
    assert sent(setup)[-1].state.mode is MitsubishiMode.HEAT
    assert hass.states.get(CLIMATE).state == "off"
    await call_climate(hass, "turn_on")
    assert hass.states.get(CLIMATE).state == "heat"


@pytest.mark.parametrize("temperature", [15, 32])
async def test_should_reject_temperature_when_out_of_range(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, temperature: int
) -> None:
    """Nothing is sent for temperatures the handset cannot set."""
    with pytest.raises(ServiceValidationError):
        await call_climate(
            hass, "set_temperature", temperature=temperature, hvac_mode="cool"
        )
    assert sent(setup) == []


async def test_should_keep_state_when_sending_fails(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed send must not make Home Assistant think the AC changed."""

    async def fail(command: object) -> None:
        raise HomeAssistantError("RM4 mini offline")

    monkeypatch.setattr(setup, "async_send_command", fail)
    with pytest.raises(HomeAssistantError, match="offline"):
        await call_climate(hass, "set_temperature", temperature=30, hvac_mode="cool")
    state = hass.states.get(CLIMATE)
    assert (state.state, state.attributes["temperature"]) == ("off", 22)


async def test_should_follow_emitter_availability(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """The AC cannot be controlled while the RM4 mini is offline."""
    hass.states.async_set(EMITTER_ENTITY_ID, "unavailable")
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).state == "unavailable"


# What version 0.1.0 saved.
SAVED = {"power": True, "mode": "heat", "temperature": 19, "fan": "3", "vane": "swing"}
SAVED_NOW = SAVED | {"wide_vane": "center", "econo_cool": False, "night_mode": False}


@pytest.mark.parametrize(
    ("extra", "state", "temperature", "fan", "swing", "resumes"),
    [
        (SAVED, "heat", 19, "3", "swing", "heat"),
        (SAVED | {"power": False, "mode": "dry"}, "off", 19, "3", "swing", "dry"),
        (SAVED | {"mode": "nonsense"}, "off", 22, "auto", "auto", "cool"),
        (SAVED | {"temperature": 99}, "off", 22, "auto", "auto", "cool"),
        (SAVED | {"fan": "9"}, "off", 22, "auto", "auto", "cool"),
        (SAVED | {"vane": "9"}, "off", 22, "auto", "auto", "cool"),
        (SAVED | {"wide_vane": "up"}, "off", 22, "auto", "auto", "cool"),
        (SAVED | {"econo_cool": "on"}, "off", 22, "auto", "auto", "cool"),
        (SAVED | {"night_mode": None}, "off", 22, "auto", "auto", "cool"),
        # Version 0.3.0 saved one program by name.
        (SAVED | {"program": "night"}, "heat", 19, "3", "swing", "heat"),
        (SAVED_NOW | {"temperature": 19.5}, "heat", 19.5, "3", "swing", "heat"),
        ({}, "off", 22, "auto", "auto", "cool"),
    ],
)
async def test_should_restore_after_restart(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    mock_infrared_emitter_entity: MockInfraredEmitterEntity,
    extra: dict[str, Any],
    state: str,
    temperature: float,
    fan: str,
    swing: str,
    resumes: str,
) -> None:
    """Valid saved settings survive a restart, damaged ones become defaults."""
    mock_restore_cache_with_extra_data(hass, [(State(CLIMATE, state), extra)])
    await set_up(hass, entry)
    assert sent(mock_infrared_emitter_entity) == []
    restored = hass.states.get(CLIMATE)
    assert restored.state == state
    assert restored.attributes["temperature"] == temperature
    assert restored.attributes["fan_mode"] == fan
    assert restored.attributes["swing_mode"] == swing
    await call_climate(hass, "turn_on")
    assert hass.states.get(CLIMATE).state == resumes


async def test_should_save_settings_for_restart(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, hass_storage: dict[str, Any]
) -> None:
    """What is saved is what restoring reads."""
    await call_climate(hass, "set_temperature", temperature=19, hvac_mode="heat")
    await call_climate(hass, "set_fan_mode", fan_mode="3")
    await call_climate(hass, "set_swing_mode", swing_mode="swing")
    await async_mock_restore_state_shutdown_restart(hass)
    saved = hass_storage[STORAGE_KEY]["data"]
    assert [s["extra_data"] for s in saved if s["state"]["entity_id"] == CLIMATE] == [
        SAVED_NOW
    ]


async def test_should_send_off_when_already_assumed_off(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """The handset may have turned the AC on without Home Assistant knowing."""
    await call_climate(hass, "turn_off")
    assert [c.state.power for c in sent(setup)] == [False]


async def test_should_unload(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, entry: MockConfigEntry
) -> None:
    """The integration can be removed cleanly."""
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert hass.states.get(CLIMATE).state == "unavailable"


@pytest.mark.parametrize(
    ("value", "unit", "shown"),
    [
        ("21.5", "°C", 21.5),
        ("68", "°F", 20.0),
        ("unavailable", "°C", None),
        ("unknown", "°C", None),
        ("nan", "°C", None),
    ],
)
async def test_should_show_room_from_linked_sensors(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    mock_infrared_emitter_entity: MockInfraredEmitterEntity,
    value: str,
    unit: str,
    shown: float | None,
) -> None:
    """The AC cannot report the room, so other sensors do."""
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry,
        options={
            CONF_TEMPERATURE_SENSOR: "sensor.room",
            CONF_HUMIDITY_SENSOR: "sensor.humid",
        },
    )
    hass.states.async_set("sensor.room", value, {"unit_of_measurement": unit})
    hass.states.async_set("sensor.humid", "48.4", {"unit_of_measurement": "%"})
    await set_up(hass, entry)
    attributes = hass.states.get(CLIMATE).attributes
    assert attributes["current_temperature"] == shown
    assert attributes["current_humidity"] == 48.4
    hass.states.async_set("sensor.room", "25", {"unit_of_measurement": "°C"})
    hass.states.async_remove("sensor.humid")
    await hass.async_block_till_done()
    attributes = hass.states.get(CLIMATE).attributes
    assert attributes["current_temperature"] == 25
    assert attributes.get("current_humidity") is None


async def test_should_hide_fourth_speed_when_unit_has_three(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    mock_infrared_emitter_entity: MockInfraredEmitterEntity,
) -> None:
    """A saved speed 4 becomes the fastest one left."""
    saved = SAVED | {"fan": "4"}
    mock_restore_cache_with_extra_data(hass, [(State(CLIMATE, "heat"), saved)])
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, options={CONF_FAN_SPEEDS: "3"})
    await set_up(hass, entry)
    attributes = hass.states.get(CLIMATE).attributes
    assert attributes["fan_modes"] == ["auto", "quiet", "1", "2", "3"]
    assert attributes["fan_mode"] == "3"


async def test_should_keep_settings_when_options_change(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, entry: MockConfigEntry
) -> None:
    """Reloading must not forget what was sent."""
    await call_climate(hass, "set_temperature", temperature=19, hvac_mode="heat")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    state = hass.states.get(CLIMATE)
    assert (state.state, state.attributes["temperature"]) == ("heat", 19)


async def test_should_keep_identity_from_first_version(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, entry: MockConfigEntry
) -> None:
    """Another unique ID would leave owners of 0.1.0 with a dead thermostat."""
    found = er.async_get(hass).async_get(CLIMATE)
    assert found is not None
    assert found.unique_id == entry.entry_id


async def test_should_send_off_with_temperature_when_already_off(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """Asking for off always reaches the unit."""
    await call_climate(hass, "set_temperature", temperature=25, hvac_mode="off")
    assert [c.state.power for c in sent(setup)] == [False]
