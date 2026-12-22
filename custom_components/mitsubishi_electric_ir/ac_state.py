"""The settings that every Mitsubishi Electric infrared frame carries."""

from dataclasses import asdict, dataclass
from typing import Any, Self, override

from homeassistant.components.climate import HVACMode
from homeassistant.helpers.restore_state import ExtraStoredData
from infrared_protocols.commands.mitsubishi import (
    MitsubishiCommand,
    MitsubishiFanSpeed,
    MitsubishiMode,
)

MIN_TEMP = 16
MAX_TEMP = 31
SWING = "swing"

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
# From the highest position to the lowest. Swing uses a flag, not a position.
VANES = {"auto": 0, "1": 1, "2": 2, "3": 3, "4": 4, "5": 5, SWING: 0}


class HandsetCommand(MitsubishiCommand):
    """A frame with the pause that the captured handset leaves between copies."""

    REPEAT_GAP = 12_800


@dataclass(frozen=True, kw_only=True)
class AcState(ExtraStoredData):
    """Settings the air conditioner is assumed to have.

    A frame always carries every setting, so changing one resends the others.
    """

    power: bool = False
    mode: HVACMode = HVACMode.COOL
    temperature: int = 22
    fan: str = "auto"
    vane: str = "auto"

    @override
    def as_dict(self) -> dict[str, Any]:
        """Return the settings to save for the next restart."""
        return asdict(self)

    @classmethod
    def from_dict(cls, saved: dict[str, Any]) -> Self | None:
        """Return saved settings, or None when any of them is not valid."""
        match saved:
            case {
                "power": bool(power),
                "mode": str(mode),
                "temperature": int(temperature),
                "fan": str(fan),
                "vane": str(vane),
            } if (
                mode in MODES
                and MIN_TEMP <= temperature <= MAX_TEMP
                and fan in FANS
                and vane in VANES
            ):
                return cls(
                    power=power,
                    mode=HVACMode(mode),
                    temperature=temperature,
                    fan=fan,
                    vane=vane,
                )
        return None

    def to_command(self) -> MitsubishiCommand:
        """Return the frame that carries these settings."""
        return HandsetCommand(
            power=self.power,
            mode=MODES[self.mode],
            temperature=self.temperature,
            fan=FANS[self.fan],
            swing_v=self.vane == SWING,
            vertical_position=VANES[self.vane],
        )
