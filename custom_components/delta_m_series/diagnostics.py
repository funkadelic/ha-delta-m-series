"""Diagnostics download: what Home Assistant knows, plus values read from the inverter on request."""

import logging
import time
from collections.abc import Sequence
from dataclasses import asdict
from typing import Any

from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .const import CONF_MODEL, DOMAIN, EVENT_LOG_KEYS, RAW_KEYS, ZIGBEE_KEYS
from .coordinator import DeltaConfigEntry
from .event_log import decode_log
from .protocol import ProtocolError

_LOGGER = logging.getLogger(__name__)


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: DeltaConfigEntry) -> dict[str, Any]:
    """Return the integration's state and fresh reads; people share this file, so no address or serial."""
    result: dict[str, Any] = {"model": entry.data[CONF_MODEL], "state": entry.state.value}
    if entry.state is not ConfigEntryState.LOADED:
        return result
    coordinator = entry.runtime_data
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, coordinator.client.serial), entry.entry_id)
    data = coordinator.data_or_none
    result |= {
        "firmware": device.sw_version if device is not None else None,
        "polling": {
            "interval_seconds": coordinator.update_interval.total_seconds() if coordinator.update_interval else None,
            "paused": coordinator.client.paused,
            "last_poll_ok": coordinator.last_update_success,
            "last_error": None if coordinator.last_update_success else _cause(coordinator.last_exception),
            "connections": coordinator.client.link_count,
        },
        "last_advert": _last_advert(hass, entry.data[CONF_ADDRESS]),
        "readings": asdict(data) if data is not None else None,
    }
    log, log_error = await _read(entry, EVENT_LOG_KEYS)
    zigbee, zigbee_error = await _read(entry, ZIGBEE_KEYS)
    raw, raw_error = await _read(entry, RAW_KEYS)
    return result | {
        "event_log": [event for key in EVENT_LOG_KEYS for event in decode_log(log[key] or b"")],
        "event_log_error": log_error,
        "zigbee": {key.removeprefix("zigbee_"): value for key, value in zigbee.items()},
        "zigbee_error": zigbee_error,
        "raw": {key.removeprefix("raw_"): value.hex(" ") if value else None for key, value in raw.items()},
        "raw_error": raw_error,
    }


async def _read(entry: DeltaConfigEntry, keys: Sequence[str]) -> tuple[dict[str, Any], str | None]:
    """Read one group, so a failure costs only that group; missing values are None."""
    if entry.runtime_data.client.paused:
        return dict.fromkeys(keys), "not read: polling is paused"
    try:
        answers = await entry.runtime_data.client.async_read(keys)
    except (BleakError, TimeoutError, ProtocolError) as err:
        # The message can hold the address or serial, so it goes to the log only.
        _LOGGER.warning(
            "Diagnostics read of %s from %s failed: %s", keys[0], entry.title, str(err) or "the inverter did not answer in time"
        )
        return dict.fromkeys(keys), f"read failed ({type(err).__name__}), see the Home Assistant log"
    missing = [key for key in keys if answers[key] in (None, b"")]
    return answers, f"the inverter returned no data for {', '.join(missing)}" if missing else None


def _cause(err: BaseException | None) -> str | None:
    """The kind of the last poll error; its message can hold the address or serial."""
    return None if err is None else type(err.__cause__ or err).__name__


def _last_advert(hass: HomeAssistant, address: str) -> dict[str, Any] | None:
    """Signal and receiver of the last advert; the inverter sends none while it is connected."""
    info = bluetooth.async_last_service_info(hass, address, connectable=True)
    if info is None:
        return None
    scanner = bluetooth.async_scanner_by_source(hass, info.source)
    # Home Assistant appends the receiver's address to its name, or uses it as the name.
    heard_by = scanner.name.partition(" (")[0] if scanner is not None and scanner.name != scanner.source else None
    return {
        "rssi": info.rssi,
        "age_seconds": round(time.monotonic() - info.time),
        "heard_by": heard_by,
    }
