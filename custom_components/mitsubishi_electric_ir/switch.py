"""Switches for the programs that keep running until they are turned off."""

from typing import Any, override

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from infrared_protocols.commands.mitsubishi import MitsubishiPreset

from .device import MitsubishiConfigEntry
from .entity import MitsubishiControl

# Turning a program off first looks at the running one, so it waits for the other switch.
PARALLEL_UPDATES = 1

SWITCHES = {
    "econo_cool": MitsubishiPreset.ECONO_COOL,
    "night_mode": MitsubishiPreset.NIGHT,
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MitsubishiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a switch per program."""
    async_add_entities(
        ProgramSwitch(entry, key, program) for key, program in SWITCHES.items()
    )


class ProgramSwitch(MitsubishiControl, SwitchEntity):
    """A program that some units have."""

    _attr_assumed_state = True
    _attr_entity_registry_enabled_default = False

    def __init__(
        self, entry: MitsubishiConfigEntry, key: str, program: MitsubishiPreset
    ) -> None:
        """Control one program."""
        super().__init__(entry, key)
        self._program = program

    @property
    @override
    def is_on(self) -> bool:
        """Return whether the program is assumed to run."""
        return self._ac.state.program is self._program

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Start the program, which ends any other one."""
        await self._ac.async_change(self._context, program=self._program)

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """End the program, unless another one has replaced it.

        This is also sent when no program is assumed to run, as the handset may
        have started one.
        """
        if self._ac.state.program in (self._program, MitsubishiPreset.NONE):
            await self._ac.async_change(self._context, program=MitsubishiPreset.NONE)
