"""The settings that every Mitsubishi Electric infrared frame carries."""

from dataclasses import asdict, dataclass, replace
from typing import Any, Self, override

from homeassistant.components.climate import HVACMode
from homeassistant.helpers.restore_state import ExtraStoredData
from infrared_protocols.commands.mitsubishi import (
    MitsubishiCommand,
    MitsubishiFanSpeed,
    MitsubishiMode,
    MitsubishiPreset,
)

MIN_TEMP = 16
MAX_TEMP = 31
SWING = "swing"
# Longer than any pause inside a frame, shorter than the one between its copies.
COPY_GAP_US = 5_000
# Handsets fill this in for the modes that have no target temperature.
FILLER_TEMP = 24

MODES = {
    HVACMode.HEAT_COOL: MitsubishiMode.AUTO,
    HVACMode.COOL: MitsubishiMode.COOL,
    HVACMode.HEAT: MitsubishiMode.HEAT,
    HVACMode.DRY: MitsubishiMode.DRY,
    HVACMode.FAN_ONLY: MitsubishiMode.FAN_ONLY,
}
FANS = {
    "auto": MitsubishiFanSpeed.AUTO,
    "quiet": MitsubishiFanSpeed.QUIET,
    "1": MitsubishiFanSpeed.LEVEL_1,
    "2": MitsubishiFanSpeed.LEVEL_2,
    "3": MitsubishiFanSpeed.LEVEL_3,
    "4": MitsubishiFanSpeed.LEVEL_4,
}
# From the highest position to the lowest.
VANES = {"auto": 0, "1": 1, "2": 2, "3": 3, "4": 4, "5": 5, SWING: 7}
WIDE_VANES = {
    "left": 1,
    "center_left": 2,
    "center": 3,
    "center_right": 4,
    "right": 5,
    "split": 8,
    SWING: 12,
}
# Byte 14 has one bit per program, so both can run at once.
ECONO_COOL_BIT = 0x20
NIGHT_MODE_BIT = 0x40
# The part of byte 9 that makes the unit beep.
BEEP_BITS = 0xC0
# Bytes 10 to 12 hold the time now, of the off timer and of the on timer, in steps
# of ten minutes since midnight. Without the time now, the timers count from now.
STEPS_PER_DAY = 144
OFF_BYTE, ON_BYTE, TIMER_BYTE = 11, 12, 13
ANY_TIMER_BIT, OFF_TIMER_BIT, ON_TIMER_BIT = 1, 2, 4

_MODES_WITHOUT_TARGET = (HVACMode.DRY, HVACMode.FAN_ONLY)
_MODE_NAMES: dict[MitsubishiMode | None, HVACMode] = {v: k for k, v in MODES.items()}
_FAN_NAMES: dict[MitsubishiFanSpeed | None, str] = {v: k for k, v in FANS.items()}
_VANE_NAMES = {v: k for k, v in VANES.items()}
_WIDE_VANE_NAMES = {v: k for k, v in WIDE_VANES.items()}


class HandsetCommand(MitsubishiCommand):
    """A frame that follows captured handsets where the library does not.

    They pause for less time between the two copies, clear the low half of byte 8
    in fan-only mode, and start Econo cool and Night mode with other bits. The
    library does not know the timers.
    """

    REPEAT_GAP = 12_800

    def __init__(
        self,
        *,
        mode: MitsubishiMode,
        econo_cool: bool,
        night_mode: bool,
        off_in: int,
        on_in: int,
        **settings: Any,
    ) -> None:
        """Build the frame."""
        super().__init__(mode=mode, **settings)
        body = bytearray(self.data[:-1])
        if mode is MitsubishiMode.FAN_ONLY:
            body[8] &= 0xF0
        if econo_cool:
            body[14] |= ECONO_COOL_BIT
        if night_mode:
            body[14] |= NIGHT_MODE_BIT
            body[9] &= ~BEEP_BITS
        if off_in:
            body[OFF_BYTE] = off_in
            body[TIMER_BYTE] |= ANY_TIMER_BIT | OFF_TIMER_BIT
        if on_in:
            body[ON_BYTE] = on_in
            body[TIMER_BYTE] |= ANY_TIMER_BIT | ON_TIMER_BIT
        self.data = bytes([*body, self.checksum(bytes(body))])


def decode(timings: list[int]) -> MitsubishiCommand | None:
    """Return the first intact frame in a received signal, if there is one."""
    copy: list[int] = []
    for timing in (*timings, -COPY_GAP_US):
        if timing > -COPY_GAP_US:
            copy.append(timing)
            continue
        if (command := MitsubishiCommand.from_raw_timings(copy)) is not None:
            return command
        copy = []
    return None


@dataclass(frozen=True, kw_only=True)
class AcState(ExtraStoredData):
    """Settings the air conditioner is assumed to have.

    A frame always carries every setting, so changing one resends the others.
    """

    power: bool = False
    mode: HVACMode = HVACMode.COOL
    temperature: float = 22
    fan: str = "auto"
    vane: str = "auto"
    wide_vane: str = "center"
    econo_cool: bool = False
    night_mode: bool = False

    @override
    def as_dict(self) -> dict[str, Any]:
        """Return the settings to save for the next restart."""
        return asdict(self)

    @classmethod
    def from_dict(cls, saved: dict[str, Any]) -> Self | None:
        """Return saved settings, or None when any of them is not valid.

        Settings that an older version did not save get their default.
        """
        match asdict(cls()) | saved:
            case {
                "power": bool(power),
                "mode": str(mode),
                "temperature": int(temperature) | float(temperature),
                "fan": str(fan),
                "vane": str(vane),
                "wide_vane": str(wide_vane),
                "econo_cool": bool(econo_cool),
                "night_mode": bool(night_mode),
            } if (
                mode in MODES
                and MIN_TEMP <= temperature <= MAX_TEMP
                and fan in FANS
                and vane in VANES
                and wide_vane in WIDE_VANES
            ):
                return cls(
                    power=power,
                    mode=HVACMode(mode),
                    temperature=temperature,
                    fan=fan,
                    vane=vane,
                    wide_vane=wide_vane,
                    econo_cool=econo_cool,
                    night_mode=night_mode,
                )
        return None

    def changed(self, **changes: Any) -> Self:
        """Return the settings after a change.

        Econo cool only runs in cool mode and moves the vane itself, so another
        mode or a vane position ends it.
        """
        if changes.get("econo_cool"):
            changes["mode"] = HVACMode.COOL
        elif "vane" in changes or changes.get("mode", self.mode) != HVACMode.COOL:
            changes["econo_cool"] = False
        return replace(self, **changes)

    def heard(self, command: MitsubishiCommand) -> Self:
        """Return the settings after the handset sent a frame.

        Settings the frame does not carry keep their last value.
        """
        frame = command.state
        waits = (
            command.data[TIMER_BYTE] & (OFF_TIMER_BIT | ON_TIMER_BIT) == ON_TIMER_BIT
        )
        state = replace(
            self,
            power=bool(frame.power) and not waits,
            mode=_MODE_NAMES[frame.mode],
            fan=_FAN_NAMES[frame.fan],
            vane=_VANE_NAMES.get(command.vertical_position, self.vane),
            wide_vane=_WIDE_VANE_NAMES.get(command.horizontal_position, self.wide_vane),
            econo_cool=bool(command.data[14] & ECONO_COOL_BIT),
            night_mode=bool(command.data[14] & NIGHT_MODE_BIT),
        )
        if frame.temperature is not None and state.mode not in _MODES_WITHOUT_TARGET:
            state = replace(state, temperature=min(frame.temperature, MAX_TEMP))
        return state

    def to_command(
        self, *, powerful: bool = False, off_in: int = 0, on_in: int = 0
    ) -> MitsubishiCommand:
        """Return the frame with these settings, and timers in steps from now.

        A frame that makes the unit wait for its on timer has the power on. With
        the power off, the unit ignores the timer and stays off.
        """
        has_target = self.mode not in _MODES_WITHOUT_TARGET
        return HandsetCommand(
            power=self.power or on_in > 0,
            mode=MODES[self.mode],
            temperature=self.temperature if has_target else FILLER_TEMP,
            fan=FANS[self.fan],
            swing_v=self.vane == SWING,
            vertical_position=VANES[self.vane],
            swing_h=self.wide_vane == SWING,
            horizontal_position=WIDE_VANES[self.wide_vane],
            preset=MitsubishiPreset.POWERFUL if powerful else MitsubishiPreset.NONE,
            econo_cool=self.econo_cool,
            night_mode=self.night_mode,
            off_in=off_in,
            on_in=on_in,
        )
