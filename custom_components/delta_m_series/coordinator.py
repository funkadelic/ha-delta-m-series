"""Polling coordinator for one inverter."""

import asyncio
import logging
from dataclasses import replace
from datetime import timedelta

from bleak.exc import BleakError
from bleak_retry_connector import BleakNotFoundError, BleakOutOfConnectionSlotsError
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import SUN_EVENT_SUNRISE
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import sun
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed, UpdateFailedUnreachable
from homeassistant.util import dt as dt_util

from .client import DeltaClient
from .const import (
    CONF_MODEL,
    CONF_PAUSED,
    DOMAIN,
    MODEL_KEYS,
    NAK_BACKOFF_COUNT,
    NIGHT_POLL_SECONDS,
    POLL_INTERVAL_SECONDS,
    RATED_WATTS,
    SLOW_POLL_SECONDS,
    UNREACHABLE_SECONDS,
)
from .data import InverterData, device_info
from .gaps import Gap, GapTracker
from .guards import LifetimeGuard, TodayGuard
from .issues import clear_unreachable, raise_unreachable
from .optional_reads import OptionalReads
from .protocol import ProtocolError

_LOGGER = logging.getLogger(__name__)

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
            update_interval=None if client.paused else timedelta(seconds=POLL_INTERVAL_SECONDS),
        )
        self.last_update_success = not client.paused  # a paused inverter is not newly unavailable after a restart
        self.client = client
        self._keys = MODEL_KEYS[entry.data[CONF_MODEL]]
        self._nak_streak = 0
        self._answered = dt_util.utcnow()  # the last good poll; a start or a resume counts as one
        self._lifetime = LifetimeGuard(RATED_WATTS[entry.data[CONF_MODEL]])
        self._today = TodayGuard()
        self.gaps = GapTracker()
        self._filling: asyncio.Task[None] | None = None  # the outage fill running beside the polls
        self.optional = OptionalReads(hass, entry, client)
        self._extras: asyncio.Task[None] | None = None  # the optional reads running beside the polls

    @property
    def device_info(self) -> DeviceInfo:
        """The inverter's device page, shared by every platform."""
        return device_info(self.config_entry, self.client.serial)

    @callback
    def on_advert(self, info: BluetoothServiceInfoBleak) -> None:
        """Note a connectable advert, and retry at once when a failed poll left the link down."""
        if not info.connectable:
            return
        self.client.adverts.heard()
        if self.client.link_down and not self.last_update_success and not self.client.paused:
            # Not eager: HA stores the advert only after this callback returns.
            self.config_entry.async_create_background_task(
                self.hass, self.async_request_refresh(), name=f"{self.name} advert refresh", eager_start=False
            )

    async def async_set_paused(self, paused: bool) -> None:
        """Release the inverter for another app, or take polling up again on the next advert."""
        if not paused and not self.client.paused:
            return  # nothing to resume, and the night interval must stay
        self.hass.config_entries.async_update_entry(self.config_entry, options={**self.config_entry.options, CONF_PAUSED: paused})
        if paused:
            self.update_interval = None
            await self.client.async_pause()
            self.last_update_success = False
            clear_unreachable(self.hass, self.config_entry)
        else:
            self._answered = dt_util.utcnow()
            self.client.resume()
            self.optional.reset()
            self.update_interval = timedelta(seconds=POLL_INTERVAL_SECONDS)
            # Not eager: the service call must not wait for a connect.
            self.config_entry.async_create_background_task(
                self.hass, self.async_refresh(), name=f"{self.name} resume refresh", eager_start=False
            )
        _LOGGER.debug("%s %s", "Paused" if paused else "Resumed", self.name)
        self.async_update_listeners()

    def seed_lifetime(self, value: int) -> None:
        """Continue the lifetime guard from the value stored before a restart."""
        self._lifetime.seed(value)

    def seed_today(self, value: int) -> None:
        """Continue today's guard from the value stored before a restart."""
        self._today.seed(value)

    def _asleep_seconds(self) -> int:
        """The wait while the inverter sleeps: longer with the sun down, but ending at sunrise."""
        if sun.is_up(self.hass):
            return SLOW_POLL_SECONDS
        to_sunrise = sun.get_astral_event_next(self.hass, SUN_EVENT_SUNRISE) - dt_util.utcnow()
        return max(SLOW_POLL_SECONDS, min(NIGHT_POLL_SECONDS, int(to_sunrise.total_seconds())))

    def _note_failure(self) -> None:
        """Raise a repair issue once the inverter has been silent for too long, unless it is paused."""
        if not self.client.paused and dt_util.utcnow() - self._answered >= timedelta(seconds=UNREACHABLE_SECONDS):
            raise_unreachable(self.hass, self.config_entry)

    async def _async_update_data(self) -> InverterData:
        try:
            answers = await self.client.async_read(self._keys)
        # BleakError subclasses, so they are caught first.
        except (BleakNotFoundError, BleakOutOfConnectionSlotsError, TimeoutError) as err:
            self._note_failure()
            if self.client.paused:
                key = "paused"
            elif str(err):
                key = "unreachable"
            else:
                key = "no_answer"
            raise UpdateFailedUnreachable(
                translation_domain=DOMAIN, translation_key=key, translation_placeholders={"reason": str(err)}
            ) from err
        except (BleakError, ProtocolError) as err:
            self._note_failure()
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="read_failed", translation_placeholders={"reason": str(err)}
            ) from err
        self._answered = dt_util.utcnow()
        clear_unreachable(self.hass, self.config_entry)
        data = InverterData.from_answers(answers)
        # Only the inverter's own AC-power NAK means asleep, never 0 W or the sun.
        self._nak_streak = self._nak_streak + 1 if data.ac_power is None else 0
        seconds = self._asleep_seconds() if self._nak_streak >= NAK_BACKOFF_COUNT else POLL_INTERVAL_SECONDS
        if self.update_interval != timedelta(seconds=seconds):
            self.update_interval = timedelta(seconds=seconds)
            _LOGGER.debug("Polling %s every %s s", self.name, seconds)
        last = self.data_or_none
        # Not night yet: a stray NAK must not blank the live readings.
        if 0 < self._nak_streak < NAK_BACKOFF_COUNT and self.last_update_success and last is not None:
            data = data.with_live_from(last)
        read = data.lifetime_energy
        lifetime = self._lifetime.check(read, dt_util.utcnow())
        if read is not None and read == lifetime:
            self.gaps.note(read, dt_util.utcnow())
        elif read is not None:
            self.gaps.doubt()
        data = replace(data, lifetime_energy=lifetime, today_energy=self._today.check(data.today_energy))
        self._start_optional()
        self._start_fill()
        return data

    def _start_optional(self) -> None:
        """Run the optional reads beside the poll, so a slow one never holds back the live readings."""
        if self._extras is None or self._extras.done():
            self._extras = self.config_entry.async_create_background_task(
                self.hass, self._read_optional(awake=self._nak_streak == 0), name=f"{self.name} optional reads"
            )

    async def _read_optional(self, awake: bool) -> None:
        events, zigbee, firmware = self.optional.events, self.optional.zigbee, self.optional.installed_firmware
        await self.optional.async_poll(awake=awake)
        # Each log or ZigBee read stores a new object. With nothing new, the poll's own update is enough.
        new = self.optional.events is not events or self.optional.zigbee is not zigbee
        if new or self.optional.installed_firmware != firmware:
            self.async_update_listeners()

    def _start_fill(self) -> None:
        """Fill settled outages outside the poll: the curve read and a busy recorder can take minutes."""
        if self._filling and not self._filling.done():
            return  # first: an outage being filled now must not expire meanwhile
        now = dt_util.utcnow()
        expired, gaps = self.gaps.expired(now), self.gaps.settled(now)
        if "recorder" not in self.hass.config.components:
            return
        from .backfill import report_unfilled  # needs the recorder's own packages

        for gap in expired:
            _LOGGER.warning("Not filling the outage of %s %s: the inverter's curve no longer covers it", self.name, gap.span)
            report_unfilled(self.hass, self.config_entry, self.client.serial, gap)
        if not gaps:
            return
        self._filling = self.config_entry.async_create_background_task(self.hass, self._fill(gaps), name=f"{self.name} fill")

    async def _fill(self, gaps: list[Gap]) -> None:
        from .backfill import async_fill_gaps  # needs the recorder's own packages

        samples = await self.optional.async_read_curve()
        if samples is None:
            return
        again = await async_fill_gaps(self.hass, self.config_entry, self.client.serial, gaps, samples, dt_util.utcnow())
        self.gaps.filled(gaps, again)
