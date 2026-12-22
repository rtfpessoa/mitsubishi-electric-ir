"""Base entities for the Mitsubishi Electric IR integration."""

from typing import override

from homeassistant.components.infrared import InfraredEmitterConsumerEntity
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .device import MitsubishiConfigEntry


class MitsubishiEntity(Entity):
    """An entity that shows something about the shared air conditioner."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: MitsubishiConfigEntry, key: str) -> None:
        """Attach the entity to the air conditioner."""
        self._ac = entry.runtime_data
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Mitsubishi Electric",
        )

    @override
    async def async_added_to_hass(self) -> None:
        """Follow the air conditioner."""
        await super().async_added_to_hass()
        self.async_on_remove(self._ac.async_add_listener(self.async_write_ha_state))


class MitsubishiControl(MitsubishiEntity, InfraredEmitterConsumerEntity):
    """An entity that sends commands, so it needs the emitter to be available."""

    def __init__(self, entry: MitsubishiConfigEntry, key: str) -> None:
        """Attach the entity to the air conditioner and its emitter."""
        super().__init__(entry, key)
        self._infrared_emitter_entity_id = self._ac.emitter
