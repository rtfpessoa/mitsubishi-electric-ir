"""Tests for the timers that run inside the air conditioner."""

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.climate import HVACMode
from homeassistant.core import Context, HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util.yaml import parse_yaml
from infrared_protocols.commands.mitsubishi import MitsubishiCommand, MitsubishiMode
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache_with_extra_data,
)
from pytest_homeassistant.components.infrared import EMITTER_ENTITY_ID
from pytest_homeassistant.components.infrared.common import (
    MockInfraredEmitterEntity,
    MockInfraredReceiverEntity,
)

from custom_components.mitsubishi_electric_ir.ac_state import AcState
from custom_components.mitsubishi_electric_ir.climate import MitsubishiElectricAc
from custom_components.mitsubishi_electric_ir.const import DOMAIN

from .conftest import (
    CLIMATE,
    SlowEmitter,
    call_climate,
    hear,
    sent,
    set_up,
    until,
)

OFF_AFTER = "number.mitsubishi_ac_turn_off_after"
ON_AFTER = "number.mitsubishi_ac_turn_back_on_after"
OFF_AT = "sensor.mitsubishi_ac_turns_off_at"
ON_AT = "sensor.mitsubishi_ac_turns_back_on_at"
CANCEL = "button.mitsubishi_ac_cancel_timers"
NIGHT_MODE = "switch.mitsubishi_ac_night_mode"
POWERFUL = "button.mitsubishi_ac_powerful"
START = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)

type Frame = tuple[bool, int, int]


@pytest.fixture(autouse=True)
def clock(freezer: FrozenDateTimeFactory) -> FrozenDateTimeFactory:
    """Stop the clock at noon."""
    freezer.move_to(START)
    return freezer


@pytest.fixture
def key(entry: MockConfigEntry) -> str:
    """Return the name of the settings file."""
    return f"{DOMAIN}.{entry.entry_id}"


async def set_minutes(
    hass: HomeAssistant, *, off: float | None = None, on: float | None = None
) -> None:
    """Change the timer settings."""
    for number, minutes in ((OFF_AFTER, off), (ON_AFTER, on)):
        if minutes is not None:
            await hass.services.async_call(
                "number", "set_value", {"entity_id": number, "value": minutes}, True
            )


async def press(hass: HomeAssistant, button: str) -> None:
    """Press a button."""
    await hass.services.async_call("button", "press", {"entity_id": button}, True)


async def wait(hass: HomeAssistant, clock: FrozenDateTimeFactory, minutes: int) -> None:
    """Let time pass."""
    clock.tick(timedelta(minutes=minutes))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


def times(hass: HomeAssistant) -> tuple[float | None, float | None]:
    """Return when it turns off and back on, in minutes after the start."""

    def minutes(sensor: str) -> float | None:
        value = hass.states.get(sensor).state
        if value == "unknown":
            return None
        return (datetime.fromisoformat(value) - START) / timedelta(minutes=1)

    return minutes(OFF_AT), minutes(ON_AT)


def as_frame(command: MitsubishiCommand) -> Frame:
    """Return the power of a frame, and its timers in steps of ten minutes."""
    clock, off_in, on_in, timers = command.data[10:14]
    assert clock == 0
    assert timers == (off_in > 0) * 3 | (on_in > 0) * 5
    return command.state.power, off_in, on_in


def frames(emitter: MockInfraredEmitterEntity) -> list[Frame]:
    """Return the frames sent so far."""
    return [as_frame(command) for command in sent(emitter)]


def fail_to_send(
    monkeypatch: pytest.MonkeyPatch, emitter: MockInfraredEmitterEntity
) -> None:
    """Make every send fail."""

    async def fail(_: MitsubishiCommand) -> None:
        raise HomeAssistantError("RM4 mini offline")

    monkeypatch.setattr(emitter, "async_send_command", fail)


async def start(hass: HomeAssistant) -> None:
    """Turn on for an hour, to come back two hours later."""
    await set_minutes(hass, off=60, on=120)
    await call_climate(hass, "turn_on")
    assert times(hass) == (60, 180)


async def start_and_wait_for_off(
    hass: HomeAssistant, clock: FrozenDateTimeFactory
) -> None:
    """Get to the moment when the unit has just turned itself off."""
    await start(hass)
    await wait(hass, clock, 60)
    assert hass.states.get(CLIMATE).state == "off"
    assert times(hass) == (None, 180)


# What the unit does alone


async def test_should_set_no_timer_by_default(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, clock: FrozenDateTimeFactory
) -> None:
    """Both timers start as never."""
    assert hass.states.get(OFF_AFTER).state == "0"
    assert hass.states.get(ON_AFTER).state == "0"
    await call_climate(hass, "turn_on")
    await wait(hass, clock, 24 * 60)
    assert hass.states.get(CLIMATE).state == "cool"
    assert frames(setup) == [(True, 0, 0)]


async def test_should_follow_the_unit_without_sending(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, clock: FrozenDateTimeFactory
) -> None:
    """One frame carries the whole run. Nothing starts again after it."""
    await start(hass)
    await wait(hass, clock, 59)
    assert hass.states.get(CLIMATE).state == "cool"
    await wait(hass, clock, 1)
    assert hass.states.get(CLIMATE).state == "off"
    assert times(hass) == (None, 180)
    await wait(hass, clock, 119)
    assert hass.states.get(CLIMATE).state == "off"
    await wait(hass, clock, 1)
    assert hass.states.get(CLIMATE).state == "cool"
    assert times(hass) == (None, None)
    await wait(hass, clock, 24 * 60)
    assert hass.states.get(CLIMATE).state == "cool"
    await call_climate(hass, "turn_on")
    assert frames(setup) == [(True, 6, 18), (True, 0, 0)]


async def test_should_stay_off_without_back_on_time(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, clock: FrozenDateTimeFactory
) -> None:
    """The off timer works on its own."""
    await set_minutes(hass, off=30)
    await call_climate(hass, "turn_on")
    await wait(hass, clock, 30)
    assert hass.states.get(CLIMATE).state == "off"
    assert times(hass) == (None, None)
    assert frames(setup) == [(True, 3, 0)]


async def test_should_ignore_back_on_time_without_off_time(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """There is nothing to come back from."""
    await set_minutes(hass, on=30)
    await call_climate(hass, "turn_on")
    await set_minutes(hass, on=60)
    assert times(hass) == (None, None)
    assert frames(setup) == [(True, 0, 0)]


async def test_should_stay_within_a_day(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """The frame holds a time of day, so 24 hours would mean now."""
    await set_minutes(hass, off=720, on=720)
    await call_climate(hass, "turn_on")
    assert frames(setup) == [(True, 72, 143)]
    assert times(hass) == (720, 1430)


async def test_should_round_settings_to_what_the_unit_can_do(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """An action can set any number, and only 0 means never."""
    await set_minutes(hass, off=44, on=1)
    assert hass.states.get(OFF_AFTER).state == "40"
    assert hass.states.get(ON_AFTER).state == "10"


async def test_should_offer_minutes_in_steps_of_the_unit(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """The slider and the limits come from these."""
    for number in (OFF_AFTER, ON_AFTER):
        shown = hass.states.get(number).attributes
        assert [
            shown[key] for key in ("unit_of_measurement", "min", "max", "step")
        ] == [
            "min",
            0,
            720,
            10,
        ]


# Commands while a timer runs


@pytest.mark.parametrize(
    ("domain", "action", "entity", "data"),
    [
        ("climate", "turn_on", CLIMATE, {}),
        ("climate", "set_hvac_mode", CLIMATE, {"hvac_mode": "heat"}),
        ("climate", "set_temperature", CLIMATE, {"temperature": 20}),
        ("climate", "set_fan_mode", CLIMATE, {"fan_mode": "2"}),
        ("climate", "set_swing_mode", CLIMATE, {"swing_mode": "3"}),
        ("switch", "turn_on", NIGHT_MODE, {}),
        ("button", "press", POWERFUL, {}),
    ],
)
async def test_should_send_what_is_left_with_every_command(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    clock: FrozenDateTimeFactory,
    domain: str,
    action: str,
    entity: str,
    data: dict[str, Any],
) -> None:
    """A frame without timers would cancel them."""
    await start(hass)
    await wait(hass, clock, 20)
    await hass.services.async_call(domain, action, {"entity_id": entity, **data}, True)
    assert frames(setup)[1:] == [(True, 4, 16)]
    assert times(hass) == (60, 180)


async def test_should_not_add_up_rounding_errors(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, clock: FrozenDateTimeFactory
) -> None:
    """Every frame rounds the exact times again."""
    await start(hass)
    for off_in, on_in, expected in (
        (6, 18, (64, 184)),
        (5, 17, (58, 178)),
        (5, 17, (62, 182)),
        (4, 16, (56, 176)),
    ):
        await wait(hass, clock, 4)
        await call_climate(hass, "turn_on")
        assert frames(setup)[-1] == (True, off_in, on_in)
        assert times(hass) == expected


async def test_should_not_repeat_a_switch_that_came_early(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, clock: FrozenDateTimeFactory
) -> None:
    """Rounding can make the unit switch before the exact time."""
    await start(hass)
    await wait(hass, clock, 8)
    await call_climate(hass, "turn_on")
    assert times(hass) == (58, 178)
    await wait(hass, clock, 51)
    await call_climate(hass, "set_fan_mode", fan_mode="1")
    assert hass.states.get(CLIMATE).state == "off"
    assert times(hass) == (None, 179)
    await wait(hass, clock, 120)
    assert hass.states.get(CLIMATE).state == "cool"
    await call_climate(hass, "set_fan_mode", fan_mode="2")
    assert frames(setup)[2:] == [(True, 0, 12), (True, 0, 0)]


async def test_should_not_postpone_off_without_end(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, clock: FrozenDateTimeFactory
) -> None:
    """The shortest timer would start again with every command."""
    await start(hass)
    await wait(hass, clock, 58)
    await call_climate(hass, "set_fan_mode", fan_mode="1")
    assert times(hass) == (68, 178)
    await wait(hass, clock, 4)
    await call_climate(hass, "set_fan_mode", fan_mode="2")
    assert frames(setup)[1:] == [(True, 1, 12), (True, 0, 12)]
    assert hass.states.get(CLIMATE).state == "off"
    assert hass.states.get(CLIMATE).attributes["fan_mode"] == "2"
    assert times(hass) == (None, 182)


async def test_should_not_postpone_back_on_without_end(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, clock: FrozenDateTimeFactory
) -> None:
    """The same goes for a unit that waits to come back."""
    await start_and_wait_for_off(hass, clock)
    await wait(hass, clock, 118)
    await call_climate(hass, "set_fan_mode", fan_mode="1")
    assert times(hass) == (None, 188)
    await wait(hass, clock, 4)
    await call_climate(hass, "set_fan_mode", fan_mode="2")
    assert frames(setup)[1:] == [(True, 0, 1), (True, 0, 0)]
    assert hass.states.get(CLIMATE).state == "cool"
    assert times(hass) == (None, None)


@pytest.mark.parametrize(
    ("action", "data", "state"),
    [
        ("set_hvac_mode", {"hvac_mode": "heat"}, 0x08),
        ("set_temperature", {"hvac_mode": "cool", "temperature": 20}, 0x18),
    ],
)
async def test_should_not_postpone_off_with_commands_that_carry_a_mode(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    clock: FrozenDateTimeFactory,
    action: str,
    data: dict[str, Any],
    state: int,
) -> None:
    """Automations often send the mode with every change."""
    await start(hass)
    await wait(hass, clock, 58)
    await call_climate(hass, "set_fan_mode", fan_mode="1")
    await wait(hass, clock, 4)
    await call_climate(hass, action, **data)
    assert frames(setup)[-1] == (True, 0, 12)
    assert sent(setup)[-1].data[6] == state
    assert hass.states.get(CLIMATE).state == "off"


async def test_should_start_over_when_turned_on_after_the_wanted_off(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, clock: FrozenDateTimeFactory
) -> None:
    """Somebody who asks for On does not get Off."""
    await start(hass)
    await wait(hass, clock, 58)
    await call_climate(hass, "set_fan_mode", fan_mode="1")
    await wait(hass, clock, 4)
    await call_climate(hass, "turn_on")
    assert frames(setup)[-1] == (True, 6, 18)
    assert times(hass) == (122, 242)


async def test_should_turn_off_instead_of_boost_after_the_wanted_off(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, clock: FrozenDateTimeFactory
) -> None:
    """Powerful needs a unit that is on."""
    await start(hass)
    await wait(hass, clock, 58)
    await call_climate(hass, "set_fan_mode", fan_mode="1")
    await wait(hass, clock, 4)
    await press(hass, POWERFUL)
    assert frames(setup)[-1] == (True, 0, 12)
    assert sent(setup)[-1].data[15] == 0
    assert hass.states.get(CLIMATE).state == "off"


async def test_should_keep_a_step_between_off_and_on(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, clock: FrozenDateTimeFactory
) -> None:
    """The shortest timer is one step, also when less is left."""
    await set_minutes(hass, off=20, on=10)
    await call_climate(hass, "turn_on")
    await wait(hass, clock, 18)
    await call_climate(hass, "turn_on")
    assert frames(setup) == [(True, 2, 3), (True, 1, 2)]
    assert times(hass) == (28, 38)
    await wait(hass, clock, 10)
    assert times(hass) == (None, 38)
    await wait(hass, clock, 10)
    assert hass.states.get(CLIMATE).state == "cool"


@pytest.mark.parametrize(
    ("domain", "action", "entity", "data", "byte", "value"),
    [
        ("climate", "set_temperature", CLIMATE, {"temperature": 20}, 7, 0x04),
        ("climate", "set_fan_mode", CLIMATE, {"fan_mode": "2"}, 9, 0x42),
        ("climate", "set_swing_mode", CLIMATE, {"swing_mode": "swing"}, 9, 0x78),
        ("switch", "turn_on", NIGHT_MODE, {}, 14, 0x40),
    ],
)
async def test_should_send_change_while_waiting(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    clock: FrozenDateTimeFactory,
    domain: str,
    action: str,
    entity: str,
    data: dict[str, Any],
    byte: int,
    value: int,
) -> None:
    """The unit starts alone, so it has to know the new setting before."""
    await start_and_wait_for_off(hass, clock)
    await hass.services.async_call(domain, action, {"entity_id": entity, **data}, True)
    assert frames(setup)[1:] == [(True, 0, 12)]
    assert sent(setup)[-1].data[byte] == value
    assert hass.states.get(CLIMATE).state == "off"
    assert times(hass) == (None, 180)
    await wait(hass, clock, 120)
    assert hass.states.get(CLIMATE).state == "cool"
    assert len(frames(setup)) == 2


async def test_should_keep_change_for_the_next_start_when_off(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """Without a timer nothing happens before somebody turns it on."""
    await set_minutes(hass, off=60, on=120)
    await call_climate(hass, "set_temperature", temperature=20)
    assert frames(setup) == []


async def test_should_start_over_when_turned_on_while_waiting(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, clock: FrozenDateTimeFactory
) -> None:
    """It is a new run."""
    await start_and_wait_for_off(hass, clock)
    await wait(hass, clock, 30)
    await call_climate(hass, "set_hvac_mode", hvac_mode="cool")
    assert frames(setup)[1:] == [(True, 6, 18)]
    assert times(hass) == (150, 270)


@pytest.mark.parametrize(
    ("action", "data"),
    [
        ("turn_off", {}),
        ("set_hvac_mode", {"hvac_mode": "off"}),
        ("set_temperature", {"temperature": 20, "hvac_mode": "off"}),
    ],
)
@pytest.mark.parametrize("already_off", [False, True])
async def test_should_stay_off_when_turned_off(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    clock: FrozenDateTimeFactory,
    action: str,
    data: dict[str, Any],
    already_off: bool,
) -> None:
    """Off clears the timers in the unit, even when it is already off."""
    await start(hass)
    if already_off:
        await wait(hass, clock, 60)
    await call_climate(hass, action, **data)
    assert frames(setup)[1:] == [(False, 0, 0)]
    assert times(hass) == (None, None)
    await wait(hass, clock, 24 * 60)
    assert hass.states.get(CLIMATE).state == "off"


# The settings and the cancel button


async def test_should_send_new_off_time_when_on(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, clock: FrozenDateTimeFactory
) -> None:
    """It counts from now, and the back-on time moves with it."""
    await call_climate(hass, "turn_on")
    await set_minutes(hass, on=60)
    await wait(hass, clock, 30)
    await set_minutes(hass, off=20)
    assert times(hass) == (50, 110)
    await set_minutes(hass, off=0)
    assert times(hass) == (None, None)
    await set_minutes(hass, off=0)
    assert frames(setup) == [(True, 0, 0), (True, 2, 8), (True, 0, 0)]


async def test_should_send_new_back_on_time_when_it_matters(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, clock: FrozenDateTimeFactory
) -> None:
    """Before the off it counts from there, and afterwards from now."""
    await start(hass)
    await wait(hass, clock, 30)
    await set_minutes(hass, on=30)
    assert times(hass) == (60, 90)
    await set_minutes(hass, on=0)
    assert times(hass) == (60, None)
    await set_minutes(hass, on=60)
    await wait(hass, clock, 40)
    assert times(hass) == (None, 120)
    await set_minutes(hass, on=20)
    assert times(hass) == (None, 90)
    await set_minutes(hass, on=0)
    assert times(hass) == (None, None)
    assert frames(setup)[1:] == [
        (True, 3, 6),
        (True, 3, 0),
        (True, 3, 9),
        (True, 0, 2),
        (False, 0, 0),
    ]


async def test_should_use_new_off_time_in_the_next_run_when_waiting(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, clock: FrozenDateTimeFactory
) -> None:
    """The back-on timer stays as it is."""
    await start_and_wait_for_off(hass, clock)
    await set_minutes(hass, off=30)
    assert times(hass) == (None, 180)
    assert len(frames(setup)) == 1
    await call_climate(hass, "turn_on")
    assert times(hass) == (90, 210)


@pytest.mark.parametrize("already_off", [False, True])
async def test_should_clear_timers_and_keep_settings_when_cancelled(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    clock: FrozenDateTimeFactory,
    already_off: bool,
) -> None:
    """The unit has to be told, but it stays on or off."""
    await start(hass)
    if already_off:
        await wait(hass, clock, 60)
    before = hass.states.get(CLIMATE).state
    await press(hass, CANCEL)
    assert frames(setup)[1:] == [(not already_off, 0, 0)]
    assert times(hass) == (None, None)
    await call_climate(hass, "set_fan_mode", fan_mode="1")
    await wait(hass, clock, 24 * 60)
    assert hass.states.get(CLIMATE).state == before
    assert hass.states.get(OFF_AFTER).state == "60"
    assert hass.states.get(ON_AFTER).state == "120"


async def test_should_send_cancel_when_no_timer_is_known(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """The handset may have set one."""
    await press(hass, CANCEL)
    await call_climate(hass, "turn_on")
    await press(hass, CANCEL)
    assert frames(setup) == [(False, 0, 0), (True, 0, 0), (True, 0, 0)]


async def test_should_offer_cancel_only_with_emitter(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """Without it the unit cannot be told. The settings can still change."""
    hass.states.async_set(EMITTER_ENTITY_ID, "unavailable")
    await hass.async_block_till_done()
    assert hass.states.get(CANCEL).state == "unavailable"
    await set_minutes(hass, off=30)
    assert hass.states.get(OFF_AFTER).state == "30"


async def test_should_stay_off_when_readme_automation_ran(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    clock: FrozenDateTimeFactory,
    tmp_path: Path,
) -> None:
    """An open window also counts while the unit waits to come back on."""
    hass.config.config_dir = str(tmp_path)
    readme = Path(__file__).parents[1].joinpath("README.md").read_text()
    example = readme.split("```yaml\n")[1].split("```")[0]
    window = "binary_sensor.living_room_window"
    assert window in example
    hass.states.async_set(window, "off")
    assert await async_setup_component(hass, "automation", parse_yaml(example))
    await start_and_wait_for_off(hass, clock)
    hass.states.async_set(window, "on")
    await wait(hass, clock, 2)
    assert times(hass) == (None, None)
    assert frames(setup)[1:] == [(False, 0, 0)]


async def test_should_send_on_behalf_of_the_user(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity, clock: FrozenDateTimeFactory
) -> None:
    """The logbook shows who changed a timer."""
    await call_climate(hass, "turn_on")
    for domain, action, entity, data in (
        ("number", "set_value", OFF_AFTER, {"value": 30}),
        ("button", "press", CANCEL, {}),
    ):
        await wait(hass, clock, 1)
        context = Context()
        await hass.services.async_call(
            domain, action, {"entity_id": entity, **data}, True, context
        )
        assert hass.states.get(EMITTER_ENTITY_ID).context.id == context.id


# The handset


async def test_should_clear_timers_when_handset_is_used(
    hass: HomeAssistant,
    setup_with_receiver: MockInfraredEmitterEntity,
    mock_infrared_receiver_entity: MockInfraredReceiverEntity,
    clock: FrozenDateTimeFactory,
) -> None:
    """Its frame replaces the timers in the unit."""
    await start(hass)
    hear(
        mock_infrared_receiver_entity,
        MitsubishiCommand(mode=MitsubishiMode.HEAT, temperature=26),
    )
    await hass.async_block_till_done()
    assert times(hass) == (None, None)
    await wait(hass, clock, 60)
    assert hass.states.get(CLIMATE).state == "heat"
    await call_climate(hass, "set_fan_mode", fan_mode="1")
    assert frames(setup_with_receiver)[1:] == [(True, 0, 0)]


async def test_should_show_off_when_handset_sets_only_an_on_timer(
    hass: HomeAssistant,
    setup_with_receiver: MockInfraredEmitterEntity,
    mock_infrared_receiver_entity: MockInfraredReceiverEntity,
) -> None:
    """That frame says on, but the unit turns off to wait."""
    await call_climate(hass, "turn_on")
    hear(
        mock_infrared_receiver_entity,
        AcState(power=False, temperature=24).to_command(on_in=6),
    )
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).state == "off"
    assert hass.states.get(CLIMATE).attributes["temperature"] == 24
    hear(
        mock_infrared_receiver_entity,
        AcState(power=True, temperature=24).to_command(off_in=6),
    )
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).state == "cool"


async def test_should_clear_timers_when_handset_is_used_during_a_send(
    hass: HomeAssistant,
    slow: SlowEmitter,
    mock_infrared_receiver_entity: MockInfraredReceiverEntity,
) -> None:
    """The press is newer than the frame."""
    await set_minutes(hass, off=60)
    turn_on = asyncio.ensure_future(call_climate(hass, "turn_on"))
    await until(lambda: slow.running)
    hear(
        mock_infrared_receiver_entity,
        MitsubishiCommand(mode=MitsubishiMode.HEAT, temperature=26),
    )
    slow.gate.set()
    await turn_on
    assert hass.states.get(CLIMATE).state == "heat"
    assert times(hass) == (None, None)


# Failures and delays


async def test_should_change_nothing_when_sending_fails(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The unit still has the timers from before."""
    await start(hass)
    fail_to_send(monkeypatch, setup)
    for command in (
        call_climate(hass, "turn_off"),
        press(hass, CANCEL),
        set_minutes(hass, off=30),
        set_minutes(hass, on=30),
    ):
        with pytest.raises(HomeAssistantError, match="offline"):
            await command
    assert hass.states.get(CLIMATE).state == "cool"
    assert times(hass) == (60, 180)
    assert hass.states.get(OFF_AFTER).state == "60"
    assert hass.states.get(ON_AFTER).state == "120"


async def test_should_set_no_timer_when_turning_on_fails(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nothing runs yet."""
    await set_minutes(hass, off=60)
    fail_to_send(monkeypatch, setup)
    with pytest.raises(HomeAssistantError, match="offline"):
        await call_climate(hass, "turn_on")
    assert hass.states.get(CLIMATE).state == "off"
    assert times(hass) == (None, None)


async def switch_during_a_send(
    hass: HomeAssistant, slow: SlowEmitter, clock: FrozenDateTimeFactory
) -> asyncio.Future[None]:
    """Change the fan just before the unit turns itself off, and let that happen."""
    slow.gate.set()
    await start(hass)
    await wait(hass, clock, 59)
    slow.gate.clear()
    change = asyncio.ensure_future(call_climate(hass, "set_fan_mode", fan_mode="1"))
    await until(lambda: slow.running)
    clock.tick(timedelta(minutes=1))
    async_fire_time_changed(hass)
    slow.gate.set()
    await asyncio.wait([change])
    await hass.async_block_till_done()
    return change


async def test_should_stay_on_when_unit_switched_during_a_send(
    hass: HomeAssistant, slow: SlowEmitter, clock: FrozenDateTimeFactory
) -> None:
    """The frame turns it on again, and sets the shortest timer."""
    change = await switch_during_a_send(hass, slow, clock)
    assert change.exception() is None
    assert as_frame(slow.started[-1]) == (True, 1, 12)
    assert hass.states.get(CLIMATE).state == "cool"
    assert times(hass) == (69, 179)


async def test_should_follow_unit_that_switched_during_a_failed_send(
    hass: HomeAssistant,
    slow: SlowEmitter,
    clock: FrozenDateTimeFactory,
) -> None:
    """It never got the frame, so it went off as planned."""
    slow.fails_from = 1
    change = await switch_during_a_send(hass, slow, clock)
    assert isinstance(change.exception(), HomeAssistantError)
    assert hass.states.get(CLIMATE).state == "off"
    assert times(hass) == (None, 180)


# Restarting and reloading


def saved_file(**timers: Any) -> dict[str, Any]:
    """Return the settings file of a unit that was on when Home Assistant stopped."""
    state = AcState(power=True, mode=HVACMode.HEAT, temperature=27).as_dict()
    return {"version": 1, "data": {"settings": state, "timers": timers}}


def saved_times(off: int | None, on: int | None) -> dict[str, str | None]:
    """Return times in minutes after the start as the file holds them."""
    return {
        name: None
        if minutes is None
        else (START + timedelta(minutes=minutes)).isoformat()
        for name, minutes in (("off", off), ("on", on))
    }


async def test_should_save_everything_at_once(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    hass_storage: dict[str, Any],
    key: str,
    clock: FrozenDateTimeFactory,
) -> None:
    """A crash right after a change must not lose it."""
    await set_minutes(hass, off=30, on=60)
    await call_climate(hass, "set_temperature", temperature=27, hvac_mode="heat")
    await wait(hass, clock, 4)
    await call_climate(hass, "turn_on")
    await wait(hass, clock, 1)
    assert hass_storage[key]["data"] == {
        "settings": {
            "power": True,
            "mode": "heat",
            "temperature": 27,
            "fan": "auto",
            "vane": "auto",
            "wide_vane": "center",
            "econo_cool": False,
            "night_mode": False,
        },
        "timers": {
            "off_after": 0.5,
            "on_after": 1,
            "wanted": saved_times(30, 90),
            "expected": saved_times(34, 94),
        },
    }


@pytest.mark.parametrize(
    ("off", "on", "state", "left"),
    [
        (10, 70, "heat", (10, 70)),
        (-10, 50, "off", (None, 50)),
        (-70, -10, "heat", (None, None)),
        (-10, None, "off", (None, None)),
        (715, 1435, "heat", (715, 1435)),
    ],
)
async def test_should_catch_up_after_downtime(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    mock_infrared_emitter_entity: MockInfraredEmitterEntity,
    hass_storage: dict[str, Any],
    key: str,
    off: int,
    on: int | None,
    state: str,
    left: tuple[int | None, int | None],
) -> None:
    """The unit went on without Home Assistant."""
    hass_storage[key] = saved_file(
        off_after=1,
        on_after=1,
        wanted=saved_times(off, on),
        expected=saved_times(off, on),
    )
    await set_up(hass, entry)
    assert hass.states.get(CLIMATE).state == state
    assert times(hass) == left
    assert frames(mock_infrared_emitter_entity) == []


async def test_should_remember_exact_and_expected_times(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    mock_infrared_emitter_entity: MockInfraredEmitterEntity,
    hass_storage: dict[str, Any],
    key: str,
) -> None:
    """The sensors show what the unit does, and frames start from the exact times."""
    hass_storage[key] = saved_file(
        off_after=1,
        on_after=1,
        wanted=saved_times(54, 114),
        expected=saved_times(58, 118),
    )
    await set_up(hass, entry)
    assert times(hass) == (58, 118)
    await call_climate(hass, "turn_on")
    assert frames(mock_infrared_emitter_entity) == [(True, 5, 11)]


@pytest.mark.parametrize("disabled", [False, True])
async def test_should_continue_after_reload(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    entry: MockConfigEntry,
    clock: FrozenDateTimeFactory,
    disabled: bool,
) -> None:
    """Also when the thermostat entity is disabled."""
    await start(hass)
    if disabled:
        er.async_get(hass).async_update_entity(
            CLIMATE, disabled_by=er.RegistryEntryDisabler.USER
        )
    clock.tick(timedelta(minutes=30))
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert times(hass) == (60, 180)
    await wait(hass, clock, 30)
    assert times(hass) == (None, 180)
    assert entry.runtime_data.state.power is False
    assert len(frames(setup)) == 1


async def test_should_stop_following_when_unloaded(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    entry: MockConfigEntry,
    clock: FrozenDateTimeFactory,
) -> None:
    """By then another object may follow the unit."""
    await start(hass)
    ac = entry.runtime_data
    assert await hass.config_entries.async_unload(entry.entry_id)
    await wait(hass, clock, 60)
    assert ac.state.power is True


# The settings file


async def test_should_not_write_after_unloading(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    key: str,
    clock: FrozenDateTimeFactory,
) -> None:
    """By then the file belongs to the object that replaced this one."""
    ac = entry.runtime_data
    assert await hass.config_entries.async_unload(entry.entry_id)
    before = hass_storage.pop(key)
    assert before["data"]["settings"]["power"] is False
    ac.async_update(AcState(power=True))
    await wait(hass, clock, 1)
    assert key not in hass_storage


async def test_should_take_over_settings_from_older_version(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    mock_infrared_emitter_entity: MockInfraredEmitterEntity,
    hass_storage: dict[str, Any],
    key: str,
    clock: FrozenDateTimeFactory,
) -> None:
    """Before 0.3.0 only the thermostat saved them."""
    old = AcState(power=True, mode=HVACMode.HEAT, temperature=27)
    mock_restore_cache_with_extra_data(hass, [(State(CLIMATE, "heat"), old.as_dict())])
    await set_up(hass, entry)
    await wait(hass, clock, 1)
    assert hass_storage[key]["data"]["settings"]["temperature"] == 27
    assert hass.states.get(CLIMATE).state == "heat"
    assert times(hass) == (None, None)


async def test_should_not_write_before_the_thermostat_restored(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    mock_infrared_emitter_entity: MockInfraredEmitterEntity,
    hass_storage: dict[str, Any],
    key: str,
    clock: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A crash at that moment must not lose the settings of an older version."""
    old = AcState(power=True, mode=HVACMode.HEAT, temperature=27)
    mock_restore_cache_with_extra_data(hass, [(State(CLIMATE, "heat"), old.as_dict())])
    restore = MitsubishiElectricAc.async_get_last_extra_data
    written = []

    async def restore_slowly(thermostat: MitsubishiElectricAc) -> Any:
        entry.runtime_data.async_notify()
        clock.tick(timedelta(seconds=1))
        async_fire_time_changed(hass)
        for _ in range(50):
            await asyncio.sleep(0)
        written.append(key in hass_storage)
        return await restore(thermostat)

    monkeypatch.setattr(
        MitsubishiElectricAc, "async_get_last_extra_data", restore_slowly
    )
    await set_up(hass, entry)
    await wait(hass, clock, 1)
    assert written == [False]
    assert hass_storage[key]["data"]["settings"]["temperature"] == 27


@pytest.mark.parametrize(
    "timers",
    [
        None,
        {},
        {"off_after": 99, "on_after": 0},
        {"off_after": 1, "on_after": 0, "wanted": {"off": "soon", "on": None}},
        {
            "off_after": 1,
            "on_after": 0,
            "wanted": saved_times(60, None),
            "expected": {"off": "2026-12-22T13:00:00", "on": None},
        },
        {
            "off_after": 1,
            "on_after": 0,
            "wanted": saved_times(60, None),
            "expected": saved_times(None, 60),
        },
        # Saved while the clock was wrong. The unit cannot wait for this long.
        {
            "off_after": 1,
            "on_after": 0,
            "wanted": saved_times(4320, None),
            "expected": saved_times(4320, None),
        },
        # A timer of version 0.3, which the unit knows nothing about.
        {
            "off_after": 1,
            "on_after": 0,
            "next": {"power": False, "at": "2026-12-22T13:00:00+00:00"},
        },
    ],
)
async def test_should_start_without_timers_when_file_is_damaged(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    mock_infrared_emitter_entity: MockInfraredEmitterEntity,
    hass_storage: dict[str, Any],
    key: str,
    timers: dict[str, Any] | None,
) -> None:
    """The unit must stay controllable."""
    hass_storage[key] = saved_file()
    hass_storage[key]["data"]["timers"] = timers
    await set_up(hass, entry)
    assert hass.states.get(CLIMATE).attributes["temperature"] == 27
    assert times(hass) == (None, None)
    assert not sent(mock_infrared_emitter_entity)


async def test_should_keep_settings_from_version_0_3(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    mock_infrared_emitter_entity: MockInfraredEmitterEntity,
    hass_storage: dict[str, Any],
    key: str,
) -> None:
    """That version saved hours too, but showed them."""
    hass_storage[key] = saved_file(off_after=1.5, on_after=12, next=None)
    await set_up(hass, entry)
    assert hass.states.get(OFF_AFTER).state == "90"
    assert hass.states.get(ON_AFTER).state == "720"


@pytest.mark.parametrize("content", [{}, {"settings": {"mode": "?"}, "timers": {}}])
async def test_should_use_thermostat_copy_when_file_is_damaged(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    mock_infrared_emitter_entity: MockInfraredEmitterEntity,
    hass_storage: dict[str, Any],
    key: str,
    content: dict[str, Any],
) -> None:
    """It is better than starting from the defaults."""
    old = AcState(power=True, mode=HVACMode.HEAT, temperature=27)
    mock_restore_cache_with_extra_data(hass, [(State(CLIMATE, "heat"), old.as_dict())])
    hass_storage[key] = {"version": 1, "data": content}
    await set_up(hass, entry)
    state = hass.states.get(CLIMATE)
    assert (state.state, state.attributes["temperature"]) == ("heat", 27)


async def test_should_delete_file_when_removed(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    key: str,
) -> None:
    """A new entry must not start with old timers."""
    await set_minutes(hass, off=60)
    await call_climate(hass, "turn_on")
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert key not in hass_storage
