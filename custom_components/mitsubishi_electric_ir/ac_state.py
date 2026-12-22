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
# Powerful is missing because the unit ends it by itself.
PROGRAMS = (
    MitsubishiPreset.NONE,
    MitsubishiPreset.ECONO_COOL,
    MitsubishiPreset.NIGHT,
)

_MODES_WITHOUT_TARGET = (HVACMode.DRY, HVACMode.FAN_ONLY)
_MODE_NAMES: dict[MitsubishiMode | None, HVACMode] = {v: k for k, v in MODES.items()}
_FAN_NAMES: dict[MitsubishiFanSpeed | None, str] = {v: k for k, v in FANS.items()}
_VANE_NAMES = {v: k for k, v in VANES.items()}
_WIDE_VANE_NAMES = {v: k for k, v in WIDE_VANES.items()}


class HandsetCommand(MitsubishiCommand):
    """A frame that follows captured handsets where the library does not.

    They pause for less time between the two copies, and they clear the low half
    of byte 8 in fan-only mode.
    """

    REPEAT_GAP = 12_800

    def __init__(self, *, mode: MitsubishiMode, **settings: Any) -> None:
        """Build the frame."""
        super().__init__(mode=mode, **settings)
        if mode is MitsubishiMode.FAN_ONLY:
            body = bytes([*self.data[:8], self.data[8] & 0xF0, *self.data[9:-1]])
            self.data = bytes([*body, self.checksum(body)])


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
    program: MitsubishiPreset = MitsubishiPreset.NONE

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
                "program": str(program),
            } if (
                mode in MODES
                and MIN_TEMP <= temperature <= MAX_TEMP
                and fan in FANS
                and vane in VANES
                and wide_vane in WIDE_VANES
                and program in PROGRAMS
            ):
                return cls(
                    power=power,
                    mode=HVACMode(mode),
                    temperature=temperature,
                    fan=fan,
                    vane=vane,
                    wide_vane=wide_vane,
                    program=MitsubishiPreset(program),
                )
        return None

    def changed(self, **changes: Any) -> Self:
        """Return the settings after a change, ending a program that rules it out."""
        if changes.get("program") is MitsubishiPreset.ECONO_COOL:
            changes["mode"] = HVACMode.COOL
        elif "program" not in changes and self._ends_program(changes):
            changes["program"] = MitsubishiPreset.NONE
        return replace(self, **changes)

    def _ends_program(self, changes: dict[str, Any]) -> bool:
        """Return whether the running program cannot carry these changes."""
        match self.program:
            case MitsubishiPreset.ECONO_COOL:
                return "mode" in changes and changes["mode"] is not HVACMode.COOL
            case MitsubishiPreset.NIGHT:
                return "fan" in changes or "vane" in changes
        return False

    def heard(self, command: MitsubishiCommand) -> Self:
        """Return the settings after the handset sent a frame.

        Settings the frame does not carry keep their last value.
        """
        frame = command.state
        state = replace(
            self,
            power=bool(frame.power),
            mode=_MODE_NAMES[frame.mode],
            wide_vane=_WIDE_VANE_NAMES.get(command.horizontal_position, self.wide_vane),
            program=(
                command.preset if command.preset in PROGRAMS else MitsubishiPreset.NONE
            ),
        )
        if frame.temperature is not None and state.mode not in _MODES_WITHOUT_TARGET:
            state = replace(state, temperature=min(frame.temperature, MAX_TEMP))
        if state.program is MitsubishiPreset.NIGHT:
            return state
        return replace(
            state,
            fan=_FAN_NAMES[frame.fan],
            vane=_VANE_NAMES.get(command.vertical_position, self.vane),
        )

    def to_command(self, *, powerful: bool = False) -> MitsubishiCommand:
        """Return the frame that carries these settings."""
        has_target = self.mode not in _MODES_WITHOUT_TARGET
        return HandsetCommand(
            power=self.power,
            mode=MODES[self.mode],
            temperature=self.temperature if has_target else FILLER_TEMP,
            fan=FANS[self.fan],
            swing_v=self.vane == SWING,
            vertical_position=VANES[self.vane],
            swing_h=self.wide_vane == SWING,
            horizontal_position=WIDE_VANES[self.wide_vane],
            preset=MitsubishiPreset.POWERFUL if powerful else self.program,
        )
