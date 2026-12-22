"""Control a Mitsubishi Electric air conditioner through an infrared emitter."""

from homeassistant.const import Platform
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_entity_registry_updated_event

from .const import (
    CONF_EMITTER,
    CONF_HUMIDITY_SENSOR,
    CONF_RECEIVER,
    CONF_TEMPERATURE_SENSOR,
    DOMAIN,
)
from .device import (
    AirConditioner,
    MitsubishiConfigEntry,
    async_entity_exists,
    settings_file,
)

PLATFORMS = [
    Platform.BUTTON,
    Platform.CLIMATE,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]


async def async_setup_entry(hass: HomeAssistant, entry: MitsubishiConfigEntry) -> bool:
    """Set up the air conditioner."""
    emitter = entry.data[CONF_EMITTER]
    if not async_entity_exists(hass, emitter):
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="emitter_missing",
            translation_placeholders={"entity": emitter},
        )
    ac = entry.runtime_data = AirConditioner(hass, entry)
    await ac.async_load()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    ac.async_start()
    _follow_linked_entities(hass, entry)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: MitsubishiConfigEntry) -> bool:
    """Remove the air conditioner, once a command on its way is remembered."""
    ac = entry.runtime_data
    async with ac.send_lock:
        ac.unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
        if ac.unloaded:
            await ac.async_stop()
    return ac.unloaded


async def async_remove_entry(hass: HomeAssistant, entry: MitsubishiConfigEntry) -> None:
    """Forget the settings and timers."""
    await settings_file(hass, entry.entry_id).async_remove()


@callback
def _follow_linked_entities(hass: HomeAssistant, entry: MitsubishiConfigEntry) -> None:
    """Reload when a linked entity is renamed or removed."""
    linked = [
        entity_id
        for entity_id in (
            entry.data[CONF_EMITTER],
            entry.data.get(CONF_RECEIVER),
            entry.options.get(CONF_TEMPERATURE_SENSOR),
            entry.options.get(CONF_HUMIDITY_SENSOR),
        )
        if entity_id
    ]

    @callback
    def registry_updated(event: Event[er.EventEntityRegistryUpdatedData]) -> None:
        change = event.data
        if change["action"] == "update":
            if "old_entity_id" not in change:
                return
            old, new = change["old_entity_id"], change["entity_id"]
            hass.config_entries.async_update_entry(
                entry,
                data={k: new if v == old else v for k, v in entry.data.items()},
                options={k: new if v == old else v for k, v in entry.options.items()},
            )
        hass.config_entries.async_schedule_reload(entry.entry_id)

    entry.async_on_unload(
        async_track_entity_registry_updated_event(hass, linked, registry_updated)
    )
