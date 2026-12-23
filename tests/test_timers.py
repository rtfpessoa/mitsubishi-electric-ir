"""Tests for turning off after a while and back on after another."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.climate import HVACMode
from homeassistant.core import HomeAssistant, State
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
START = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)

HANDSET_ON = MitsubishiCommand(mode=MitsubishiMode.HEAT, temperature=26)
HANDSET_OFF = MitsubishiCommand(mode=MitsubishiMode.HEAT, temperature=26, power=False)


@pytest.fixture(autouse=True)
def clock(freezer: FrozenDateTimeFactory) -> FrozenDateTimeFactory:
    """Stop the clock at noon."""
    freezer.move_to(START)
    return freezer


@pytest.fixture
def key(entry: MockConfigEntry) -> str:
    """Return the name of the settings file."""
    return f"{DOMAIN}.{entry.entry_id}"


async def set_hours(
    hass: HomeAssistant, *, off: float | None = None, on: float | None = None
) -> None:
    """Change the timer settings."""
    for number, hours in ((OFF_AFTER, off), (ON_AFTER, on)):
        if hours is not None:
            await hass.services.async_call(
                "number", "set_value", {"entity_id": number, "value": hours}, True
            )


async def cancel_timers(hass: HomeAssistant) -> None:
    """Press the cancel button."""
    await hass.services.async_call("button", "press", {"entity_id": CANCEL}, True)


async def wait(
    hass: HomeAssistant, clock: FrozenDateTimeFactory, **time: float
) -> None:
    """Let time pass."""
    clock.tick(timedelta(**time))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


def times(hass: HomeAssistant) -> tuple[float | None, float | None]:
    """Return when it turns off and back on, in hours after the start."""

    def hours(sensor: str) -> float | None:
        value = hass.states.get(sensor).state
        if value == "unknown":
            return None
        return (datetime.fromisoformat(value) - START) / timedelta(hours=1)

    return hours(OFF_AT), hours(ON_AT)


def powers(emitter: MockInfraredEmitterEntity) -> list[bool]:
    """Return whether each frame so far turned the unit on."""
    return [command.state.power for command in sent(emitter)]


def fail_to_send(
    monkeypatch: pytest.MonkeyPatch, emitter: MockInfraredEmitterEntity
) -> list[MitsubishiCommand]:
    """Make every send fail and return the attempts."""
    attempts: list[MitsubishiCommand] = []

    async def fail(command: MitsubishiCommand) -> None:
        attempts.append(command)
        raise HomeAssistantError("RM4 mini offline")

    monkeypatch.setattr(emitter, "async_send_command", fail)
    return attempts


def warnings(caplog: pytest.LogCaptureFixture) -> str:
    """Return what the log shows by default."""
    return "\n".join(
        record.getMessage()
        for record in caplog.records
        if record.levelno >= logging.WARNING
    )


def fail_slowly(
    monkeypatch: pytest.MonkeyPatch, emitter: MockInfraredEmitterEntity
) -> SlowEmitter:
    """Make every send fail once the gate opens."""
    slow = SlowEmitter()

    async def fail(command: MitsubishiCommand) -> None:
        await slow.send(command)
        raise HomeAssistantError("RM4 mini offline")

    monkeypatch.setattr(emitter, "async_send_command", fail)
    return slow


# What each event does


async def test_should_do_nothing_by_default(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    clock: FrozenDateTimeFactory,
) -> None:
    """Both timers start as never."""
    assert hass.states.get(OFF_AFTER).state == "0.0"
    assert hass.states.get(ON_AFTER).state == "0.0"
    await call_climate(hass, "turn_on")
    assert times(hass) == (None, None)
    await wait(hass, clock, hours=13)
    assert powers(setup) == [True]


async def test_should_turn_off_after_the_set_time(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    clock: FrozenDateTimeFactory,
) -> None:
    """Without a back-on time it stays off."""
    await set_hours(hass, off=1.5)
    assert times(hass) == (None, None)
    await call_climate(hass, "turn_on")
    assert times(hass) == (1.5, None)
    await wait(hass, clock, minutes=89)
    assert powers(setup) == [True]
    await wait(hass, clock, minutes=1)
    assert powers(setup) == [True, False]
    assert hass.states.get(CLIMATE).state == "off"
    assert times(hass) == (None, None)
    await wait(hass, clock, hours=13)
    assert len(sent(setup)) == 2


async def test_should_cycle_when_both_are_set(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    clock: FrozenDateTimeFactory,
) -> None:
    """It comes back with the last settings and is timed again."""
    await set_hours(hass, off=1, on=2)
    await call_climate(hass, "set_temperature", temperature=25, hvac_mode="heat")
    await wait(hass, clock, hours=1)
    assert times(hass) == (None, 3)
    await wait(hass, clock, hours=2)
    assert times(hass) == (4, None)
    await wait(hass, clock, hours=1)
    assert powers(setup) == [True, False, True, False]
    back_on = sent(setup)[2].state
    assert (back_on.mode, back_on.temperature) == (MitsubishiMode.HEAT, 25)


@pytest.mark.parametrize(
    ("action", "data"),
    [
        ("turn_on", {}),
        ("set_hvac_mode", {"hvac_mode": "heat"}),
        ("set_temperature", {"temperature": 20}),
        ("set_temperature", {"temperature": 20, "hvac_mode": "dry"}),
        ("set_fan_mode", {"fan_mode": "2"}),
        ("set_swing_mode", {"swing_mode": "3"}),
    ],
)
async def test_should_keep_off_timer_when_changed_while_on(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    clock: FrozenDateTimeFactory,
    action: str,
    data: dict[str, Any],
) -> None:
    """Only turning it on starts the timer."""
    await set_hours(hass, off=2)
    await call_climate(hass, "turn_on")
    await wait(hass, clock, hours=1)
    await call_climate(hass, action, **data)
    assert times(hass) == (2, None)


async def test_should_not_start_timer_when_already_on(
    hass: HomeAssistant, setup: MockInfraredEmitterEntity
) -> None:
    """A cancelled timer does not come back with the next command."""
    await set_hours(hass, off=2)
    await call_climate(hass, "turn_on")
    await cancel_timers(hass)
    await call_climate(hass, "turn_on")
    assert times(hass) == (None, None)


async def turned_off_by_timer(
    hass: HomeAssistant, clock: FrozenDateTimeFactory
) -> None:
    """Get to one hour after the start, with back-on due two hours later."""
    await set_hours(hass, off=1, on=2)
    await call_climate(hass, "turn_on")
    await wait(hass, clock, hours=1)
    assert times(hass) == (None, 3)


@pytest.mark.parametrize(
    ("action", "data"),
    [
        ("set_temperature", {"temperature": 20}),
        ("set_fan_mode", {"fan_mode": "2"}),
        ("set_swing_mode", {"swing_mode": "3"}),
    ],
)
async def test_should_keep_back_on_timer_when_changed_while_off(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    clock: FrozenDateTimeFactory,
    action: str,
    data: dict[str, Any],
) -> None:
    """The change is kept for the next start."""
    await turned_off_by_timer(hass, clock)
    await call_climate(hass, action, **data)
    assert times(hass) == (None, 3)
    assert len(sent(setup)) == 2


async def test_should_drop_back_on_timer_when_turned_on(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    clock: FrozenDateTimeFactory,
) -> None:
    """Choosing a mode counts as turning it on."""
    await turned_off_by_timer(hass, clock)
    await call_climate(hass, "set_hvac_mode", hvac_mode="cool")
    assert times(hass) == (2, None)


async def test_should_drop_back_on_timer_when_turned_on_without_off_time(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    clock: FrozenDateTimeFactory,
) -> None:
    """Nothing is left to wait for."""
    await turned_off_by_timer(hass, clock)
    await set_hours(hass, off=0)
    assert times(hass) == (None, 3)
    await call_climate(hass, "turn_on")
    assert times(hass) == (None, None)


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
    """Off cancels both timers, even when it is already off."""
    if already_off:
        await turned_off_by_timer(hass, clock)
    else:
        await set_hours(hass, off=1, on=2)
        await call_climate(hass, "turn_on")
    await call_climate(hass, action, **data)
    assert times(hass) == (None, None)
    frames = len(sent(setup))
    await wait(hass, clock, hours=13)
    assert len(sent(setup)) == frames


@pytest.mark.parametrize("already_off", [False, True])
async def test_should_keep_settings_when_timers_are_cancelled(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    clock: FrozenDateTimeFactory,
    already_off: bool,
) -> None:
    """The button only stops what is running."""
    if already_off:
        await turned_off_by_timer(hass, clock)
    else:
        await set_hours(hass, off=1, on=2)
        await call_climate(hass, "turn_on")
    before = hass.states.get(CLIMATE).state
    frames = len(sent(setup))
    await cancel_timers(hass)
    assert times(hass) == (None, None)
    await wait(hass, clock, hours=13)
    assert len(sent(setup)) == frames
    assert hass.states.get(CLIMATE).state == before
    assert hass.states.get(OFF_AFTER).state == "1.0"
    assert hass.states.get(ON_AFTER).state == "2.0"


async def test_should_restart_off_timer_when_its_setting_changes(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    clock: FrozenDateTimeFactory,
) -> None:
    """Also when none was running, as long as the unit is on."""
    await call_climate(hass, "turn_on")
    await wait(hass, clock, hours=1)
    await set_hours(hass, off=3)
    assert times(hass) == (4, None)
    await wait(hass, clock, hours=1)
    await set_hours(hass, off=0.5)
    assert times(hass) == (2.5, None)
    await set_hours(hass, off=0)
    assert times(hass) == (None, None)
    await wait(hass, clock, hours=13)
    assert powers(setup) == [True]


async def test_should_use_new_off_time_in_the_next_run(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    clock: FrozenDateTimeFactory,
) -> None:
    """While it is off, only the back-on timer runs, and it stays."""
    await turned_off_by_timer(hass, clock)
    await set_hours(hass, off=4)
    assert times(hass) == (None, 3)
    await wait(hass, clock, hours=2)
    assert times(hass) == (7, None)


async def test_should_restart_back_on_timer_when_its_setting_changes(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    clock: FrozenDateTimeFactory,
) -> None:
    """Zero cancels it."""
    await turned_off_by_timer(hass, clock)
    await wait(hass, clock, hours=1)
    await set_hours(hass, on=5)
    assert times(hass) == (None, 7)
    await set_hours(hass, on=0)
    assert times(hass) == (None, None)


async def test_should_wait_for_automatic_off_before_back_on(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    clock: FrozenDateTimeFactory,
) -> None:
    """The back-on time does nothing on its own."""
    await set_hours(hass, on=1)
    assert times(hass) == (None, None)
    await call_climate(hass, "turn_on")
    await set_hours(hass, on=2)
    assert times(hass) == (None, None)
    await call_climate(hass, "turn_off")
    assert times(hass) == (None, None)
    await set_hours(hass, off=1)
    await call_climate(hass, "turn_on")
    await wait(hass, clock, hours=1)
    await set_hours(hass, on=0)
    await set_hours(hass, on=3)
    assert times(hass) == (None, None)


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
    await turned_off_by_timer(hass, clock)
    hass.states.async_set(window, "on")
    await wait(hass, clock, minutes=2)
    assert times(hass) == (None, None)
    await wait(hass, clock, hours=2)
    assert not any(powers(setup)[1:])


# The handset


async def test_should_follow_handset_power(
    hass: HomeAssistant,
    setup_with_receiver: MockInfraredEmitterEntity,
    mock_infrared_receiver_entity: MockInfraredReceiverEntity,
    clock: FrozenDateTimeFactory,
) -> None:
    """A receiver makes the handset count like Home Assistant."""
    await set_hours(hass, off=1, on=2)
    hear(mock_infrared_receiver_entity, HANDSET_ON)
    await hass.async_block_till_done()
    assert times(hass) == (1, None)
    await wait(hass, clock, minutes=30)
    hear(mock_infrared_receiver_entity, HANDSET_ON)
    await hass.async_block_till_done()
    assert times(hass) == (1, None)
    await wait(hass, clock, minutes=30)
    assert times(hass) == (None, 3)
    # Right after the timer, the same frame would count as its echo.
    await wait(hass, clock, minutes=1)
    hear(mock_infrared_receiver_entity, HANDSET_OFF)
    await hass.async_block_till_done()
    assert times(hass) == (None, None)


# Failed commands


async def test_should_keep_timers_when_a_command_fails(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Otherwise the unit could stay on without a timer."""
    await set_hours(hass, off=1)
    with monkeypatch.context() as patch:
        fail_to_send(patch, setup)
        with pytest.raises(HomeAssistantError):
            await call_climate(hass, "turn_on")
    assert times(hass) == (None, None)
    await call_climate(hass, "turn_on")
    fail_to_send(monkeypatch, setup)
    with pytest.raises(HomeAssistantError):
        await call_climate(hass, "turn_off")
    assert times(hass) == (1, None)


async def test_should_cancel_back_on_even_when_off_fails(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    clock: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Somebody wants it off."""
    await turned_off_by_timer(hass, clock)
    fail_to_send(monkeypatch, setup)
    with pytest.raises(HomeAssistantError):
        await call_climate(hass, "turn_off")
    assert times(hass) == (None, None)


# A timer and something else at the same moment


@pytest.fixture
async def off_is_waiting(
    hass: HomeAssistant, slow: SlowEmitter, clock: FrozenDateTimeFactory
) -> Callable[[Awaitable[None]], Awaitable[None]]:
    """Return a way to let the off timer end while a command is being sent."""
    slow.gate.set()
    await set_hours(hass, off=1, on=2)
    await call_climate(hass, "turn_on")
    slow.gate.clear()

    async def run(command: Awaitable[None]) -> None:
        task = asyncio.ensure_future(command)
        await until(lambda: slow.running)
        clock.tick(timedelta(hours=1))
        async_fire_time_changed(hass)
        for _ in range(20):
            await asyncio.sleep(0)
        slow.gate.set()
        await task
        await hass.async_block_till_done()

    return run


async def test_should_send_off_once_when_somebody_was_first(
    hass: HomeAssistant,
    slow: SlowEmitter,
    off_is_waiting: Callable[[Awaitable[None]], Awaitable[None]],
) -> None:
    """The timer finds that it is no longer due, so it stays off."""
    await off_is_waiting(call_climate(hass, "turn_off"))
    assert [c.state.power for c in slow.started] == [True, False]
    assert times(hass) == (None, None)


async def test_should_turn_off_after_a_change_that_was_first(
    hass: HomeAssistant,
    slow: SlowEmitter,
    off_is_waiting: Callable[[Awaitable[None]], Awaitable[None]],
) -> None:
    """A new temperature does not stop the timer."""
    await off_is_waiting(call_climate(hass, "set_temperature", temperature=20))
    assert [c.state.power for c in slow.started] == [True, True, False]
    assert times(hass) == (None, 3)


@pytest.fixture
async def off_is_sending(
    hass: HomeAssistant, slow: SlowEmitter, clock: FrozenDateTimeFactory
) -> SlowEmitter:
    """Stop while the off timer is sending."""
    slow.gate.set()
    await set_hours(hass, off=1, on=2)
    await call_climate(hass, "turn_on")
    slow.gate.clear()
    clock.tick(timedelta(hours=1))
    async_fire_time_changed(hass)
    await until(lambda: slow.running)
    return slow


async def finish(
    hass: HomeAssistant, slow: SlowEmitter, *actions: Awaitable[Any]
) -> None:
    """Queue actions behind the send, then let everything finish."""
    tasks = [asyncio.ensure_future(action) for action in actions]
    for _ in range(20):
        await asyncio.sleep(0)
    slow.gate.set()
    await asyncio.gather(*tasks)
    await hass.async_block_till_done()


async def test_should_run_command_that_waited_behind_the_timer(
    hass: HomeAssistant, off_is_sending: SlowEmitter
) -> None:
    """On and Off follow the usual rules afterwards."""
    await finish(hass, off_is_sending, call_climate(hass, "turn_on"))
    assert [c.state.power for c in off_is_sending.started] == [True, False, True]
    assert times(hass) == (2, None)


async def test_should_stay_off_when_off_waited_behind_the_timer(
    hass: HomeAssistant, off_is_sending: SlowEmitter
) -> None:
    """Back-on is cancelled again."""
    await finish(hass, off_is_sending, call_climate(hass, "turn_off"))
    assert times(hass) == (None, None)


async def test_should_keep_change_that_waited_behind_the_timer(
    hass: HomeAssistant, off_is_sending: SlowEmitter
) -> None:
    """It is sent with the next start."""
    await finish(
        hass, off_is_sending, call_climate(hass, "set_temperature", temperature=25)
    )
    state = hass.states.get(CLIMATE)
    assert (state.state, state.attributes["temperature"]) == ("off", 25)
    assert times(hass) == (None, 3)
    assert len(off_is_sending.started) == 2


async def test_should_time_again_when_handset_kept_it_on(
    hass: HomeAssistant,
    off_is_sending: SlowEmitter,
    mock_infrared_receiver_entity: MockInfraredReceiverEntity,
) -> None:
    """The press is newer than the timer."""
    hear(mock_infrared_receiver_entity, HANDSET_ON)
    await finish(hass, off_is_sending)
    assert hass.states.get(CLIMATE).state == "heat"
    assert times(hass) == (2, None)


async def test_should_not_come_back_when_handset_turned_it_off_meanwhile(
    hass: HomeAssistant,
    off_is_sending: SlowEmitter,
    mock_infrared_receiver_entity: MockInfraredReceiverEntity,
) -> None:
    """Somebody wants it off."""
    hear(mock_infrared_receiver_entity, HANDSET_OFF)
    await finish(hass, off_is_sending)
    assert times(hass) == (None, None)


async def test_should_not_come_back_when_cancelled_meanwhile(
    hass: HomeAssistant, off_is_sending: SlowEmitter
) -> None:
    """The frame cannot be taken back, but nothing follows it."""
    await cancel_timers(hass)
    await finish(hass, off_is_sending)
    assert hass.states.get(CLIMATE).state == "off"
    assert times(hass) == (None, None)


async def test_should_not_time_when_cancelled_during_somebodys_on(
    hass: HomeAssistant, slow: SlowEmitter
) -> None:
    """Cancelling counts for a start that is still being sent."""
    await set_hours(hass, off=1)
    turn_on = hass.async_create_task(call_climate(hass, "turn_on"))
    await until(lambda: slow.running)
    await cancel_timers(hass)
    await finish(hass, slow, turn_on)
    assert hass.states.get(CLIMATE).state != "off"
    assert times(hass) == (None, None)


async def test_should_not_time_when_cancelled_before_somebodys_on_had_its_turn(
    hass: HomeAssistant, slow: SlowEmitter
) -> None:
    """It also counts for a start that waits for another command."""
    slow.gate.set()
    await call_climate(hass, "turn_off")
    await set_hours(hass, off=1)
    slow.gate.clear()
    turn_off = hass.async_create_task(call_climate(hass, "turn_off"))
    await until(lambda: slow.running)
    turn_on = hass.async_create_task(
        hass.services.async_call("climate", "turn_on", {"entity_id": CLIMATE}, True)
    )
    for _ in range(20):
        await asyncio.sleep(0)
    await cancel_timers(hass)
    await finish(hass, slow, turn_off, turn_on)
    assert [c.state.power for c in slow.started] == [False, False, True]
    assert times(hass) == (None, None)


async def test_should_not_time_when_cancelled_after_changing_the_setting(
    hass: HomeAssistant, slow: SlowEmitter
) -> None:
    """The new setting waited for a command, and is kept for the next run."""
    slow.gate.set()
    await call_climate(hass, "turn_on")
    slow.gate.clear()
    fan = hass.async_create_task(call_climate(hass, "set_fan_mode", fan_mode="1"))
    await until(lambda: slow.running)
    setting = hass.async_create_task(set_hours(hass, off=1))
    for _ in range(20):
        await asyncio.sleep(0)
    await cancel_timers(hass)
    await finish(hass, slow, fan, setting)
    assert hass.states.get(OFF_AFTER).state == "1.0"
    assert times(hass) == (None, None)


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"off": 5}, (None, 3)),
        ({"off": 0}, (None, 3)),
        ({"on": 4}, (None, 5)),
        ({"on": 0}, (None, None)),
    ],
)
async def test_should_apply_setting_after_the_send(
    hass: HomeAssistant,
    off_is_sending: SlowEmitter,
    change: dict[str, float],
    expected: tuple[float | None, float | None],
) -> None:
    """The unit is off by then."""
    await finish(hass, off_is_sending, set_hours(hass, **change))
    assert times(hass) == expected


async def test_should_stay_off_when_handset_turned_it_off_during_back_on(
    hass: HomeAssistant,
    slow: SlowEmitter,
    mock_infrared_receiver_entity: MockInfraredReceiverEntity,
    clock: FrozenDateTimeFactory,
) -> None:
    """The press is newer than the timer."""
    slow.gate.set()
    await turned_off_by_timer(hass, clock)
    slow.gate.clear()
    clock.tick(timedelta(hours=2))
    async_fire_time_changed(hass)
    await until(lambda: slow.running)
    hear(mock_infrared_receiver_entity, HANDSET_OFF)
    await finish(hass, slow)
    assert hass.states.get(CLIMATE).state == "off"
    assert times(hass) == (None, None)


# Failures


async def test_should_retry_off_until_it_is_sent(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    clock: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """There is no limit, and only the first failure is logged."""
    await set_hours(hass, off=1, on=2)
    await call_climate(hass, "turn_on")
    with monkeypatch.context() as patch:
        attempts = fail_to_send(patch, setup)
        await wait(hass, clock, hours=1)
        for _ in range(30):
            await wait(hass, clock, minutes=1)
        assert len(attempts) == 31
        assert times(hass) == (1, None)
        assert hass.states.get(CLIMATE).state != "off"
    assert warnings(caplog).count("RM4 mini offline") == 1
    assert "Traceback" not in caplog.text
    await wait(hass, clock, minutes=1)
    assert powers(setup) == [True, False]
    # Back-on counts from the late Off.
    assert times(hass) == (None, pytest.approx(3 + 31 / 60))
    await wait(hass, clock, minutes=5)
    assert len(sent(setup)) == 2


async def test_should_retry_when_emitter_returns(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    clock: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """There is no need to wait for the next minute."""
    await set_hours(hass, off=1)
    await call_climate(hass, "turn_on")
    setup._attr_available = False
    setup.async_write_ha_state()
    with monkeypatch.context() as patch:
        attempts = fail_to_send(patch, setup)
        await wait(hass, clock, hours=1)
        assert len(attempts) == 1
    setup._attr_available = True
    setup.async_write_ha_state()
    await wait(hass, clock, seconds=1)
    assert powers(setup) == [True, False]


async def test_should_not_send_early_when_emitter_returns(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    clock: FrozenDateTimeFactory,
) -> None:
    """The timer is not due yet."""
    await set_hours(hass, off=1)
    await call_climate(hass, "turn_on")
    for available in (False, True):
        setup._attr_available = available
        setup.async_write_ha_state()
        await wait(hass, clock, seconds=1)
    assert powers(setup) == [True]
    assert times(hass) == (1, None)


async def test_should_skip_back_on_when_too_late(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    clock: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nobody expects it to start much later."""
    await turned_off_by_timer(hass, clock)
    with monkeypatch.context() as patch:
        attempts = fail_to_send(patch, setup)
        await wait(hass, clock, hours=2)
        for _ in range(9):
            await wait(hass, clock, minutes=1)
        assert len(attempts) == 10
        assert times(hass) == (None, 3)
        await wait(hass, clock, minutes=2)
        assert len(attempts) == 10
    assert times(hass) == (None, None)
    await wait(hass, clock, hours=1)
    assert powers(setup) == [True, False]


@pytest.mark.parametrize("how", ["cancel", "setting"])
async def test_should_stop_retrying_while_emitter_is_offline(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    clock: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    how: str,
) -> None:
    """The timer controls do not need the emitter."""
    await set_hours(hass, off=1)
    await call_climate(hass, "turn_on")
    setup._attr_available = False
    setup.async_write_ha_state()
    with monkeypatch.context() as patch:
        fail_to_send(patch, setup)
        await wait(hass, clock, hours=1)
    assert hass.states.get(CLIMATE).state == "unavailable"
    assert times(hass) == (1, None)
    if how == "cancel":
        await cancel_timers(hass)
    else:
        await set_hours(hass, off=0)
    assert times(hass) == (None, None)
    setup._attr_available = True
    setup.async_write_ha_state()
    await wait(hass, clock, hours=1)
    assert powers(setup) == [True]


async def test_should_not_promise_a_retry_when_cancelled_meanwhile(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    clock: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The failed switch no longer matters to anyone."""
    await set_hours(hass, off=1)
    await call_climate(hass, "turn_on")
    slow = fail_slowly(monkeypatch, setup)
    clock.tick(timedelta(hours=1))
    async_fire_time_changed(hass)
    await until(lambda: slow.running)
    await cancel_timers(hass)
    await finish(hass, slow)
    await wait(hass, clock, minutes=5)
    assert len(slow.started) == 1
    assert "trying again" not in caplog.text


async def test_should_log_the_failure_of_a_plan_that_replaced_a_failing_one(
    hass: HomeAssistant,
    setup_with_receiver: MockInfraredEmitterEntity,
    mock_infrared_receiver_entity: MockInfraredReceiverEntity,
    clock: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Each plan reports its own first failure."""
    await turned_off_by_timer(hass, clock)
    slow = fail_slowly(monkeypatch, setup_with_receiver)
    clock.tick(timedelta(hours=2))
    async_fire_time_changed(hass)
    await until(lambda: slow.running)
    hear(mock_infrared_receiver_entity, HANDSET_ON)
    await finish(hass, slow)
    assert "trying again" not in caplog.text
    await wait(hass, clock, hours=1)
    assert caplog.text.count("could not turn the unit off, trying again") == 1


async def test_should_log_an_unexpected_failure_once_with_its_origin(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    clock: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A bug in an emitter must not fill the log, and must not end the retries."""
    await set_hours(hass, off=1)
    await call_climate(hass, "turn_on")

    async def fail(_: MitsubishiCommand) -> None:
        raise ValueError("boom")

    with monkeypatch.context() as patch:
        patch.setattr(setup, "async_send_command", fail)
        await wait(hass, clock, hours=1)
        for _ in range(3):
            await wait(hass, clock, minutes=1)
    assert caplog.text.count("Traceback") == 1
    assert caplog.text.count("ValueError: boom") == 1
    await wait(hass, clock, minutes=1)
    assert powers(setup) == [True, False]


# Restarting and reloading


def saved_file(
    *, power: bool, next_power: bool | None, at: float = 0, **changes: Any
) -> dict[str, Any]:
    """Return the settings file as an earlier start left it."""
    state = AcState(power=power, mode=HVACMode.HEAT, temperature=27).as_dict()
    timers = {"off_after": 1, "on_after": 2, "next": None}
    if next_power is not None:
        due = START + timedelta(hours=at)
        timers["next"] = {"power": next_power, "at": due.isoformat()}
    return {"version": 1, "data": {"settings": state, "timers": timers | changes}}


async def test_should_save_everything_at_once(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    hass_storage: dict[str, Any],
    key: str,
    clock: FrozenDateTimeFactory,
) -> None:
    """A crash right after a change must not lose it."""
    await set_hours(hass, off=1, on=2)
    await call_climate(hass, "set_temperature", temperature=27, hvac_mode="heat")
    await wait(hass, clock, seconds=1)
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
            "off_after": 1,
            "on_after": 2,
            "next": {"power": False, "at": "2026-12-22T13:00:00+00:00"},
        },
    }


async def test_should_prefer_the_file_after_a_crash(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    mock_infrared_emitter_entity: MockInfraredEmitterEntity,
    hass_storage: dict[str, Any],
    key: str,
    clock: FrozenDateTimeFactory,
) -> None:
    """What Home Assistant saved for the thermostat can be 15 minutes older."""
    mock_restore_cache_with_extra_data(
        hass, [(State(CLIMATE, "cool"), AcState(power=True).as_dict())]
    )
    hass_storage[key] = saved_file(power=False, next_power=True, at=1)
    await set_up(hass, entry)
    state = hass.states.get(CLIMATE)
    assert (state.state, state.attributes["temperature"]) == ("off", 27)
    assert times(hass) == (None, 1)
    await wait(hass, clock, hours=1)
    assert powers(mock_infrared_emitter_entity) == [True]
    assert times(hass) == (2, None)


async def test_should_send_missed_off_after_downtime(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    mock_infrared_emitter_entity: MockInfraredEmitterEntity,
    hass_storage: dict[str, Any],
    key: str,
    clock: FrozenDateTimeFactory,
) -> None:
    """Back-on counts from the late Off, even when it was due as well."""
    hass_storage[key] = saved_file(power=True, next_power=False, at=-8)
    await set_up(hass, entry)
    await wait(hass, clock, seconds=1)
    assert powers(mock_infrared_emitter_entity) == [False]
    assert times(hass) == (None, pytest.approx(2, abs=0.01))


@pytest.mark.parametrize(("minutes_late", "frames"), [(9, [True]), (11, [])])
async def test_should_send_missed_back_on_only_when_recent(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    mock_infrared_emitter_entity: MockInfraredEmitterEntity,
    hass_storage: dict[str, Any],
    key: str,
    clock: FrozenDateTimeFactory,
    minutes_late: int,
    frames: list[bool],
) -> None:
    """Coming back hours late would be a surprise."""
    hass_storage[key] = saved_file(power=False, next_power=True, at=-minutes_late / 60)
    await set_up(hass, entry)
    await wait(hass, clock, seconds=1)
    assert powers(mock_infrared_emitter_entity) == frames
    assert times(hass)[1] is None


async def test_should_send_missed_off_when_emitter_loads_later(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    key: str,
    clock: FrozenDateTimeFactory,
) -> None:
    """At startup the emitter can be the last to arrive."""
    er.async_get(hass).async_get_or_create(
        "infrared", "broadlink", "rm4", suggested_object_id="test_ir_emitter"
    )
    hass_storage[key] = saved_file(power=True, next_power=False, at=-1)
    await set_up(hass, entry)
    await wait(hass, clock, seconds=1)
    assert times(hass) == (-1, None)
    tried: list[object] = []

    async def record(*args: object) -> None:
        tried.append(args[2])

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(
            "custom_components.mitsubishi_electric_ir.device.async_send_command",
            record,
        )
        hass.states.async_set(EMITTER_ENTITY_ID, "unknown")
        await wait(hass, clock, seconds=1)
    assert len(tried) == 1
    assert hass.states.get(CLIMATE).state == "off"


async def test_should_limit_remaining_time_when_clock_was_wrong(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    mock_infrared_emitter_entity: MockInfraredEmitterEntity,
    hass_storage: dict[str, Any],
    key: str,
) -> None:
    """A board without a battery clock can start in the past."""
    hass_storage[key] = saved_file(power=True, next_power=False, at=500)
    await set_up(hass, entry)
    assert times(hass) == (1, None)


@pytest.mark.parametrize("disabled", [False, True])
async def test_should_continue_after_reload(
    hass: HomeAssistant,
    setup: MockInfraredEmitterEntity,
    entry: MockConfigEntry,
    clock: FrozenDateTimeFactory,
    disabled: bool,
) -> None:
    """Also when the thermostat entity is disabled."""
    await set_hours(hass, off=1, on=2)
    await call_climate(hass, "set_temperature", temperature=27, hvac_mode="heat")
    if disabled:
        er.async_get(hass).async_update_entity(
            CLIMATE, disabled_by=er.RegistryEntryDisabler.USER
        )
    clock.tick(timedelta(minutes=30))
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert times(hass) == (1, None)
    await wait(hass, clock, minutes=30)
    assert times(hass) == (None, 3)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await wait(hass, clock, hours=2)
    assert powers(setup) == [True, False, True]
    back_on = sent(setup)[-1].state
    assert (back_on.mode, back_on.temperature) == (MitsubishiMode.HEAT, 27)


async def test_should_send_off_once_when_reloaded_during_the_send(
    hass: HomeAssistant,
    off_is_sending: SlowEmitter,
    entry: MockConfigEntry,
    clock: FrozenDateTimeFactory,
) -> None:
    """The new object goes on where the old one stopped."""
    await finish(hass, off_is_sending, hass.config_entries.async_reload(entry.entry_id))
    assert times(hass) == (None, 3)
    await wait(hass, clock, minutes=5)
    assert [c.state.power for c in off_is_sending.started] == [True, False]


async def test_should_send_off_once_when_due_during_a_reload(
    hass: HomeAssistant,
    slow: SlowEmitter,
    entry: MockConfigEntry,
    clock: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The old object is refused and must not try again."""
    slow.gate.set()
    await set_hours(hass, off=1)
    await call_climate(hass, "turn_on")
    slow.gate.clear()
    fan = hass.async_create_task(call_climate(hass, "set_fan_mode", fan_mode="1"))
    await until(lambda: slow.running)
    reload = hass.async_create_task(hass.config_entries.async_reload(entry.entry_id))
    for _ in range(20):
        await asyncio.sleep(0)
    clock.tick(timedelta(hours=1))
    async_fire_time_changed(hass)
    for _ in range(20):
        await asyncio.sleep(0)
    slow.gate.set()
    await asyncio.gather(fan, reload)
    await wait(hass, clock, minutes=5)
    assert [c.state.power for c in slow.started] == [True, True, False]
    assert "being reloaded" not in warnings(caplog)


async def test_should_refuse_to_cancel_what_was_already_reloaded(
    hass: HomeAssistant, slow: SlowEmitter, entry: MockConfigEntry
) -> None:
    """Otherwise the button seems to work while the timer runs on."""
    slow.gate.set()
    await set_hours(hass, off=1)
    await call_climate(hass, "turn_on")
    slow.gate.clear()
    fan = hass.async_create_task(call_climate(hass, "set_fan_mode", fan_mode="1"))
    await until(lambda: slow.running)
    timers = entry.runtime_data.timers
    reload = hass.async_create_task(hass.config_entries.async_reload(entry.entry_id))
    await finish(hass, slow, fan, reload)
    with pytest.raises(HomeAssistantError, match="reloaded"):
        timers.async_cancel()
    assert times(hass) == (1, None)
    await cancel_timers(hass)
    assert times(hass) == (None, None)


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
    await wait(hass, clock, seconds=1)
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
    await wait(hass, clock, seconds=1)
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
    await wait(hass, clock, seconds=1)
    assert written == [False]
    assert hass_storage[key]["data"]["settings"]["temperature"] == 27


@pytest.mark.parametrize(
    "timers",
    [
        None,
        {},
        {"off_after": 99, "on_after": 0, "next": None},
        {"off_after": 1, "on_after": 0, "next": {"power": False, "at": "soon"}},
        {"off_after": 1, "on_after": 0, "next": {"power": True, "at": "2026-12-22"}},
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
    hass_storage[key] = saved_file(power=True, next_power=None)
    hass_storage[key]["data"]["timers"] = timers
    await set_up(hass, entry)
    assert hass.states.get(CLIMATE).attributes["temperature"] == 27
    assert times(hass) == (None, None)
    assert not sent(mock_infrared_emitter_entity)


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
    await set_hours(hass, off=1)
    await call_climate(hass, "turn_on")
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert key not in hass_storage
