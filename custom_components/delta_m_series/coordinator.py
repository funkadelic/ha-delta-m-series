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
        self._last_lifetime: int | None = None
        self._last_today: int | None = None
        self._rejecting = False

    def seed(self, key: str, value: int) -> None:
        """Continue an energy guard from the value stored before a restart."""
        if key == "lifetime_energy":
            self._last_lifetime = value
        else:
            self._last_today = value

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
        values["lifetime_energy"] = self._guard_lifetime(values["lifetime_energy"])
        if values["today_energy"] is None:
            values["today_energy"] = self._last_today
        self._last_today = values["today_energy"]
        return InverterData(**values)

    def _guard_lifetime(self, value: int | None) -> int | None:
        """Publish only a lifetime reading that is positive and not below the last good one."""
        last = self._last_lifetime
        # HA reads a total_increasing drop as a meter reset; one bad read would add the whole counter as new energy.
        if value is not None and value > 0 and (last is None or value >= last):
            self._last_lifetime = value
            self._rejecting = False
            return value
        if value is not None and not self._rejecting:
            _LOGGER.warning("Ignoring lifetime energy reading %s Wh, below the last good %s Wh", value, last)
            self._rejecting = True
        return last
