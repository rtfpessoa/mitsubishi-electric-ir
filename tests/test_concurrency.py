"""Tests for what happens while a command is still being sent."""

import asyncio

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from infrared_protocols.commands.mitsubishi import (
    MitsubishiCommand,
    MitsubishiFanSpeed,
    MitsubishiMode,
)
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.infrared.common import (
    MockInfraredEmitterEntity,
    MockInfraredReceiverEntity,
)

from .conftest import (
    CLIMATE,
    HANDSET_SENSOR,
    SlowEmitter,
    call_climate,
    hear,
    until,
)

HEAT_26 = MitsubishiCommand(mode=MitsubishiMode.HEAT, temperature=26)


@pytest.mark.parametrize("powerful", [False, True])
async def test_should_keep_handset_press_heard_during_a_send(
    hass: HomeAssistant,
    slow: SlowEmitter,
    mock_infrared_receiver_entity: MockInfraredReceiverEntity,
    entry: MockConfigEntry,
    powerful: bool,
) -> None:
    """The press is newer than the settings that were being sent."""
    slow.gate.set()
    await call_climate(hass, "set_temperature", temperature=20, hvac_mode="cool")
    slow.gate.clear()
    if powerful:
        action = hass.services.async_call(
            "button",
            "press",
            {"entity_id": "button.mitsubishi_ac_powerful"},
            blocking=True,
        )
    else:
        action = call_climate(hass, "set_fan_mode", fan_mode="1")
    task = hass.async_create_task(action)
    await until(lambda: slow.running)
    hear(mock_infrared_receiver_entity, HEAT_26)
    slow.gate.set()
    await task
    state = hass.states.get(CLIMATE)
    assert (state.state, state.attributes["temperature"]) == ("heat", 26)


async def test_should_send_one_command_at_a_time(
    hass: HomeAssistant, slow: SlowEmitter
) -> None:
    """The second change waits, and builds on the first."""
    tasks = [
        hass.async_create_task(
            call_climate(hass, "set_temperature", temperature=20, hvac_mode="heat")
        ),
        hass.async_create_task(
            hass.services.async_call(
                "select",
                "select_option",
                {
                    "entity_id": "select.mitsubishi_ac_horizontal_vane",
                    "option": "left",
                },
                blocking=True,
            )
        ),
    ]
    await until(lambda: slow.running)
    for _ in range(20):
        await asyncio.sleep(0)
    slow.gate.set()
    await asyncio.gather(*tasks)
    assert slow.most_running == 1
    assert len(slow.started) == 2
    assert slow.started[-1].state.mode is MitsubishiMode.HEAT
    assert slow.started[-1].horizontal_position == 1


@pytest.mark.parametrize(
    "order", [("night_mode", "econo_cool"), ("econo_cool", "night_mode")]
)
async def test_should_keep_program_when_a_scene_swaps_it(
    hass: HomeAssistant, slow: SlowEmitter, order: tuple[str, str]
) -> None:
    """A scene sets both switches at once. The one it ends must not end the other."""
    econo, night = "switch.mitsubishi_ac_econo_cool", "switch.mitsubishi_ac_night_mode"
    states = {econo: "off", night: "on"}
    entities = {f"switch.mitsubishi_ac_{key}": "" for key in order}
    scene = {"name": "Sleep", "entities": {name: states[name] for name in entities}}
    assert await async_setup_component(hass, "scene", {"scene": [scene]})
    await hass.async_block_till_done()
    slow.gate.set()
    await call_climate(hass, "set_temperature", temperature=20, hvac_mode="cool")
    await hass.services.async_call("switch", "turn_on", {"entity_id": econo}, True)
    assert hass.states.get(econo).state == "on"
    slow.gate.clear()
    apply = hass.async_create_task(
        hass.services.async_call("scene", "turn_on", {"entity_id": "scene.sleep"}, True)
    )
    await until(lambda: slow.running)
    for _ in range(20):
        await asyncio.sleep(0)
    slow.gate.set()
    await apply
    assert hass.states.get(night).state == "on"
    assert hass.states.get(econo).state == "off"


async def test_should_remember_settings_when_reloaded_during_a_send(
    hass: HomeAssistant, slow: SlowEmitter, entry: MockConfigEntry
) -> None:
    """Saving the options must not forget the command on its way."""
    task = hass.async_create_task(
        call_climate(hass, "set_temperature", temperature=20, hvac_mode="cool")
    )
    await until(lambda: slow.running)
    reload = hass.async_create_task(hass.config_entries.async_reload(entry.entry_id))
    for _ in range(20):
        await asyncio.sleep(0)
    slow.gate.set()
    await asyncio.gather(task, reload)
    await hass.async_block_till_done()
    state = hass.states.get(CLIMATE)
    assert (state.state, state.attributes["temperature"]) == ("cool", 20)


async def test_should_remember_settings_when_action_is_cancelled(
    hass: HomeAssistant, slow: SlowEmitter
) -> None:
    """A restarted script cancels its action, but the frame still goes out."""
    task = asyncio.create_task(
        call_climate(hass, "set_temperature", temperature=20, hvac_mode="cool")
    )
    await until(lambda: slow.running)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    # A command that follows must still wait for the one that is on its way.
    following = hass.async_create_task(call_climate(hass, "set_fan_mode", fan_mode="2"))
    for _ in range(20):
        await asyncio.sleep(0)
    assert len(slow.started) == 1
    slow.gate.set()
    await following
    state = hass.states.get(CLIMATE)
    assert (state.state, state.attributes["temperature"]) == ("cool", 20)
    assert slow.started[-1].state.fan is MitsubishiFanSpeed.LEVEL_2
    assert slow.most_running == 1


async def test_should_drop_waiting_command_when_cancelled(
    hass: HomeAssistant, slow: SlowEmitter
) -> None:
    """A cancelled command that has not started is never sent."""
    first = hass.async_create_task(
        call_climate(hass, "set_hvac_mode", hvac_mode="cool")
    )
    await until(lambda: slow.running)
    vane = {"entity_id": "select.mitsubishi_ac_horizontal_vane", "option": "left"}
    waiting = asyncio.create_task(
        hass.services.async_call("select", "select_option", vane, blocking=True)
    )
    for _ in range(20):
        await asyncio.sleep(0)
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    slow.gate.set()
    await first
    await call_climate(hass, "set_fan_mode", fan_mode="1")
    assert [c.horizontal_position for c in slow.started] == [3, 3]


async def test_should_ignore_echo_that_follows_a_slow_send(
    hass: HomeAssistant,
    slow: SlowEmitter,
    mock_infrared_receiver_entity: MockInfraredReceiverEntity,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The time to wait for the echo starts when the send ends."""
    task = hass.async_create_task(call_climate(hass, "set_hvac_mode", hvac_mode="cool"))
    await until(lambda: slow.running)
    start = hass.loop.time()
    monkeypatch.setattr(hass.loop, "time", lambda: start + 8)
    hear(mock_infrared_receiver_entity, slow.started[0])
    slow.gate.set()
    await task
    monkeypatch.setattr(hass.loop, "time", lambda: start + 12)
    hear(mock_infrared_receiver_entity, slow.started[0])
    assert hass.states.get(HANDSET_SENSOR).state == "unknown"


async def test_should_refuse_command_that_arrives_while_unloading(
    hass: HomeAssistant, slow: SlowEmitter, entry: MockConfigEntry
) -> None:
    """Sending it would change the unit without anything remembering it."""
    first = hass.async_create_task(
        call_climate(hass, "set_temperature", temperature=20, hvac_mode="cool")
    )
    await until(lambda: slow.running)
    reload = hass.async_create_task(hass.config_entries.async_reload(entry.entry_id))
    for _ in range(20):
        await asyncio.sleep(0)
    vane = {"entity_id": "select.mitsubishi_ac_horizontal_vane", "option": "left"}
    late = hass.async_create_task(
        hass.services.async_call("select", "select_option", vane, blocking=True)
    )
    for _ in range(20):
        await asyncio.sleep(0)
    slow.gate.set()
    await asyncio.gather(first, reload)
    with pytest.raises(HomeAssistantError) as error:
        await late
    assert error.value.translation_key == "reloading"
    await hass.async_block_till_done()
    assert len(slow.started) == 1
    state = hass.states.get(CLIMATE)
    assert (state.state, state.attributes["temperature"]) == ("cool", 20)
    await call_climate(hass, "set_fan_mode", fan_mode="1")
    assert len(slow.started) == 2


async def test_should_remember_settings_when_renamed_during_a_send(
    hass: HomeAssistant, slow: SlowEmitter
) -> None:
    """Renaming restores the saved settings, which is not a handset press."""
    slow.gate.set()
    await call_climate(hass, "set_temperature", temperature=25, hvac_mode="heat")
    slow.gate.clear()
    task = hass.async_create_task(
        call_climate(hass, "set_temperature", temperature=20, hvac_mode="cool")
    )
    await until(lambda: slow.running)
    er.async_get(hass).async_update_entity(CLIMATE, new_entity_id="climate.lounge")
    for _ in range(50):
        await asyncio.sleep(0)
    slow.gate.set()
    await task
    await hass.async_block_till_done()
    state = hass.states.get("climate.lounge")
    assert (state.state, state.attributes["temperature"]) == ("cool", 20)


async def test_should_log_failure_when_action_was_cancelled(
    hass: HomeAssistant,
    setup_with_receiver: MockInfraredEmitterEntity,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Nobody waits for the error any more, so it goes to the log."""
    gate = asyncio.Event()
    started = asyncio.Event()

    async def fail(command: object) -> None:
        started.set()
        await gate.wait()
        raise HomeAssistantError("RM4 mini offline")

    monkeypatch.setattr(setup_with_receiver, "async_send_command", fail)
    task = asyncio.create_task(call_climate(hass, "set_hvac_mode", hvac_mode="cool"))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    gate.set()
    await hass.async_block_till_done()
    assert "RM4 mini offline" in caplog.text
    assert "never retrieved" not in caplog.text
    assert hass.states.get(CLIMATE).state == "off"


async def test_should_follow_handset_after_a_failed_send(
    hass: HomeAssistant,
    setup_with_receiver: MockInfraredEmitterEntity,
    mock_infrared_receiver_entity: MockInfraredReceiverEntity,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A frame that failed must not be ignored for good."""
    failed: list[MitsubishiCommand] = []

    async def fail(command: MitsubishiCommand) -> None:
        failed.append(command)
        raise HomeAssistantError("offline")

    monkeypatch.setattr(setup_with_receiver, "async_send_command", fail)
    with pytest.raises(HomeAssistantError, match="offline"):
        await call_climate(hass, "set_hvac_mode", hvac_mode="cool")
    later = hass.loop.time() + 60
    monkeypatch.setattr(hass.loop, "time", lambda: later)
    hear(mock_infrared_receiver_entity, failed[0])
    assert hass.states.get(CLIMATE).state == "cool"
