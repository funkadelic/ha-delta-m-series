"""Delta M-series solar inverter integration."""

import logging
from typing import Final
from urllib.parse import urlencode

from homeassistant.components import bluetooth
from homeassistant.const import CONF_ADDRESS, EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.loader import async_get_loaded_integration

from .client import DeltaClient
from .const import CONF_KEY, CONF_MODEL, CONF_PAUSED, DOMAIN, UNTESTED_MODELS
from .coordinator import DeltaConfigEntry, DeltaCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS: Final = [Platform.SENSOR, Platform.SWITCH]
_REPORT_URL: Final = "https://github.com/funkadelic/ha-delta-m-series/issues/new"


@callback
def _ask_for_report(hass: HomeAssistant, entry: DeltaConfigEntry) -> None:
    """Raise a repair issue linking a pre-filled report for a model no owner has confirmed; the link holds no identity."""
    model = entry.data[CONF_MODEL]
    if model not in UNTESTED_MODELS:
        return
    query = urlencode(
        {
            "template": "inverter_report.yml",
            "title": f"Inverter report: {model}",
            "model": model,
            "integration-version": str(async_get_loaded_integration(hass, DOMAIN).version),
        }
    )
    ir.async_create_issue(
        hass,
        DOMAIN,
        f"untested_model_{entry.entry_id}",
        config_entry_id=entry.entry_id,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="untested_model",
        translation_placeholders={"name": entry.title, "model": model, "url": f"{_REPORT_URL}?{query}"},
    )


async def async_setup_entry(hass: HomeAssistant, entry: DeltaConfigEntry) -> None:
    """Publish at once for a known serial; a new entry reads its serial first."""
    _LOGGER.debug("Setting up entry %s", entry.title)
    _ask_for_report(hass, entry)
    serial = "" if entry.unique_id == entry.data[CONF_KEY] else entry.unique_id or ""
    suffix = entry.data[CONF_KEY].rpartition("-")[2]  # keys are "<model prefix>-<4 digits>"
    client = DeltaClient(hass, entry.data[CONF_ADDRESS], serial, suffix, entry.options.get(CONF_PAUSED, False))
    # Runs after a failed setup too, so a half-open link never holds the inverter's single slot.
    entry.async_on_unload(client.async_stop)

    async def _stop(_event: Event) -> None:
        await client.async_stop()

    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _stop))

    coordinator = DeltaCoordinator(hass, entry, client)
    entry.runtime_data = coordinator

    @callback
    def _on_advert(info: bluetooth.BluetoothServiceInfoBleak) -> None:
        if not info.connectable:
            return
        client.adverts.heard()
        if client.link_down and not coordinator.last_update_success and not client.paused:
            # Not eager: HA stores the advert only after this callback returns.
            entry.async_create_background_task(
                hass, coordinator.async_request_refresh(), name=f"{entry.title} advert refresh", eager_start=False
            )

    entry.async_on_unload(bluetooth.async_register_advertisement_callback(hass, _on_advert, entry.data[CONF_ADDRESS]))
    if serial:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        # After the sensors restore, so the energy guards are seeded before the first read.
        entry.async_create_background_task(hass, coordinator.async_refresh(), name=f"{entry.title} first refresh")
        return
    await coordinator.async_config_entry_first_refresh()
    # Upgrade before entities exist, so none is keyed on the interim key.
    hass.config_entries.async_update_entry(entry, unique_id=client.serial)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    coordinator.publish_firmware()  # the first read came before the device existed


async def async_unload_entry(hass: HomeAssistant, entry: DeltaConfigEntry) -> None:
    """Unload the sensors; the client disconnects through the unload callback."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)
