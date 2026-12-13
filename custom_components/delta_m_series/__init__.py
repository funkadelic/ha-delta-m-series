"""Delta M-series solar inverter integration."""

from typing import Final

from homeassistant.const import CONF_ADDRESS, EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant

from .client import DeltaClient
from .const import CONF_KEY
from .coordinator import DeltaConfigEntry, DeltaCoordinator

PLATFORMS: Final = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: DeltaConfigEntry) -> None:
    """Publish at once for a known serial; a new entry reads its serial first."""
    serial = "" if entry.unique_id == entry.data[CONF_KEY] else entry.unique_id or ""
    suffix = entry.data[CONF_KEY].partition("-")[2]  # keys are "<M4|M8>-<4 digits>"
    client = DeltaClient(hass, entry.data[CONF_ADDRESS], serial, suffix)
    # Runs after a failed setup too, so a half-open link never holds the inverter's single slot.
    entry.async_on_unload(client.async_stop)

    async def _stop(_event: Event) -> None:
        await client.async_stop()

    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _stop))

    coordinator = DeltaCoordinator(hass, entry, client)
    entry.runtime_data = coordinator
    if serial:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        # After the sensors restore, so the energy guards are seeded before the first read.
        entry.async_create_background_task(hass, coordinator.async_refresh(), name=f"{entry.title} first refresh")
        return
    await coordinator.async_config_entry_first_refresh()
    # Upgrade before entities exist, so none is keyed on the interim key.
    hass.config_entries.async_update_entry(entry, unique_id=client.serial)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)


async def async_unload_entry(hass: HomeAssistant, entry: DeltaConfigEntry) -> None:
    """Unload the sensors; the client disconnects through the unload callback."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)
