"""Tests for following the handset through an infrared receiver."""

from collections.abc import Callable
from datetime import timedelta

import pytest
from homeassistant.components.infrared import InfraredReceivedSignal
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from infrared_protocols.commands.mitsubishi import (
    MitsubishiCommand,
    MitsubishiFanSpeed,
    MitsubishiMode,
    MitsubishiPreset,
)
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.infrared.common import (
    MockInfraredEmitterEntity,
    MockInfraredReceiverEntity,
)

from .conftest import CLIMATE, HANDSET_SENSOR, call_climate, sent

type Press = Callable[[list[int]], None]


@pytest.fixture
def press(
    setup_with_receiver: MockInfraredEmitterEntity,
    mock_infrared_receiver_entity: MockInfraredReceiverEntity,
) -> Press:
    """Return a function that makes the receiver hear timings."""

    def _press(timings: list[int]) -> None:
        mock_infrared_receiver_entity._handle_received_signal(
            InfraredReceivedSignal(timings=timings)
        )

    return _press


async def test_should_follow_captured_handset(
    hass: HomeAssistant,
    setup_with_receiver: MockInfraredEmitterEntity,
    press: Press,
    handset_timings: list[int],
) -> None:
    """The owner's real handset code turns the assumed state to cool at 22."""
    before = dt_util.utcnow()
    press(handset_timings)
    await hass.async_block_till_done()
    state = hass.states.get(CLIMATE)
    assert (state.state, state.attributes["temperature"]) == ("cool", 22)
    assert sent(setup_with_receiver) == []
    heard = dt_util.parse_datetime(hass.states.get(HANDSET_SENSOR).state)
    assert heard is not None
    assert heard >= before.replace(microsecond=0)


@pytest.mark.parametrize("copy", [slice(0, 291), slice(292, 583)])
async def test_should_accept_one_copy_when_receiver_splits_them(
    hass: HomeAssistant, press: Press, handset_timings: list[int], copy: slice
) -> None:
    """Receivers may report the two copies of a frame separately."""
    press(handset_timings[copy])
    assert hass.states.get(CLIMATE).state == "cool"


async def test_should_use_second_copy_when_first_is_damaged(
    hass: HomeAssistant, press: Press, handset_timings: list[int]
) -> None:
    """One intact copy is enough."""
    press([*handset_timings[:100], *handset_timings[102:]])
    assert hass.states.get(CLIMATE).state == "cool"


@pytest.mark.parametrize("timings", [[], [9000, -4500, 560], [100] * 291])
async def test_should_ignore_other_remotes(
    hass: HomeAssistant, press: Press, timings: list[int]
) -> None:
    """The TV remote must not change the AC."""
    press(timings)
    assert hass.states.get(CLIMATE).state == "off"
    assert hass.states.get(HANDSET_SENSOR).state == "unknown"


async def test_should_take_every_setting_from_handset(
    hass: HomeAssistant, press: Press
) -> None:
    """Half degrees, fan and both vanes are read back."""
    command = MitsubishiCommand(
        mode=MitsubishiMode.HEAT,
        temperature=20.5,
        fan=MitsubishiFanSpeed.LEVEL_2,
        swing_v=True,
        horizontal_position=8,
    )
    press(command.get_raw_timings())
    state = hass.states.get(CLIMATE)
    assert state.state == "heat"
    assert state.attributes["temperature"] == 20.5
    assert state.attributes["fan_mode"] == "2"
    assert state.attributes["swing_mode"] == "swing"
    assert hass.states.get("select.mitsubishi_ac_horizontal_vane").state == "split"


async def test_should_keep_half_degree_when_another_setting_changes(
    hass: HomeAssistant, setup_with_receiver: MockInfraredEmitterEntity, press: Press
) -> None:
    """Changing the fan must not undo the temperature the handset chose."""
    press(
        MitsubishiCommand(mode=MitsubishiMode.COOL, temperature=23.5).get_raw_timings()
    )
    await call_climate(hass, "set_fan_mode", fan_mode="1")
    assert sent(setup_with_receiver)[-1].state.temperature == 23.5


@pytest.mark.parametrize("mode", [MitsubishiMode.DRY, MitsubishiMode.FAN_ONLY])
async def test_should_keep_temperature_when_mode_has_none(
    hass: HomeAssistant, press: Press, mode: MitsubishiMode
) -> None:
    """Handsets fill in 24 degrees in these modes, which is not a setting."""
    press(MitsubishiCommand(mode=MitsubishiMode.HEAT, temperature=19).get_raw_timings())
    press(MitsubishiCommand(mode=mode, temperature=24).get_raw_timings())
    state = hass.states.get(CLIMATE)
    assert state.state == mode.name.lower()
    assert state.attributes["temperature"] == 19


@pytest.mark.parametrize(
    ("frame", "econo", "night"),
    [
        ("23cb260100201808364000000000000000cb", "off", "off"),
        ("23cb260100201808364000000000200000eb", "on", "off"),
        ("23cb260100201808360000000000600000eb", "on", "on"),
    ],
)
async def test_should_show_programs_from_handset(
    hass: HomeAssistant, press: Press, frame: str, econo: str, night: str
) -> None:
    """Both programs can run at once."""
    command = MitsubishiCommand(mode=MitsubishiMode.COOL, temperature=24)
    command.data = bytes.fromhex(frame)
    press(command.get_raw_timings())
    assert hass.states.get(CLIMATE).state == "cool"
    assert hass.states.get("switch.mitsubishi_ac_econo_cool").state == econo
    assert hass.states.get("switch.mitsubishi_ac_night_mode").state == night


async def test_should_not_store_powerful_from_handset(
    hass: HomeAssistant, setup_with_receiver: MockInfraredEmitterEntity, press: Press
) -> None:
    """Powerful ends by itself, so later frames must not repeat it."""
    press(
        MitsubishiCommand(
            mode=MitsubishiMode.COOL, temperature=24, preset=MitsubishiPreset.POWERFUL
        ).get_raw_timings()
    )
    assert hass.states.get(CLIMATE).state == "cool"
    await call_climate(hass, "set_fan_mode", fan_mode="1")
    assert sent(setup_with_receiver)[-1].preset is MitsubishiPreset.NONE


async def test_should_turn_off_with_handset(hass: HomeAssistant, press: Press) -> None:
    """Off keeps the mode to come back to."""
    press(
        MitsubishiCommand(
            mode=MitsubishiMode.HEAT, temperature=21, power=False
        ).get_raw_timings()
    )
    assert hass.states.get(CLIMATE).state == "off"
    await call_climate(hass, "turn_on")
    assert hass.states.get(CLIMATE).state == "heat"


async def test_should_ignore_echo_of_own_commands(
    hass: HomeAssistant, setup_with_receiver: MockInfraredEmitterEntity, press: Press
) -> None:
    """The receiver also hears the emitter. A late echo must not undo a change."""
    await call_climate(hass, "set_temperature", temperature=20, hvac_mode="cool")
    await call_climate(hass, "set_temperature", temperature=21)
    first, _ = sent(setup_with_receiver)
    press(first.get_raw_timings())
    assert hass.states.get(CLIMATE).attributes["temperature"] == 21
    assert hass.states.get(HANDSET_SENSOR).state == "unknown"


async def test_should_hear_same_frame_again_after_echo_window(
    hass: HomeAssistant,
    setup_with_receiver: MockInfraredEmitterEntity,
    press: Press,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The handset can later send exactly what Home Assistant sent."""
    await call_climate(hass, "set_temperature", temperature=20, hvac_mode="cool")
    await call_climate(hass, "set_temperature", temperature=21)
    first, _ = sent(setup_with_receiver)
    later = hass.loop.time() + timedelta(minutes=1).total_seconds()
    monkeypatch.setattr(hass.loop, "time", lambda: later)
    press(first.get_raw_timings())
    assert hass.states.get(CLIMATE).attributes["temperature"] == 20


async def test_should_stay_controllable_when_receiver_goes_offline(
    hass: HomeAssistant,
    setup_with_receiver: MockInfraredEmitterEntity,
    mock_infrared_receiver_entity: MockInfraredReceiverEntity,
    press: Press,
    handset_timings: list[int],
) -> None:
    """Losing the receiver only pauses handset sync, and it resumes later."""
    mock_infrared_receiver_entity._attr_available = False
    mock_infrared_receiver_entity.async_write_ha_state()
    await hass.async_block_till_done()
    press(handset_timings)
    assert hass.states.get(CLIMATE).state == "off"
    await call_climate(hass, "set_hvac_mode", hvac_mode="heat")
    assert hass.states.get(CLIMATE).state == "heat"
    mock_infrared_receiver_entity._attr_available = True
    mock_infrared_receiver_entity.async_write_ha_state()
    await hass.async_block_till_done()
    press(handset_timings)
    assert hass.states.get(CLIMATE).state == "cool"


async def test_should_stop_listening_when_unloaded(
    hass: HomeAssistant,
    press: Press,
    entry: MockConfigEntry,
    handset_timings: list[int],
) -> None:
    """An unloaded entry no longer follows the handset."""
    ac = entry.runtime_data
    assert await hass.config_entries.async_unload(entry.entry_id)
    press(handset_timings)
    assert ac.state.power is False
    assert ac.last_handset_signal is None


async def test_should_stay_in_range_when_handset_sends_more(
    hass: HomeAssistant, press: Press
) -> None:
    """A frame can carry 31.5, which the thermostat cannot show."""
    highest = MitsubishiCommand(mode=MitsubishiMode.HEAT, temperature=31)
    body = bytes([*highest.data[:7], highest.data[7] | 0x10, *highest.data[8:-1]])
    highest.data = bytes([*body, highest.checksum(body)])
    assert highest.state.temperature == 31.5
    press(highest.get_raw_timings())
    assert hass.states.get(CLIMATE).attributes["temperature"] == 31


async def test_should_keep_vane_when_handset_position_is_unknown(
    hass: HomeAssistant, press: Press, entry: MockConfigEntry
) -> None:
    """Position 6 has no name, so the last known one stays."""
    command = MitsubishiCommand(
        mode=MitsubishiMode.COOL, temperature=24, vertical_position=2
    )
    press(command.get_raw_timings())
    body = bytes(
        [*command.data[:9], command.data[9] & 0xC7 | 6 << 3, *command.data[10:-1]]
    )
    command.data = bytes([*body, command.checksum(body)])
    press(command.get_raw_timings())
    assert hass.states.get(CLIMATE).attributes["swing_mode"] == "2"
    assert entry.runtime_data.last_frame_heard == command.data
