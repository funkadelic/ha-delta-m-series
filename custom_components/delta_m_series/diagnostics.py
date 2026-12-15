"""Diagnostics download: the event log, read from the inverter on request."""

import logging
from typing import Any, Final

from bleak.exc import BleakError
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant

from .const import CONF_MODEL
from .coordinator import DeltaConfigEntry
from .event_log import decode_log
from .protocol import ProtocolError

_LOGGER = logging.getLogger(__name__)

EVENT_LOG_KEYS: Final = ("event_log_1", "event_log_2")


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: DeltaConfigEntry) -> dict[str, Any]:
    """Return the event log, or why it could not be read."""
    result: dict[str, Any] = {"model": entry.data[CONF_MODEL], "event_log": [], "event_log_error": None}
    if entry.state is not ConfigEntryState.LOADED:
        return result | {"event_log_error": "the integration is not loaded"}
    try:
        answers = await entry.runtime_data.client.async_read(EVENT_LOG_KEYS)
    except (BleakError, TimeoutError, ProtocolError) as err:
        # The message can hold the address or serial, and people share this file.
        _LOGGER.warning("Event log read from %s failed: %s", entry.title, err or "the inverter did not answer in time")
        return result | {"event_log_error": f"read failed ({type(err).__name__}), see the Home Assistant log"}
    result["event_log"] = [event for key in EVENT_LOG_KEYS for event in decode_log(answers[key] or b"")]
    if missing := [key for key in EVENT_LOG_KEYS if not answers[key]]:
        result["event_log_error"] = f"the inverter returned no data for {', '.join(missing)}"
    return result
