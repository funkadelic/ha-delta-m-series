"""Reads beside the poll: firmware, event log, ZigBee link and power curve. None of them can fail a poll."""

import logging
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util

from .client import DeltaClient, LinkDown
from .const import (
    CURVE_RETRY_SECONDS,
    DOMAIN,
    EVENT_LOG_KEYS,
    EVENT_LOG_RETRY_SECONDS,
    EVENT_LOG_SECONDS,
    EXTRA_RETRY_SECONDS,
    FIRMWARE_KEYS,
    FIRMWARE_PLACEHOLDER,
    FIRMWARE_PLACEHOLDER_POLLS,
    FIRMWARE_RETRY_SECONDS,
    ZIGBEE_KEYS,
    ZIGBEE_SECONDS,
)
from .event_log import decode_log
from .firmware import firmware_line, replaces
from .power_curve import CURVE_KEYS, decode_curve
from .protocol import CURVE_PART_READS, EVENT_LOG_READS, FIRMWARE_READS, Answers, ProtocolError

_LOGGER = logging.getLogger(__name__)

type Reader = Callable[[], Awaitable[Answers]]


class OptionalReads:
    """The optional reads of one inverter, and when each group is asked next."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry[Any], client: DeltaClient) -> None:
        self.hass = hass
        self.config_entry = entry
        self.client = client
        self.name = entry.title
        self._firmware: dict[str, str] = {}  # versions answered on the current link
        self._firmware_link = 0
        self._placeholders: dict[str, int] = {}  # consecutive awake polls each version answered the placeholder
        self.events: list[dict[str, Any]] | None = None  # the event log, newest first; None until it is read
        self.zigbee = Answers()  # the last ZigBee read
        self._due: dict[str, datetime] = {}  # next read of each group, by its first key
        self._failing: set[str] = set()  # groups whose last read failed; firmware always waits the same

    def reset(self) -> None:
        """Make every group due again after a pause; nothing from before counts."""
        self._due, self._failing, self.zigbee = {}, set(), Answers()

    async def async_poll(self, *, awake: bool) -> None:
        """Read what is due on the link the poll just used; `awake` means AC power answered in that poll."""
        await self._read_firmware(awake)
        await self._read_events()
        await self._read_zigbee()

    async def _read_firmware(self, awake: bool) -> None:
        """Ask for the versions not answered on this link yet; a failure never fails the poll."""
        counts, self._placeholders = self._placeholders, {}  # only an unbroken run of placeholders is kept
        if self.client.link_down:
            return  # reconnecting here would hold back the readings just taken
        if self.client.link_count != self._firmware_link:
            self._firmware_link = self.client.link_count
            self._firmware, counts = {}, {}
        missing = [key for key in FIRMWARE_KEYS if key not in self._firmware]
        if not missing or not self._is_due(FIRMWARE_KEYS, dt_util.utcnow()):
            return
        try:
            answers = await self.client.async_read(missing, connect=False)
        except LinkDown:
            return
        except Exception as err:
            _LOGGER.debug("Firmware read from %s failed: %s", self.name, err)
            self._due[FIRMWARE_KEYS[0]] = dt_util.utcnow() + timedelta(seconds=FIRMWARE_RETRY_SECONDS)
            return
        self._due.pop(FIRMWARE_KEYS[0], None)
        _LOGGER.debug("Firmware of %s: %s", self.name, answers)
        if awake:
            self._placeholders = {key: counts.get(key, 0) + 1 for key, value in answers.items() if value == FIRMWARE_PLACEHOLDER}
        for read in FIRMWARE_READS:
            value = answers.value(read)
            if value and (value != FIRMWARE_PLACEHOLDER or self._placeholders.get(read.key, 0) >= FIRMWARE_PLACEHOLDER_POLLS):
                self._firmware[read.key] = value
        self.publish_firmware()

    def publish_firmware(self) -> None:
        """Put the firmware line on the device page, once the device exists."""
        line = firmware_line(*(self._firmware.get(key) for key in FIRMWARE_KEYS))
        registry = dr.async_get(self.hass)
        device = registry.async_get_device_by_identifier((DOMAIN, self.client.serial), self.config_entry.entry_id)
        if device is not None and replaces(line, device.sw_version):
            registry.async_update_device(device.id, sw_version=line)

    @property
    def installed_firmware(self) -> str | None:
        """The system version from the device page, which outlives restarts and nights."""
        registry = dr.async_get(self.hass)
        device = registry.async_get_device_by_identifier((DOMAIN, self.client.serial), self.config_entry.entry_id)
        return device.sw_version.partition(" ")[0] if device is not None and device.sw_version else None

    async def _read_events(self) -> None:
        """Refresh the event log once an hour."""
        answers = await self._read_extra(EVENT_LOG_KEYS, EVENT_LOG_SECONDS, EVENT_LOG_RETRY_SECONDS)
        logs = [log for read in EVENT_LOG_READS if answers and (log := answers.value(read))]
        if len(logs) == len(EVENT_LOG_READS):  # with half the log missing, the last list is the better one
            entries = [entry for log in logs for entry in decode_log(log)]
            # One repeated byte is taken as an empty slot; any other unreadable entry is still an event.
            self.events = [entry for entry in entries if len(set(entry["raw"].split())) > 1]

    async def _read_zigbee(self) -> None:
        """Refresh the ZigBee link state; a second failure in a row clears it, since it may be wrong by then."""
        answers = await self._read_extra(ZIGBEE_KEYS, ZIGBEE_SECONDS, ZIGBEE_SECONDS)
        if answers is not None:
            self.zigbee = answers

    async def async_read_curve(self) -> list[int] | None:
        """The stored power curve, or None when it is not due or not complete."""
        answers = await self._read_extra(CURVE_KEYS, CURVE_RETRY_SECONDS, CURVE_RETRY_SECONDS, self.client.async_read_curve)
        if not answers or None in answers.values():
            return None  # asked again later, until the gap has left the curve
        try:
            return decode_curve(answers.value(read) or b"" for read in CURVE_PART_READS)
        except ProtocolError as err:
            _LOGGER.debug("Power curve of %s: %s", self.name, err)
            return None

    def _is_due(self, keys: Sequence[str], now: datetime) -> bool:
        return now >= self._due.get(keys[0], now)

    async def _read_extra(self, keys: Sequence[str], seconds: int, retry: int, read: Reader | None = None) -> Answers | None:
        """Read keys on a live link: None keeps the old values, empty means it keeps failing. Never fails the poll."""
        now = dt_util.utcnow()
        if self.client.link_down or not self._is_due(keys, now):
            return None
        try:
            answers = await (read() if read else self.client.async_read(keys, connect=False))
        except LinkDown:
            return None  # not this group's failure: it stays due for the next poll
        except Exception as err:
            _LOGGER.debug("Read of %s from %s failed: %s", keys[0], self.name, err)
            repeated = keys[0] in self._failing
            self._failing.add(keys[0])
            self._due[keys[0]] = now + timedelta(seconds=EXTRA_RETRY_SECONDS if repeated else retry)
            return Answers() if repeated else None
        self._due[keys[0]] = now + timedelta(seconds=seconds)
        self._failing.discard(keys[0])
        return answers
