"""Tests for the climate entity."""

from typing import Any

import pytest
from broadlink_async.remote import pulses_to_data
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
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

from .conftest import unpack

ENTITY = "climate.mitsubishi_ac"
FLAG_BYTE, CHECKSUM_BYTE = 9, 17
BEEP_FLAGS = 0x40 | 0x80
COPY = 291  # Pulses and spaces in one of the two copies of a frame.


async def call(hass: HomeAssistant, action: str, **data: Any) -> None:
    """Call a climate action on the AC."""
    await hass.services.async_call(
        "climate", action, {"entity_id": ENTITY, **data}, blocking=True
    )


def sent(emitter: MockInfraredEmitterEntity) -> list[MitsubishiCommand]:
    """Return the frames sent so far."""
    return list(emitter.send_command_calls)


async def test_should_start_off_with_handset_settings(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """A new AC is assumed off and nothing is sent."""
    state = hass.states.get(ENTITY)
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
    await call(hass, "set_hvac_mode", hvac_mode="cool")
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
    await call(hass, "set_temperature", temperature=23, hvac_mode="heat")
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
        ("fan_only", MitsubishiMode.FAN_ONLY, 25),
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
    await call(hass, "set_temperature", temperature=25, hvac_mode=mode)
    state = sent(setup)[-1].state
    assert (state.power, state.mode, state.temperature) == (True, lib_mode, temperature)
    assert hass.states.get(ENTITY).state == mode
    assert hass.states.get(ENTITY).attributes["temperature"] == 25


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
    await call(hass, "set_hvac_mode", hvac_mode="heat")
    await call(hass, "set_fan_mode", fan_mode=fan)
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
    await call(hass, "set_hvac_mode", hvac_mode="cool")
    await call(hass, "set_swing_mode", swing_mode=swing)
    assert sent(setup)[-1].vertical_position == position


async def test_should_wait_when_changed_while_off(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """Changes made while off are only sent with the next power-on."""
    await call(hass, "set_temperature", temperature=27)
    await call(hass, "set_fan_mode", fan_mode="2")
    await call(hass, "set_swing_mode", swing_mode="1")
    assert sent(setup) == []
    await call(hass, "turn_on")
    assert len(sent(setup)) == 1
    command = sent(setup)[0]
    assert command.state.temperature == 27
    assert command.state.fan is MitsubishiFanSpeed.LEVEL_2
    assert command.vertical_position == 1


async def test_should_resume_last_mode_when_turned_on_again(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """Off keeps the mode in the frame and on goes back to it."""
    await call(hass, "set_hvac_mode", hvac_mode="heat")
    await call(hass, "turn_off")
    assert sent(setup)[-1].state.power is False
    assert sent(setup)[-1].state.mode is MitsubishiMode.HEAT
    assert hass.states.get(ENTITY).state == "off"
    await call(hass, "turn_on")
    assert hass.states.get(ENTITY).state == "heat"


@pytest.mark.parametrize("temperature", [15, 32])
async def test_should_reject_temperature_when_out_of_range(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, temperature: int
) -> None:
    """Nothing is sent for temperatures the handset cannot set."""
    with pytest.raises(ServiceValidationError):
        await call(hass, "set_temperature", temperature=temperature, hvac_mode="cool")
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
        await call(hass, "set_temperature", temperature=30, hvac_mode="cool")
    state = hass.states.get(ENTITY)
    assert (state.state, state.attributes["temperature"]) == ("off", 22)


async def test_should_follow_emitter_availability(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """The AC cannot be controlled while the RM4 mini is offline."""
    hass.states.async_set(EMITTER_ENTITY_ID, "unavailable")
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).state == "unavailable"


SAVED = {"power": True, "mode": "heat", "temperature": 19, "fan": "3", "vane": "swing"}


@pytest.mark.parametrize(
    ("extra", "state", "temperature", "fan", "swing", "resumes"),
    [
        (SAVED, "heat", 19, "3", "swing", "heat"),
        (SAVED | {"power": False, "mode": "dry"}, "off", 19, "3", "swing", "dry"),
        (SAVED | {"mode": "nonsense"}, "off", 22, "auto", "auto", "cool"),
        (SAVED | {"temperature": 99}, "off", 22, "auto", "auto", "cool"),
        (SAVED | {"fan": "9"}, "off", 22, "auto", "auto", "cool"),
        ({}, "off", 22, "auto", "auto", "cool"),
    ],
)
async def test_should_restore_after_restart(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    mock_infrared_emitter_entity: MockInfraredEmitterEntity,
    extra: dict[str, Any],
    state: str,
    temperature: int,
    fan: str,
    swing: str,
    resumes: str,
) -> None:
    """Valid saved settings survive a restart, damaged ones become defaults."""
    mock_restore_cache_with_extra_data(hass, [(State(ENTITY, state), extra)])
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert sent(mock_infrared_emitter_entity) == []
    restored = hass.states.get(ENTITY)
    assert restored.state == state
    assert restored.attributes["temperature"] == temperature
    assert restored.attributes["fan_mode"] == fan
    assert restored.attributes["swing_mode"] == swing
    await call(hass, "turn_on")
    assert hass.states.get(ENTITY).state == resumes


async def test_should_save_settings_for_restart(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, hass_storage: dict[str, Any]
) -> None:
    """What is saved is what restoring reads."""
    await call(hass, "set_temperature", temperature=19, hvac_mode="heat")
    await call(hass, "set_fan_mode", fan_mode="3")
    await call(hass, "set_swing_mode", swing_mode="swing")
    await async_mock_restore_state_shutdown_restart(hass)
    saved = hass_storage[STORAGE_KEY]["data"]
    assert [s["extra_data"] for s in saved if s["state"]["entity_id"] == ENTITY] == [
        SAVED
    ]


async def test_should_send_off_when_already_assumed_off(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """The handset may have turned the AC on without Home Assistant knowing."""
    await call(hass, "turn_off")
    assert [c.state.power for c in sent(setup)] == [False]


async def test_should_unload(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, entry: MockConfigEntry
) -> None:
    """The integration can be removed cleanly."""
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert hass.states.get(ENTITY).state == "unavailable"
