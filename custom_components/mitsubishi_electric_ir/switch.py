"""Switches for the programs that keep running until they are turned off."""

from typing import Any, override

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .device import MitsubishiConfigEntry
from .entity import MitsubishiControl

PARALLEL_UPDATES = 0

# Each one is also the name of its setting.
PROGRAMS = ("econo_cool", "night_mode")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MitsubishiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a switch per program."""
    async_add_entities(ProgramSwitch(entry, program) for program in PROGRAMS)


class ProgramSwitch(MitsubishiControl, SwitchEntity):
    """A program that some units have."""

    _attr_assumed_state = True
    _attr_entity_registry_enabled_default = False

    def __init__(self, entry: MitsubishiConfigEntry, program: str) -> None:
        """Control one program."""
        super().__init__(entry, program)
        self._program = program

    @property
    @override
    def is_on(self) -> bool:
        """Return whether the program is assumed to run."""
        return bool(getattr(self._ac.state, self._program))

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Start the program."""
        await self._ac.async_change(self._context, **{self._program: True})

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """End the program.

        This is also sent when it is assumed to be off, as the handset may have
        started it.
        """
        await self._ac.async_change(self._context, **{self._program: False})
