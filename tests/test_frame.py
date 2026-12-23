"""Tests for the timers inside a frame."""

import pytest
from homeassistant.components.climate import HVACMode

from custom_components.mitsubishi_electric_ir.ac_state import AcState

COOL_22 = AcState(power=True, mode=HVACMode.COOL, temperature=22)


def test_should_match_frame_that_the_unit_obeyed() -> None:
    """The owner's unit turned off after 10 minutes and on 10 minutes later."""
    command = COOL_22.to_command(off_in=1, on_in=2)
    assert command.data.hex() == "23cb260100201806364000010207000000d3"


@pytest.mark.parametrize(
    ("off_in", "on_in", "expected"),
    [
        (0, 0, "00000000"),
        (6, 0, "00060003"),
        (0, 6, "00000605"),
        (72, 143, "00488f07"),
    ],
)
def test_should_say_which_timers_are_set(
    off_in: int, on_in: int, expected: str
) -> None:
    """The clock stays 0, so the unit counts from the moment it hears the frame."""
    command = COOL_22.to_command(off_in=off_in, on_in=on_in)
    assert command.data[10:14].hex() == expected


def test_should_carry_timers_together_with_powerful() -> None:
    """Powerful must not clear them."""
    command = COOL_22.to_command(powerful=True, off_in=3, on_in=4)
    assert command.data[10:14].hex() == "00030407"


@pytest.mark.parametrize(
    ("power", "timer", "expected"),
    [
        (True, {"off_in": 6}, "23cb260100201808364000060003200000f4"),
        (False, {"on_in": 6}, "23cb260100201808364000000605200000f6"),
    ],
)
def test_should_match_timers_of_the_handset(
    power: bool, timer: dict[str, int], expected: str
) -> None:
    """Captured from the owner's handset, set to one hour each."""
    state = AcState(power=power, temperature=24, econo_cool=True)
    assert state.to_command(**timer).data.hex() == expected
