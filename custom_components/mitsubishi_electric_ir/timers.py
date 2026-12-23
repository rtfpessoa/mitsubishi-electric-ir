"""The timers inside the air conditioner, and what is known here about them."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any, Self

from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.util import dt as dt_util

from .ac_state import STEPS_PER_DAY

STEP_MINUTES = 10
MAX_MINUTES = 12 * 60
STEP = timedelta(minutes=STEP_MINUTES)
STEPS_PER_HOUR = timedelta(hours=1) // STEP
MAX_HOURS = MAX_MINUTES / 60
# A frame holds a time of day, so a whole day ahead would mean now.
MAX_STEPS = STEPS_PER_DAY - 1


@dataclass(frozen=True, kw_only=True)
class Switches:
    """When the unit turns itself off and back on, or None for never."""

    off: datetime | None = None
    on: datetime | None = None

    def steps_from(self, now: datetime) -> tuple[int, int]:
        """Return both in steps from now, 0 for never. On comes after off."""
        off, on = _steps(self.off, now), _steps(self.on, now)
        if on:
            on = min(max(on, off + 1), MAX_STEPS)
        return off, on

    def settled(self, now: datetime) -> tuple[Self, bool | None]:
        """Drop what should have happened by now, and return the power it leads to.

        A frame can only ask for another whole step, so without this a command
        every few minutes would postpone a switch without end.
        """
        if self.on is not None and self.on <= now:
            return replace(self, off=None, on=None), True
        if self.off is not None and self.off <= now:
            return replace(self, off=None), False
        return self, None

    def as_dict(self) -> dict[str, str | None]:
        """Return the times to save."""
        return {
            "off": self.off.isoformat() if self.off else None,
            "on": self.on.isoformat() if self.on else None,
        }

    @classmethod
    def from_dict(cls, saved: Any) -> Self | None:
        """Return saved times, or None when they are not valid.

        The clock was wrong when they are more than a day ahead.
        """
        latest = dt_util.utcnow() + timedelta(days=1)
        match saved:
            case {"off": str() | None as off, "on": str() | None as on}:
                times = {
                    name: dt_util.parse_datetime(value)
                    for name, value in (("off", off), ("on", on))
                    if value is not None
                }
                if all(t and t.tzinfo and t <= latest for t in times.values()):
                    return cls(**times)
        return None


def _steps(time: datetime | None, now: datetime) -> int:
    """Return a time in steps from now. The unit cannot wait for less than one."""
    if time is None:
        return 0
    return min(max(1, round((time - now) / STEP)), MAX_STEPS)


def _after(start: datetime, steps: int) -> datetime | None:
    """Return the time some steps after the start, where 0 means never."""
    return start + steps * STEP if steps else None


class Timers:
    """Knows what to tell the unit, and follows what it then does alone.

    The unit counts in steps of ten minutes. `wanted` holds the exact times, and
    `expected` the ones that the last frame rounded them to. Every frame starts
    from the exact times again, so the errors do not add up.
    """

    def __init__(self, hass: HomeAssistant, switched: Callable[[bool], None]) -> None:
        """Start with both timers set to never."""
        self._hass = hass
        self._switched = switched
        # The settings in steps, by the power that they lead to.
        self.after: dict[bool, int] = {False: 0, True: 0}
        self.wanted = Switches()
        self.expected = Switches()
        self._alarm: CALLBACK_TYPE | None = None

    def as_dict(self) -> dict[str, Any]:
        """Return what has to survive a restart."""
        return {
            "off_after": self.after[False] / STEPS_PER_HOUR,
            "on_after": self.after[True] / STEPS_PER_HOUR,
            "wanted": self.wanted.as_dict(),
            "expected": self.expected.as_dict(),
        }

    @callback
    def async_restore(self, saved: Any) -> None:
        """Take over what was saved, unless it is not valid."""
        match saved:
            case {
                "off_after": int(off_after) | float(off_after),
                "on_after": int(on_after) | float(on_after),
            } if 0 <= off_after <= MAX_HOURS and 0 <= on_after <= MAX_HOURS:
                self.after = {
                    False: round(off_after * STEPS_PER_HOUR),
                    True: round(on_after * STEPS_PER_HOUR),
                }
            case _:
                return
        wanted = Switches.from_dict(saved.get("wanted"))
        expected = Switches.from_dict(saved.get("expected"))
        if (
            wanted
            and expected
            and (wanted.off is None) == (expected.off is None)
            and (wanted.on is None) == (expected.on is None)
        ):
            self.wanted, self.expected = wanted, expected

    def new_run(self, after: dict[bool, int]) -> Switches:
        """Return the times for a unit that starts to count now."""
        off = _after(dt_util.utcnow(), after[False])
        return Switches(off=off, on=off and _after(off, after[True]))

    def with_setting(
        self, after: dict[bool, int], *, power: bool, is_on: bool
    ) -> Switches:
        """Return the times once the setting for this power has changed."""
        if not power:
            return self.new_run(after) if is_on else self.wanted
        if self.wanted.off is not None:
            return replace(self.wanted, on=_after(self.wanted.off, after[True]))
        if self.wanted.on is not None:
            return Switches(on=_after(dt_util.utcnow(), after[True]))
        return self.wanted

    @callback
    def async_set(self, wanted: Switches, sent: datetime) -> None:
        """Expect what a frame has told the unit, counting from when it was sent."""
        off_in, on_in = wanted.steps_from(sent)
        self.wanted = wanted
        self.expected = Switches(off=_after(sent, off_in), on=_after(sent, on_in))
        self.async_follow()

    @callback
    def async_clear(self) -> None:
        """Expect nothing, as after a frame without timers."""
        self.wanted = self.expected = Switches()
        self.async_stop()

    @callback
    def async_stop(self) -> None:
        """Stop following the unit."""
        if self._alarm is not None:
            self._alarm()
            self._alarm = None

    @callback
    def async_follow(self, _: datetime | None = None) -> None:
        """Report the switches whose time has come, and wait for the next one."""
        self.async_stop()
        now = dt_util.utcnow()
        if (off := self.expected.off) is not None and off <= now:
            self.wanted = replace(self.wanted, off=None)
            self.expected = replace(self.expected, off=None)
            self._switched(False)
        if (on := self.expected.on) is not None and on <= now:
            self.wanted = self.expected = Switches()
            self._switched(True)
        if (due := self.expected.off or self.expected.on) is not None:
            self._alarm = async_track_point_in_utc_time(
                self._hass, HassJob(self.async_follow, "AC timer"), due
            )
