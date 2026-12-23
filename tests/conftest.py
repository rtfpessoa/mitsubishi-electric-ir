"""Fixtures for the Mitsubishi Electric IR tests."""

import asyncio
import base64
import math
from collections.abc import Callable
from typing import Any

import pytest
from homeassistant.components.infrared import InfraredReceivedSignal
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from infrared_protocols.commands.mitsubishi import MitsubishiCommand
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
    CONF_RECEIVER,
    DOMAIN,
)

CLIMATE = "climate.mitsubishi_ac"
COMMAND_SENSOR = "sensor.mitsubishi_ac_last_command"
HANDSET_SENSOR = "sensor.mitsubishi_ac_last_handset_signal"

# Captured from the owner's handset set to: on, cool, 22 C, fan auto.
HANDSET_CODE = "JgBMAm05DisNKg4ODg4NEA0qDRANDg4rDSoNEA0qDRANDg4rDSsNDw0rDSoODw0PDSsNDw0PDioNDw4ODQ8NDw4ODQ8NDw4ODRANDg4ODRANDg4ODRANDg4ODRANDg4PDSoODw0PDQ4ODw0PDSsNKg4PDQ8NDw0PDSsNKg4PDQ8NDg4PDQ8NDg4rDSsNDw0rDSsODg0PDQ8ODg0PDQ8ODg0PDQ8OKw0ODg4NEA0ODg4NEA0ODg8MEA0ODg8NDw0ODg8NDw0ODg8NDw0PDg4NDw0PDg4NEAwPDg4NDw0PDg4NDw0PDg4NEA0ODg4NEA0ODg4NEA0ODRANDg4ODRANDg4ODRANDg4ODRANDg4PDBANDg4PDQ8NKw0PDQ4OKw0PDQ8NDw0PDQABo205DSsNKw0PDQ4ODw0rDg4NDw0rDSsODg0rDg4NDw0rDSsODg0rDisNDg4ODSsODg0QDSsNDw0ODg8NDw0ODg8NDw0ODg8NDw0PDQ8NDw0PDg4NDw0PDg4NDw0PDioNDw4ODRANDg4ODSsNLA0ODQ8NDw4ODSsOKw0ODg4NEA0ODg4NEA0rDCsODw0qDisNDg4PDQ8NDw0PDQ8NDw0PDQ8NKw0PDQ8ODg0PDQ8ODg0QDA8ODg0QDQ4ODg0QDQ4ODg0QDQ4ODwwQDQ4ODw0PDQ4ODw0PDQ4ODw0PDQ4ODw0PDQ8NDw0PDQ8NDwwQDQ8NDw0ODg8NDw0PDQ8NDw0PDQ8NDw0PDQ8NDw0PDg4NEAwPDQ8MLA0PDRAMKw0QDQ4ODgwRDAANBQ=="
TICK_US = 1_000_000 / 32768


@pytest.fixture(autouse=True)
def _enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Let Home Assistant load integrations from custom_components."""


@pytest.fixture(autouse=True)
def _keep_storage_in_memory(hass_storage: dict[str, Any]) -> None:
    """Keep the settings file away from the disk."""


def unpack(packet: bytes) -> list[int]:
    """Return a Broadlink packet as signed microsecond timings."""
    end = 4 + int.from_bytes(packet[2:4], "little")
    timings: list[int] = []
    i = 4
    while i < end:
        ticks = packet[i]
        if ticks == 0:
            ticks = int.from_bytes(packet[i + 1 : i + 3], "big")
            i += 2
        i += 1
        sign = -1 if len(timings) % 2 else 1
        timings.append(sign * round(ticks * TICK_US))
    return timings


@pytest.fixture
def handset_timings() -> list[int]:
    """Return the captured handset code as signed microsecond timings."""
    return unpack(base64.b64decode(HANDSET_CODE))


@pytest.fixture
def entry() -> MockConfigEntry:
    """Return a config entry that uses the mock emitter."""
    return MockConfigEntry(
        domain=DOMAIN, title="Mitsubishi AC", data={CONF_EMITTER: EMITTER_ENTITY_ID}
    )


async def call_climate(hass: HomeAssistant, action: str, **data: Any) -> None:
    """Call a climate action on the AC."""
    await hass.services.async_call(
        "climate", action, {"entity_id": CLIMATE, **data}, blocking=True
    )


def sent(emitter: MockInfraredEmitterEntity) -> list[MitsubishiCommand]:
    """Return the frames sent so far."""
    commands = emitter.send_command_calls
    assert all(isinstance(command, MitsubishiCommand) for command in commands)
    return list(commands)


async def set_up(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Set up the integration."""
    if hass.config_entries.async_get_entry(entry.entry_id) is None:
        entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


@pytest.fixture
async def setup_defaults(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    mock_infrared_emitter_entity: MockInfraredEmitterEntity,
) -> MockInfraredEmitterEntity:
    """Set up as a new owner gets it and return the recording emitter."""
    await set_up(hass, entry)
    return mock_infrared_emitter_entity


@pytest.fixture
async def setup(
    entity_registry_enabled_by_default: None, setup_defaults: MockInfraredEmitterEntity
) -> MockInfraredEmitterEntity:
    """Set up with the model-dependent controls enabled."""
    return setup_defaults


@pytest.fixture
async def setup_with_receiver(
    hass: HomeAssistant,
    entity_registry_enabled_by_default: None,
    entry: MockConfigEntry,
    mock_infrared_emitter_entity: MockInfraredEmitterEntity,
    mock_infrared_receiver_entity: MockInfraredReceiverEntity,
) -> MockInfraredEmitterEntity:
    """Set up with a receiver and return the recording emitter."""
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_RECEIVER: RECEIVER_ENTITY_ID}
    )
    await set_up(hass, entry)
    return mock_infrared_emitter_entity


class SlowEmitter:
    """Holds every send until released, like a Broadlink on bad Wi-Fi."""

    def __init__(self) -> None:
        """Start blocked."""
        self.started: list[MitsubishiCommand] = []
        self.running = 0
        self.most_running = 0
        self.gate = asyncio.Event()
        self.fails_from = math.inf

    async def send(self, command: MitsubishiCommand) -> None:
        """Wait for the gate."""
        self.started.append(command)
        self.running += 1
        self.most_running = max(self.most_running, self.running)
        await self.gate.wait()
        self.running -= 1
        if len(self.started) > self.fails_from:
            raise HomeAssistantError("RM4 mini offline")


@pytest.fixture
def slow(
    setup_with_receiver: MockInfraredEmitterEntity, monkeypatch: pytest.MonkeyPatch
) -> SlowEmitter:
    """Make the emitter slow."""
    emitter = SlowEmitter()
    monkeypatch.setattr(setup_with_receiver, "async_send_command", emitter.send)
    return emitter


async def until(condition: Callable[[], object]) -> None:
    """Let the loop run until the condition holds. The clock may be frozen."""
    for _ in range(10_000):
        if condition():
            return
        await asyncio.sleep(0)
    pytest.fail("The condition never held")


def hear(receiver: MockInfraredReceiverEntity, command: MitsubishiCommand) -> None:
    """Make the receiver hear a frame."""
    receiver._handle_received_signal(
        InfraredReceivedSignal(timings=command.get_raw_timings())
    )
