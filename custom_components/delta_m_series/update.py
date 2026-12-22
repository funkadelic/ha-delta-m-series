"""Shows when Delta lists newer inverter firmware; it can't install anything."""

import logging
from datetime import timedelta
from typing import Final, override

import aiohttp
from homeassistant.components.update import UpdateDeviceClass, UpdateEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_MODEL, DOMAIN, FIRMWARE_LIST_MAX_BYTES, FIRMWARE_LIST_TIMEOUT_SECONDS, FIRMWARE_LIST_URL, UNTESTED_MODELS
from .coordinator import DeltaConfigEntry, DeltaCoordinator
from .entity import DeltaEntity
from .firmware import newest_listed

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0
SCAN_INTERVAL: Final = timedelta(days=1)


async def async_setup_entry(
    hass: HomeAssistant, entry: DeltaConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add the firmware check for a tested model; the list doesn't say which models a file is for."""
    if entry.data[CONF_MODEL] not in UNTESTED_MODELS:
        # Never update_before_add: Home Assistant runs it for a disabled entity too.
        async_add_entities([DeltaFirmwareUpdate(entry.runtime_data)])


class DeltaFirmwareUpdate(DeltaEntity, UpdateEntity):
    """Installed and newest listed firmware; disabled until the user opts in, because it uses the internet."""

    _attr_device_class = UpdateDeviceClass.FIRMWARE
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: DeltaCoordinator) -> None:
        super().__init__(coordinator, "firmware")

    @property
    @override
    def should_poll(self) -> bool:
        return True  # the list is polled; the coordinator only brings the installed version

    @property
    @override
    def available(self) -> bool:
        return True  # neither version needs the inverter to be in reach

    @property
    @override
    def installed_version(self) -> str | None:
        """The system version from the device page, which outlives restarts and nights."""
        entry_id = self.coordinator.config_entry.entry_id
        device = dr.async_get(self.hass).async_get_device_by_identifier((DOMAIN, self.coordinator.client.serial), entry_id)
        return device.sw_version.partition(" ")[0] if device is not None and device.sw_version else None

    @override
    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # In the background, so a slow server never holds up setup.
        self.coordinator.config_entry.async_create_background_task(
            self.hass, self.async_update_ha_state(True), name=f"{self.coordinator.name} firmware list", eager_start=False
        )

    @override
    async def async_update(self) -> None:
        """Read the list of file names; a failure keeps the last version until the next day."""
        timeout = aiohttp.ClientTimeout(total=FIRMWARE_LIST_TIMEOUT_SECONDS)
        try:
            async with async_get_clientsession(self.hass).get(
                FIRMWARE_LIST_URL, timeout=timeout, allow_redirects=False
            ) as response:
                response.raise_for_status()
                listing = bytearray()
                async for chunk in response.content.iter_chunked(4096):  # counted after decompression
                    listing += chunk
                    if len(listing) > FIRMWARE_LIST_MAX_BYTES:
                        _LOGGER.info("Delta's firmware list is larger than expected, so it was not read")
                        return
        except (aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.info("Could not read Delta's firmware list: %s", str(err) or type(err).__name__)
            return
        if (newest := newest_listed(listing.decode(errors="replace"))) is None:
            _LOGGER.info("Delta's firmware list names no version this integration can read")
            return
        self._attr_latest_version = newest
