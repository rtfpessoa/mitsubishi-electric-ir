"""Fixtures for the Mitsubishi Electric IR tests."""

import base64

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.infrared import EMITTER_ENTITY_ID
from pytest_homeassistant.components.infrared.common import MockInfraredEmitterEntity

from custom_components.mitsubishi_electric_ir.const import CONF_EMITTER, DOMAIN

# Captured from the owner's handset set to: on, cool, 22 C, fan auto.
HANDSET_CODE = "JgBMAm05DisNKg4ODg4NEA0qDRANDg4rDSoNEA0qDRANDg4rDSsNDw0rDSoODw0PDSsNDw0PDioNDw4ODQ8NDw4ODQ8NDw4ODRANDg4ODRANDg4ODRANDg4ODRANDg4PDSoODw0PDQ4ODw0PDSsNKg4PDQ8NDw0PDSsNKg4PDQ8NDg4PDQ8NDg4rDSsNDw0rDSsODg0PDQ8ODg0PDQ8ODg0PDQ8OKw0ODg4NEA0ODg4NEA0ODg8MEA0ODg8NDw0ODg8NDw0ODg8NDw0PDg4NDw0PDg4NEAwPDg4NDw0PDg4NDw0PDg4NEA0ODg4NEA0ODg4NEA0ODRANDg4ODRANDg4ODRANDg4ODRANDg4PDBANDg4PDQ8NKw0PDQ4OKw0PDQ8NDw0PDQABo205DSsNKw0PDQ4ODw0rDg4NDw0rDSsODg0rDg4NDw0rDSsODg0rDisNDg4ODSsODg0QDSsNDw0ODg8NDw0ODg8NDw0ODg8NDw0PDQ8NDw0PDg4NDw0PDg4NDw0PDioNDw4ODRANDg4ODSsNLA0ODQ8NDw4ODSsOKw0ODg4NEA0ODg4NEA0rDCsODw0qDisNDg4PDQ8NDw0PDQ8NDw0PDQ8NKw0PDQ8ODg0PDQ8ODg0QDA8ODg0QDQ4ODg0QDQ4ODg0QDQ4ODwwQDQ4ODw0PDQ4ODw0PDQ4ODw0PDQ4ODw0PDQ8NDw0PDQ8NDwwQDQ8NDw0ODg8NDw0PDQ8NDw0PDQ8NDw0PDQ8NDw0PDg4NEAwPDQ8MLA0PDRAMKw0QDQ4ODgwRDAANBQ=="
TICK_US = 1_000_000 / 32768


@pytest.fixture(autouse=True)
def _enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Let Home Assistant load integrations from custom_components."""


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


@pytest.fixture
async def setup(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    mock_infrared_emitter_entity: MockInfraredEmitterEntity,
) -> MockInfraredEmitterEntity:
    """Set up the integration and return the emitter that records commands."""
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return mock_infrared_emitter_entity
