"""Polling coordinator for one inverter."""

import logging
from dataclasses import dataclass
from datetime import timedelta

from bleak.exc import BleakError
from bleak_retry_connector import BleakNotFoundError, BleakOutOfConnectionSlotsError
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed, UpdateFailedUnreachable
from homeassistant.util import dt as dt_util

from .client import DeltaClient
from .const import (
    CONF_MODEL,
    LIVE_KEYS,
    NAK_BACKOFF_COUNT,
    POLL_INTERVAL_SECONDS,
    POLL_KEYS,
    RATED_WATTS,
    SLOW_POLL_SECONDS,
)
from .guards import LifetimeGuard, TodayGuard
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
        self._lifetime = LifetimeGuard(RATED_WATTS[entry.data[CONF_MODEL]])
        self._today = TodayGuard()

    def seed(self, key: str, value: int) -> None:
        """Continue an energy guard from the value stored before a restart."""
        if key == "lifetime_energy":
            self._lifetime.seed(value)
        else:
            self._today.seed(value)

    async def _async_update_data(self) -> InverterData:
        try:
            values = await self.client.async_read(POLL_KEYS)
        # BleakError subclasses, so they are caught first.
        except (BleakNotFoundError, BleakOutOfConnectionSlotsError, TimeoutError) as err:
            raise UpdateFailedUnreachable(str(err) or "the inverter did not answer in time") from err
        except (BleakError, ProtocolError) as err:
            raise UpdateFailed(str(err)) from err
        # Only the inverter's own AC-power NAK means night, never 0 W.
        self._nak_streak = self._nak_streak + 1 if values["ac_power"] is None else 0
        seconds = SLOW_POLL_SECONDS if self._nak_streak >= NAK_BACKOFF_COUNT else POLL_INTERVAL_SECONDS
        if self.update_interval != timedelta(seconds=seconds):
            self.update_interval = timedelta(seconds=seconds)
            _LOGGER.debug("Polling every %s s", seconds)
        last = self.data_or_none
        # Not night yet: a stray NAK must not blank the live readings.
        if 0 < self._nak_streak < NAK_BACKOFF_COUNT and self.last_update_success and last is not None:
            values.update((key, getattr(last, key)) for key in LIVE_KEYS)
        values["lifetime_energy"] = self._lifetime.check(values["lifetime_energy"], dt_util.utcnow())
        values["today_energy"] = self._today.check(values["today_energy"])
        return InverterData(**values)
