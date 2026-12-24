"""Combine Home Assistant entities into one HomeKit accessory with many services."""

from homeassistant.config_entries import (
    SIGNAL_CONFIG_ENTRY_CHANGED,
    ConfigEntry,
    ConfigEntryChange,
)
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .bridge import MultiServiceBridge, state_file
from .const import CONF_SECONDARY, CONF_SLOTS
from .duplicates import HOMEKIT_DOMAIN, async_delete_issue, async_update_issue

type BridgeConfigEntry = ConfigEntry[MultiServiceBridge]


@callback
def _async_assign_slots(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Give new switches a slot of their own.

    Slots of removed switches stay reserved. Reusing one would make an existing
    Apple Home scene or automation control a different device.
    """
    slots: dict[str, int] = dict(entry.data.get(CONF_SLOTS, {}))
    for entity_id in entry.options[CONF_SECONDARY]:
        if entity_id not in slots:
            slots[entity_id] = len(slots)
    if slots != entry.data.get(CONF_SLOTS):
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_SLOTS: slots}
        )


async def async_setup_entry(hass: HomeAssistant, entry: BridgeConfigEntry) -> bool:
    """Start the bridge."""
    _async_assign_slots(hass, entry)
    bridge = MultiServiceBridge(hass, entry)
    try:
        await bridge.async_start()
    except OSError as err:
        raise ConfigEntryNotReady(f"Cannot start the HomeKit bridge: {err}") from err
    entry.runtime_data = bridge

    async def stop(_event: Event) -> None:
        await bridge.async_stop()

    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, stop))

    @callback
    def entry_changed(_change: ConfigEntryChange, changed: ConfigEntry) -> None:
        if changed.domain == HOMEKIT_DOMAIN:
            async_update_issue(hass, entry)

    entry.async_on_unload(
        async_dispatcher_connect(hass, SIGNAL_CONFIG_ENTRY_CHANGED, entry_changed)
    )
    async_update_issue(hass, entry)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: BridgeConfigEntry) -> bool:
    """Stop the bridge but keep the pairing."""
    await entry.runtime_data.async_stop()
    async_delete_issue(hass, entry)
    return True


async def async_remove_entry(hass: HomeAssistant, entry: BridgeConfigEntry) -> None:
    """Delete the pairing of this bridge only."""
    path = state_file(hass, entry.entry_id)
    await hass.async_add_executor_job(lambda: path.unlink(missing_ok=True))
