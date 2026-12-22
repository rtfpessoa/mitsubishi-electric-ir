"""Timers that turn the air conditioner off after a while and back on later."""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Any

from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HassJob,
    HomeAssistant,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import (
    async_track_point_in_utc_time,
    async_track_state_change_event,
)
from homeassistant.util import dt as dt_util

if TYPE_CHECKING:
    from .device import AirConditioner

_LOGGER = logging.getLogger(__name__)

MAX_HOURS = 12
RETRY = timedelta(minutes=1)
# Nobody expects the unit to start much later than planned.
LATEST_START = timedelta(minutes=10)


@dataclass(frozen=True, eq=False)
class Switch:
    """A planned switch. Two plans are never the same one."""

    power: bool
    at: datetime


class Timers:
    """Decides when to switch the air conditioner without being asked.

    At most one switch is planned: off while the unit is on, or back on after a
    timer turned it off.
    """

    def __init__(self, hass: HomeAssistant, ac: "AirConditioner") -> None:
        """Start with both timers set to never."""
        self._hass = hass
        self._ac = ac
        self.hours: dict[bool, float] = {False: 0.0, True: 0.0}
        self.next: Switch | None = None
        self.cancels = 0
        self._failing = False
        self._stop_waiting: CALLBACK_TYPE | None = None
        self._stop_tracking: CALLBACK_TYPE | None = None

    def as_dict(self) -> dict[str, Any]:
        """Return what has to survive a restart."""
        return {
            "off_after": self.hours[False],
            "on_after": self.hours[True],
            "next": self.next
            and {"power": self.next.power, "at": self.next.at.isoformat()},
        }

    @callback
    def async_restore(self, saved: Any) -> None:
        """Take over what was saved, unless it is not valid."""
        match saved:
            case {
                "off_after": int(off_after) | float(off_after),
                "on_after": int(on_after) | float(on_after),
            } if 0 <= off_after <= MAX_HOURS and 0 <= on_after <= MAX_HOURS:
                self.hours = {False: off_after, True: on_after}
        match saved:
            case {"next": {"power": bool(power), "at": str(at)}} if (
                (hours := self.hours[power])
                and (due := dt_util.parse_datetime(at))
                and due.tzinfo
            ):
                # A clock that was wrong must not stretch the wait.
                latest = dt_util.utcnow() + timedelta(hours=hours)
                self.next = Switch(power, min(due, latest))

    @callback
    def async_start(self) -> None:
        """Go on with a restored plan. One that is overdue runs right away."""
        self._stop_tracking = async_track_state_change_event(
            self._hass, [self._ac.emitter], self._emitter_changed
        )
        self._plan(self.next)

    @callback
    def async_stop(self) -> None:
        """Stop waiting, but keep the plan for the next start."""
        self._clear_alarm()
        if self._stop_tracking is not None:
            self._stop_tracking()
            self._stop_tracking = None

    @callback
    def async_switched(
        self, *, was_on: bool, on: bool, cancelled: bool = False
    ) -> None:
        """Follow somebody who turned the unit on or off, and may have cancelled since."""
        if not on:
            self._plan(None)
        elif not was_on and not cancelled:
            self._start(power=False)

    @callback
    def async_cancel_back_on(self) -> None:
        """Stay off."""
        if self.next is not None and self.next.power:
            self._plan(None)

    @callback
    def async_cancel(self) -> None:
        """Stop what is running and keep the settings.

        This does not wait for commands that were given before. It counts for them
        too, so they start nothing.
        """
        self._ac.raise_if_unloaded()
        self.cancels += 1
        self._plan(None)
        self._ac.async_notify()

    async def async_set_hours(self, *, power: bool, hours: float) -> None:
        """Change a setting, once no command is on its way."""
        cancels = self.cancels

        async def change() -> None:
            self.hours = self.hours | {power: hours}
            back_on_waits = self.next is not None and self.next.power
            applies_now = back_on_waits if power else self._ac.state.power
            if applies_now and self.cancels == cancels:
                self._start(power=power)
            self._ac.async_notify()

        await self._ac.async_run(change)

    @callback
    def _start(self, *, power: bool) -> None:
        """Plan the switch as far ahead as its setting says."""
        hours = self.hours[power]
        due = dt_util.utcnow() + timedelta(hours=hours)
        self._plan(Switch(power, due) if hours else None)

    @callback
    def _plan(self, switch: Switch | None) -> None:
        """Replace the plan."""
        self.next = switch
        self._failing = False
        self._clear_alarm()
        if switch is not None:
            self._set_alarm(switch, switch.at)

    @callback
    def _set_alarm(self, switch: Switch, time: datetime) -> None:
        """Try the planned switch at a time. There is only one alarm."""
        self._clear_alarm()
        self._stop_waiting = async_track_point_in_utc_time(
            self._hass,
            HassJob(partial(self._async_try, switch), "AC timer"),
            time,
        )

    @callback
    def _clear_alarm(self) -> None:
        """Stop waiting."""
        if self._stop_waiting is not None:
            self._stop_waiting()
            self._stop_waiting = None

    @callback
    def _emitter_changed(self, event: Event[EventStateChangedData]) -> None:
        """Try an overdue switch again as soon as the emitter returns."""
        old, new = event.data["old_state"], event.data["new_state"]
        was_gone = old is None or old.state == STATE_UNAVAILABLE
        if new is None or new.state == STATE_UNAVAILABLE or not was_gone:
            return
        now = dt_util.utcnow()
        if self.next is not None and self.next.at <= now:
            self._set_alarm(self.next, now)

    async def _async_try(self, due: Switch, _: datetime) -> None:
        """Send a switch that is due, and plan the one that follows it."""
        # Set before sending, so that no failure can end the retries.
        self._set_alarm(due, dt_util.utcnow() + RETRY)

        async def switch() -> None:
            if self.next is not due:
                return
            if due.power and dt_util.utcnow() > due.at + LATEST_START:
                _LOGGER.warning("It is too late to turn the unit back on, skipping")
                self._plan(None)
                self._ac.async_notify()
                return
            state = self._ac.state.changed(power=due.power)
            await self._ac.async_apply(state, state.to_command(), None)
            if self.next is due:
                # A handset press that was heard meanwhile can differ from the plan.
                self._start(power=not self._ac.state.power)
            self._ac.async_notify()

        try:
            await self._ac.async_run(switch)
        except Exception as err:
            if self.next is due and not self._failing and not self._ac.unloaded:
                self._failing = True
                _LOGGER.warning(
                    "A timer could not turn the unit %s, trying again every minute: %s",
                    "on" if due.power else "off",
                    err,
                    exc_info=not isinstance(err, HomeAssistantError),
                )
            else:
                _LOGGER.debug("Not reporting another timer failure: %s", err)
