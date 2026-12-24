"""A HomeKit bridge of its own, separate from the built-in integration."""

import asyncio
import logging
from pathlib import Path
from threading import Lock
from typing import Any, override
from uuid import UUID

from pyhap.accessory import Bridge
from pyhap.accessory_driver import AccessoryDriver

from homeassistant.components import network, persistent_notification
from homeassistant.components.zeroconf import HaAsyncZeroconf, async_get_async_instance
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_NAME, CONF_PORT
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.storage import STORAGE_DIR

from .accessory import MultiServiceAccessory, SwitchConfig
from .const import (
    CONF_LABELS,
    CONF_PRIMARY,
    CONF_SECONDARY,
    CONF_SLOTS,
    DOMAIN,
    LISTEN_ADDRESSES,
)

_LOGGER = logging.getLogger(__name__)


def state_file(hass: HomeAssistant, entry_id: str) -> Path:
    """Return the file holding the pairing. Deleting it forces a new pairing."""
    return Path(hass.config.path(STORAGE_DIR, f"{DOMAIN}.{entry_id}.state"))


def bridge_name(entry_id: str) -> str:
    """Return the name shown while pairing. mDNS allows only ASCII characters."""
    return f"HA Multi-Service {entry_id[-4:].upper()}"


class _Bridge(Bridge):
    @override
    def setup_message(self) -> None:
        """Keep the pairing code out of the console."""


class _Driver(AccessoryDriver):
    """Driver that shows the pairing code for as long as nothing is paired."""

    hass: HomeAssistant
    notification_id: str
    bridge_name: str
    accessory_name: str

    def __init__(self, **kwargs: Any) -> None:
        """Track the writes, which pyhap leaves running in the background."""
        super().__init__(**kwargs)
        self._write_lock = Lock()
        self._writes: set[asyncio.Future[None]] = set()

    @override
    def persist(self) -> None:
        # One at a time, so that an older snapshot never replaces a newer one.
        with self._write_lock:
            super().persist()

    @callback
    @override
    def async_persist(self) -> None:
        write = self.loop.run_in_executor(None, self.persist)
        self._writes.add(write)
        write.add_done_callback(self._write_done)

    @callback
    def _write_done(self, write: asyncio.Future[None]) -> None:
        self._writes.discard(write)
        if not write.cancelled() and (err := write.exception()):
            _LOGGER.error("Cannot save the pairing of %s: %s", self.bridge_name, err)

    async def async_finish_writes(self) -> None:
        """Wait until the pairing is on disk, so that a reload reads all of it."""
        if self._writes:
            await asyncio.wait(self._writes)

    @callback
    def async_show_code(self) -> None:
        """Show the pairing code, or remove it once paired."""
        if self.state.paired:
            persistent_notification.async_dismiss(self.hass, self.notification_id)
            return
        persistent_notification.async_create(
            self.hass,
            f"Apple Home: **{self.bridge_name}** ({self.accessory_name})\n"
            f"### {self.state.pincode.decode()}",
            f"HomeKit: {self.accessory_name}",
            self.notification_id,
        )

    @override
    def pair(self, *args: bytes) -> bool:
        success = super().pair(*args)
        self.async_show_code()
        return success

    @override
    def unpair(self, client_uuid: UUID) -> None:
        super().unpair(client_uuid)
        self.async_show_code()


class MultiServiceBridge:
    """Run the bridge for one config entry."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Remember what to expose."""
        self.hass = hass
        self._entry = entry
        self._detach: CALLBACK_TYPE | None = None
        self.driver: _Driver | None = None

    def _build(
        self, zeroconf: HaAsyncZeroconf, addresses: list[str]
    ) -> tuple[_Driver, MultiServiceAccessory]:
        """Build everything. Runs in the executor since pyhap reads files here."""
        options = self._entry.options
        slots = self._entry.data[CONF_SLOTS]
        driver = _Driver(
            loop=self.hass.loop,
            address=LISTEN_ADDRESSES,
            advertised_address=addresses,
            port=options[CONF_PORT],
            persist_file=str(state_file(self.hass, self._entry.entry_id)),
            async_zeroconf_instance=zeroconf,
        )
        driver.hass = self.hass
        driver.notification_id = f"{DOMAIN}_{self._entry.entry_id}"
        driver.bridge_name = bridge_name(self._entry.entry_id)
        driver.accessory_name = options[CONF_NAME]
        accessory = MultiServiceAccessory(
            self.hass,
            driver,
            options[CONF_NAME],
            self._entry.entry_id,
            options[CONF_PRIMARY],
            [
                SwitchConfig(
                    entity_id, options[CONF_LABELS][entity_id], slots[entity_id]
                )
                for entity_id in options[CONF_SECONDARY]
            ],
        )
        bridge = _Bridge(driver, driver.bridge_name)
        bridge.set_info_service(
            manufacturer="Home Assistant",
            model=DOMAIN,
            serial_number=self._entry.entry_id,
            firmware_revision="1.0.0",
        )
        bridge.add_accessory(accessory)
        # Loads the existing pairing. A damaged file raises instead of being replaced.
        driver.add_accessory(bridge)
        return driver, accessory

    async def async_start(self) -> None:
        """Start serving HomeKit. Raises OSError if the port is taken."""
        zeroconf = await async_get_async_instance(self.hass)
        addresses = await network.async_get_announce_addresses(self.hass)
        driver, accessory = await self.hass.async_add_executor_job(
            self._build, zeroconf, addresses
        )
        self._detach = accessory.async_attach()
        try:
            await driver.async_start()
        except BaseException:
            self._async_detach()
            if driver.http_server.server:
                driver.http_server.async_stop()
            await driver.async_finish_writes()
            raise
        self.driver = driver
        driver.async_show_code()

    async def async_stop(self) -> None:
        """Stop serving. The pairing stays on disk."""
        try:
            if driver := self.driver:
                self.driver = None
                persistent_notification.async_dismiss(self.hass, driver.notification_id)
                try:
                    await driver.async_stop()
                finally:
                    await driver.async_finish_writes()
        finally:
            # Last, so that no command can start a new check afterwards.
            self._async_detach()

    @callback
    def _async_detach(self) -> None:
        if self._detach:
            self._detach()
            self._detach = None
