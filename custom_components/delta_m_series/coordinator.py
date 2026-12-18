"""Polling coordinator for one inverter."""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime, timedelta
from typing import Any

from bleak.exc import BleakError
from bleak_retry_connector import BleakNotFoundError, BleakOutOfConnectionSlotsError
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import SUN_EVENT_SUNRISE
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, sun
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed, UpdateFailedUnreachable
from homeassistant.util import dt as dt_util

from .client import DeltaClient
from .const import (
    CONF_MODEL,
    CONF_PAUSED,
    CURVE_RETRY_SECONDS,
    DOMAIN,
    EVENT_LOG_KEYS,
    EVENT_LOG_SECONDS,
    EXTRA_RETRY_SECONDS,
    FIRMWARE_KEYS,
    FIRMWARE_PLACEHOLDER,
    FIRMWARE_PLACEHOLDER_POLLS,
    FIRMWARE_RETRY_SECONDS,
    LIVE_KEYS,
    MODEL_KEYS,
    NAK_BACKOFF_COUNT,
    NIGHT_POLL_SECONDS,
    POLL_INTERVAL_SECONDS,
    RATED_WATTS,
    SLOW_POLL_SECONDS,
    ZIGBEE_KEYS,
    ZIGBEE_SECONDS,
)
from .data import InverterData, device_info
from .event_log import decode_log
from .firmware import firmware_line, replaces
from .gaps import Gap, GapTracker
from .guards import LifetimeGuard, TodayGuard
from .power_curve import CURVE_KEYS, CURVE_PARTS, decode_curve
from .protocol import ProtocolError

_LOGGER = logging.getLogger(__name__)

type DeltaConfigEntry = ConfigEntry[DeltaCoordinator]
type Reader = Callable[[], Awaitable[dict[str, Any]]]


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
        self._lifetime = LifetimeGuard(RATED_WATTS[entry.data[CONF_MODEL]])
        self._today = TodayGuard()
        self.gaps = GapTracker()
        self._filling: asyncio.Task[None] | None = None  # the outage fill running beside the polls
        self._firmware: dict[str, str] = {}  # versions answered on the current link
        self._firmware_link = 0
        self._placeholders: dict[str, int] = {}  # consecutive awake polls each version answered the placeholder
        self._firmware_retry_at: datetime | None = None  # after a failed read, no new ask before this
        self.events: list[dict[str, Any]] | None = None  # the event log, newest first; None until it is read
        self.zigbee: dict[str, Any] = {}  # the last ZigBee read
        self._due: dict[str, datetime] = {}  # next read of each extra group, by its first key
        self._failing: set[str] = set()  # extra groups whose last read failed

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
        else:
            self.client.resume()
            self._due, self._failing, self._firmware_retry_at, self.zigbee = {}, set(), None, {}  # nothing from before counts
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

    async def _async_update_data(self) -> InverterData:
        try:
            values = await self.client.async_read(self._keys)
        # BleakError subclasses, so they are caught first.
        except (BleakNotFoundError, BleakOutOfConnectionSlotsError, TimeoutError) as err:
            key = "paused" if self.client.paused else "unreachable" if str(err) else "no_answer"
            raise UpdateFailedUnreachable(
                translation_domain=DOMAIN, translation_key=key, translation_placeholders={"reason": str(err)}
            ) from err
        except (BleakError, ProtocolError) as err:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="read_failed", translation_placeholders={"reason": str(err)}
            ) from err
        # Only the inverter's own AC-power NAK means asleep, never 0 W or the sun.
        self._nak_streak = self._nak_streak + 1 if values["ac_power"] is None else 0
        seconds = self._asleep_seconds() if self._nak_streak >= NAK_BACKOFF_COUNT else POLL_INTERVAL_SECONDS
        if self.update_interval != timedelta(seconds=seconds):
            self.update_interval = timedelta(seconds=seconds)
            _LOGGER.debug("Polling %s every %s s", self.name, seconds)
        last = self.data_or_none
        # Not night yet: a stray NAK must not blank the live readings.
        if 0 < self._nak_streak < NAK_BACKOFF_COUNT and self.last_update_success and last is not None:
            values.update((key, getattr(last, key)) for key in LIVE_KEYS)
        read = values["lifetime_energy"]
        values["lifetime_energy"] = self._lifetime.check(read, dt_util.utcnow())
        if read is not None and read == values["lifetime_energy"]:
            self.gaps.note(read, dt_util.utcnow())
        elif read is not None:
            self.gaps.doubt()
        values["today_energy"] = self._today.check(values["today_energy"])
        data = InverterData(**values)
        await self._read_firmware()
        await self._read_events()
        await self._read_zigbee()
        self._start_fill()
        return data

    async def _read_firmware(self) -> None:
        """Ask for the versions not answered on this link yet; a failure never fails the poll."""
        counts, self._placeholders = self._placeholders, {}  # only an unbroken run of placeholders is kept
        if self.client.link_down:
            return  # reconnecting here would hold back the readings just taken
        if self.client.link_count != self._firmware_link:
            self._firmware_link = self.client.link_count
            self._firmware, counts = {}, {}
        missing = [key for key in FIRMWARE_KEYS if key not in self._firmware]
        if not missing or (self._firmware_retry_at is not None and dt_util.utcnow() < self._firmware_retry_at):
            return
        try:
            answers = await self.client.async_read(missing)
        except Exception as err:
            _LOGGER.debug("Firmware read from %s failed: %s", self.name, err)
            self._firmware_retry_at = dt_util.utcnow() + timedelta(seconds=FIRMWARE_RETRY_SECONDS)
            return
        self._firmware_retry_at = None
        _LOGGER.debug("Firmware of %s: %s", self.name, answers)
        if self._nak_streak == 0:
            self._placeholders = {key: counts.get(key, 0) + 1 for key, value in answers.items() if value == FIRMWARE_PLACEHOLDER}
        for key, value in answers.items():
            if value and (value != FIRMWARE_PLACEHOLDER or self._placeholders.get(key, 0) >= FIRMWARE_PLACEHOLDER_POLLS):
                self._firmware[key] = value
        self.publish_firmware()

    async def _read_events(self) -> None:
        """Refresh the event log once an hour."""
        answers = await self._read_extra(EVENT_LOG_KEYS, EVENT_LOG_SECONDS)
        if answers and all(answers.values()):  # with half the log missing, the last list is the better one
            entries = [entry for key in EVENT_LOG_KEYS for entry in decode_log(answers[key])]
            # One repeated byte is taken as an empty slot; any other unreadable entry is still an event.
            self.events = [entry for entry in entries if len(set(entry["raw"].split())) > 1]

    async def _read_zigbee(self) -> None:
        """Refresh the ZigBee link state; a second failure in a row clears it, since it may be wrong by then."""
        answers = await self._read_extra(ZIGBEE_KEYS, ZIGBEE_SECONDS)
        if answers is not None:
            self.zigbee = answers

    def _start_fill(self) -> None:
        """Fill settled outages outside the poll: the curve read and a busy recorder can take minutes."""
        gaps = self.gaps.settled(dt_util.utcnow())  # first: this also drops the outages the curve no longer covers
        if not gaps or "recorder" not in self.hass.config.components or (self._filling and not self._filling.done()):
            return
        self._filling = self.config_entry.async_create_background_task(self.hass, self._fill(gaps), name=f"{self.name} fill")

    async def _fill(self, gaps: list[Gap]) -> None:
        from .backfill import async_fill_gaps  # needs the recorder's own packages

        answers = await self._read_extra(CURVE_KEYS, CURVE_RETRY_SECONDS, self.client.async_read_curve)
        if not answers or None in answers.values():
            return  # asked again later, until the gap has left the curve
        try:
            samples = decode_curve(answers[key] for key in CURVE_PARTS)
        except ProtocolError as err:
            _LOGGER.debug("Power curve of %s: %s", self.name, err)
            return
        self.gaps.filled(gaps, await async_fill_gaps(self.hass, self.name, self.client.serial, gaps, samples, dt_util.utcnow()))

    async def _read_extra(self, keys: Sequence[str], seconds: int, read: Reader | None = None) -> dict[str, Any] | None:
        """Read keys on a live link: None keeps the old values, empty means it keeps failing. Never fails the poll."""
        now = dt_util.utcnow()
        if self.client.link_down or now < self._due.get(keys[0], now):
            return None
        self._due[keys[0]] = now + timedelta(seconds=seconds)
        try:
            answers = await (read() if read else self.client.async_read(keys))
        except Exception as err:
            _LOGGER.debug("Read of %s from %s failed: %s", keys[0], self.name, err)
            repeated = keys[0] in self._failing
            self._failing.add(keys[0])
            self._due[keys[0]] = now + timedelta(seconds=EXTRA_RETRY_SECONDS if repeated else ZIGBEE_SECONDS)
            return {} if repeated else None
        self._failing.discard(keys[0])
        return answers

    def publish_firmware(self) -> None:
        """Put the firmware line on the device page, once the device exists."""
        line = firmware_line(*(self._firmware.get(key) for key in FIRMWARE_KEYS))
        registry = dr.async_get(self.hass)
        device = registry.async_get_device_by_identifier((DOMAIN, self.client.serial), self.config_entry.entry_id)
        if device is not None and replaces(line, device.sw_version):
            registry.async_update_device(device.id, sw_version=line)
