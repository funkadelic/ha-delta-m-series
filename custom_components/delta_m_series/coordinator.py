"""Polling coordinator for one inverter."""

import logging
from dataclasses import dataclass
from datetime import timedelta

from bleak.exc import BleakError
from bleak_retry_connector import BleakNotFoundError, BleakOutOfConnectionSlotsError
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed, UpdateFailedUnreachable

from .client import DeltaClient
from .const import NAK_BACKOFF_COUNT, POLL_INTERVAL_SECONDS, POLL_KEYS, SLOW_POLL_SECONDS
from .protocol import ProtocolError

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class InverterData:
    """One poll's readings; field names equal POLL_KEYS."""

    lifetime_energy: int | None
    today_energy: int | None
    ac_power: int | None
    ac_voltage: int | None
    ac_current: float | None
    ac_frequency: float | None


type DeltaConfigEntry = ConfigEntry[DeltaCoordinator]


class DeltaCoordinator(DataUpdateCoordinator[InverterData]):
    """Reads the inverter every poll interval over one held link."""

    config_entry: DeltaConfigEntry

    def __init__(self, hass: HomeAssistant, entry: DeltaConfigEntry, client: DeltaClient) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=entry.title,
            update_interval=timedelta(seconds=POLL_INTERVAL_SECONDS),
        )
        self.client = client
        self._nak_streak = 0

    async def _async_update_data(self) -> InverterData:
        try:
            values = await self.client.async_read(POLL_KEYS)
        # BleakError subclasses, so they are caught first.
        except (BleakNotFoundError, BleakOutOfConnectionSlotsError, TimeoutError) as err:
            raise UpdateFailedUnreachable(str(err)) from err
        except (BleakError, ProtocolError) as err:
            raise UpdateFailed(str(err)) from err
        # Only the inverter's own AC-power NAK means night, never 0 W.
        self._nak_streak = self._nak_streak + 1 if values["ac_power"] is None else 0
        seconds = SLOW_POLL_SECONDS if self._nak_streak >= NAK_BACKOFF_COUNT else POLL_INTERVAL_SECONDS
        if self.update_interval != timedelta(seconds=seconds):
            self.update_interval = timedelta(seconds=seconds)
            _LOGGER.debug("Polling every %s s", seconds)
        return InverterData(**values)
