"""The air conditioner behind a config entry, shared by all its entities."""

import asyncio
import logging
import math
from collections.abc import Callable, Coroutine
from dataclasses import replace
from datetime import datetime
from typing import Any

from homeassistant.components.infrared import (
    InfraredReceivedSignal,
    async_send_command,
    async_subscribe_receiver,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import (
    CALLBACK_TYPE,
    Context,
    Event,
    EventStateChangedData,
    HomeAssistant,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from infrared_protocols.commands.mitsubishi import MitsubishiCommand

from .ac_state import FANS, AcState, decode
from .const import (
    CONF_EMITTER,
    CONF_FAN_SPEEDS,
    CONF_RECEIVER,
    DOMAIN,
    FOUR_SPEEDS,
    THREE_SPEEDS,
)
from .timers import STEP_MINUTES, Switches, Timers

_LOGGER = logging.getLogger(__name__)

# How long the receiver may take to report what the emitter just sent.
ECHO_SECONDS = 5
STORAGE_VERSION = 1

type MitsubishiConfigEntry = ConfigEntry[AirConditioner]


@callback
def async_entity_exists(hass: HomeAssistant, entity_id: str) -> bool:
    """Return whether an entity exists, even when it is not loaded now."""
    return (
        er.async_get(hass).async_get(entity_id) is not None
        or hass.states.get(entity_id) is not None
    )


def settings_file(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    """Return the file with the settings and timers of an air conditioner."""
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}", atomic_writes=True)


class AirConditioner:
    """Sends settings, and follows the handset when there is a receiver."""

    def __init__(self, hass: HomeAssistant, entry: MitsubishiConfigEntry) -> None:
        """Start from the default settings."""
        self._hass = hass
        self.emitter: str = entry.data[CONF_EMITTER]
        self.receiver: str | None = entry.data.get(CONF_RECEIVER)
        speeds = entry.options.get(CONF_FAN_SPEEDS, FOUR_SPEEDS)
        self.fan_modes = [
            fan for fan in FANS if speeds != THREE_SPEEDS or fan != FOUR_SPEEDS
        ]
        self.state = AcState()
        self.last_command: datetime | None = None
        self.last_handset_signal: datetime | None = None
        self.last_frame_sent: bytes | None = None
        self.last_frame_heard: bytes | None = None
        self._echoes: dict[bytes, float] = {}
        self._listeners: set[CALLBACK_TYPE] = set()
        self._presses = 0
        self.send_lock = asyncio.Lock()
        self.unloaded = False
        self._stop_listening: CALLBACK_TYPE | None = None
        self._stop_following: CALLBACK_TYPE | None = None
        self._file = settings_file(hass, entry.entry_id)
        self._started = False
        # Before version 0.3.0 there was no file, only the thermostat's own copy.
        self.needs_restore = True
        self.timers = Timers(hass, self._async_switched)

    async def async_load(self) -> None:
        """Take over the settings and timers from the last run."""
        match await self._file.async_load():
            case {"settings": dict(settings), "timers": timers} if (
                state := AcState.from_dict(settings)
            ):
                self._assume(state)
                self.timers.async_restore(timers)
                self.needs_restore = False

    @callback
    def async_start(self) -> None:
        """Follow the handset and the timers, once the entities are there."""
        self.needs_restore = False
        self._started = True
        self._stop_following = self._async_follow_handset()
        self.timers.async_follow()
        self.async_notify()

    async def async_stop(self) -> None:
        """Stop everything, and leave the file ready for the next start."""
        self._started = False
        self.timers.async_stop()
        if self._stop_following is not None:
            self._stop_following()
        await self._file.async_save(self._to_save())

    def _to_save(self) -> dict[str, Any]:
        """Return what the file holds."""
        return {"settings": self.state.as_dict(), "timers": self.timers.as_dict()}

    @callback
    def async_add_listener(self, listener: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Call the listener after every update."""
        self._listeners.add(listener)
        return lambda: self._listeners.discard(listener)

    @callback
    def async_update(self, state: AcState) -> None:
        """Make these the assumed settings and tell the entities."""
        self._assume(state)
        self.async_notify()

    def _assume(self, state: AcState) -> None:
        """Make these the assumed settings."""
        if state.fan not in self.fan_modes:
            state = replace(state, fan=self.fan_modes[-1])
        self.state = state

    @callback
    def _async_switched(self, power: bool) -> None:
        """Assume that a timer in the unit has turned it on or off."""
        self.async_update(replace(self.state, power=power))

    @callback
    def async_notify(self) -> None:
        """Save, and tell the entities."""
        if self._started:
            self._file.async_delay_save(self._to_save)
        for listener in tuple(self._listeners):
            listener()

    async def async_change(
        self, context: Context | None, *, send_when_off: bool = False, **changes: Any
    ) -> None:
        """Send changed settings, and assume them only if sending worked.

        While the unit is off they are kept for the next start, unless it will
        start by itself.
        """
        power: bool | None = changes.get("power")
        # Commands that also carry a mode are often repeated by automations.
        only_on = changes == {"power": True}

        async def change() -> None:
            state = self.state.changed(**changes)
            switches = self.timers.wanted
            if power is False:
                switches = Switches()
            elif power and (
                not self.state.power
                or (only_on and switches.settled(dt_util.utcnow())[1] is False)
            ):
                switches = self.timers.new_run(self.timers.after)
            if state.power or send_when_off or switches.on is not None:
                await self._async_apply(state, switches, context)
            else:
                self._assume(state)
            self.async_notify()

        await self.async_run(change)

    async def async_set_timer(
        self, context: Context | None, *, power: bool, minutes: float
    ) -> None:
        """Change a timer setting, and tell the unit if it is counting already."""
        steps = max(1, round(minutes / STEP_MINUTES)) if minutes else 0

        async def change() -> None:
            after = self.timers.after | {power: steps}
            switches = self.timers.with_setting(
                after, power=power, is_on=self.state.power
            )
            if switches != self.timers.wanted:
                await self._async_apply(self.state, switches, context)
            self.timers.after = after
            self.async_notify()

        await self.async_run(change)

    async def async_cancel_timers(self, context: Context | None) -> None:
        """Clear the timers in the unit and keep the settings for the next run.

        This is also sent when none is known, as the handset may have set one.
        """

        async def cancel() -> None:
            await self._async_apply(self.state, Switches(), context)
            self.async_notify()

        await self.async_run(cancel)

    async def async_start_powerful(self, context: Context | None) -> None:
        """Boost once. The unit ends it, so it is not part of the settings."""

        async def boost() -> None:
            if not self.state.power:
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="powerful_needs_power"
                )
            state = self.state.changed(econo_cool=False)
            await self._async_apply(state, self.timers.wanted, context, powerful=True)
            self.async_notify()

        await self.async_run(boost)

    async def async_run(self, job: Callable[[], Coroutine[Any, Any, None]]) -> None:
        """Run one job at a time.

        A caller that is cancelled while it waits its turn sends nothing. After
        that the job runs to its end, because a frame cannot be taken back.
        """
        await self.send_lock.acquire()
        caller_waits = True

        async def run() -> None:
            try:
                if self.unloaded:
                    raise HomeAssistantError(
                        translation_domain=DOMAIN, translation_key="reloading"
                    )
                await job()
            except HomeAssistantError as err:
                if caller_waits:
                    raise
                _LOGGER.warning("A command failed after it was cancelled: %s", err)
            finally:
                self.send_lock.release()

        try:
            await asyncio.shield(self._hass.async_create_task(run(), f"{DOMAIN} send"))
        except asyncio.CancelledError:
            caller_waits = False
            raise

    async def _async_apply(
        self,
        state: AcState,
        switches: Switches,
        context: Context | None,
        *,
        powerful: bool = False,
    ) -> None:
        """Send settings and timers, then assume that the unit has them.

        A handset press that was heard meanwhile is newer than this frame.
        """
        presses = self._presses
        now = dt_util.utcnow()
        switches, power = switches.settled(now)
        if power is not None:
            state = replace(state, power=power)
        off_in, on_in = switches.steps_from(now)
        command = state.to_command(
            powerful=powerful and state.power, off_in=off_in, on_in=on_in
        )
        await self._async_send(command, context)
        if self._presses == presses:
            self._assume(state)
            self.timers.async_set(switches, now)

    async def _async_send(
        self, command: MitsubishiCommand, context: Context | None
    ) -> None:
        """Send a frame and remember it, so its echo is not taken for the handset."""
        now = self._hass.loop.time()
        self._echoes = {f: end for f, end in self._echoes.items() if end > now}
        self._echoes[command.data] = math.inf
        try:
            await async_send_command(self._hass, self.emitter, command, context)
        finally:
            self._echoes[command.data] = self._hass.loop.time() + ECHO_SECONDS
        self.last_frame_sent = command.data
        self.last_command = dt_util.utcnow()

    @callback
    def _async_follow_handset(self) -> Callable[[], None]:
        """Listen to the receiver whenever it is available, until told to stop."""
        if (receiver := self.receiver) is None:
            return lambda: None

        @callback
        def receiver_changed(_: Event[EventStateChangedData] | None = None) -> None:
            state = self._hass.states.get(receiver)
            if state is None or state.state == STATE_UNAVAILABLE:
                stop_listening()
            elif self._stop_listening is None:
                self._stop_listening = async_subscribe_receiver(
                    self._hass, receiver, self._async_hear
                )

        @callback
        def stop_listening() -> None:
            if self._stop_listening is not None:
                self._stop_listening()
                self._stop_listening = None

        stop_tracking = async_track_state_change_event(
            self._hass, [receiver], receiver_changed
        )
        receiver_changed()

        @callback
        def stop() -> None:
            stop_tracking()
            stop_listening()

        return stop

    @callback
    def _async_hear(self, signal: InfraredReceivedSignal) -> None:
        """Take over the settings of a handset frame."""
        if (command := decode(signal.timings)) is None:
            return
        if self._echoes.get(command.data, 0) > self._hass.loop.time():
            return
        self._presses += 1
        self.last_frame_heard = command.data
        self.last_handset_signal = dt_util.utcnow()
        self._assume(self.state.heard(command))
        self.timers.async_clear()
        self.async_notify()
