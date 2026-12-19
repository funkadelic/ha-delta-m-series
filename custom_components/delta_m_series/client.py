"""BLE link to one inverter: lazy connect, serial read first, allowlisted reads only."""

import asyncio
import contextlib
import logging
import time
from collections.abc import Sequence
from datetime import datetime
from functools import partial
from typing import Any

from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, BleakNotFoundError
from homeassistant.core import CALLBACK_TYPE, HomeAssistant
from homeassistant.helpers.event import async_call_later

from .adverts import AdvertWatch
from .connect import async_find_device, async_open_link, hide_addresses
from .const import (
    CLIENT_IDLE_DISCONNECT_SECONDS,
    CONNECT_BUDGET_SECONDS,
    READ_BUDGET_SECONDS,
    REQUEST_TIMEOUT_SECONDS,
)
from .protocol import (
    CURVE_READS,
    NOTIFY_UUID,
    READS,
    SERIAL_NUMBER,
    WRITE_UUID,
    Answers,
    FrameAssembler,
    ProtocolError,
    Read,
    ValueNotAvailable,
    parse_reply,
)

_LOGGER = logging.getLogger(__name__)

BY_KEY = {read.key: read for read in READS}


class LinkDown(BleakError):
    """The link went down, or a pause began, while an optional read waited for its turn."""


class DeltaClient:
    """One inverter's BLE link; connects on demand and replaces a dead link."""

    def __init__(self, hass: HomeAssistant, address: str, name: str, serial: str, suffix: str, paused: bool = False) -> None:
        self.serial = serial
        self._suffix = suffix
        self._hass = hass
        self._address = address
        self._name = name  # for log lines, which users paste into public issues
        self._lock = asyncio.Lock()
        self._client: BleakClientWithServiceCache | None = None
        self._assembler = FrameAssembler()
        self._pending: asyncio.Future[bytes] | None = None
        self._requested: BleakClientWithServiceCache | None = None  # the link the latest request went out on
        self._cancel_idle: CALLBACK_TYPE | None = None
        self._reading: asyncio.Task[Any] | None = None  # the read a stop may cancel
        self._stopped = False
        self._paused = paused  # set by the pause switch: reads are refused until it is cleared
        self.adverts = AdvertWatch()
        self.link_count = 0  # verified links so far; a change means a new connection

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def link_down(self) -> bool:
        """Nothing is connected and no read is trying to connect."""
        return self._client is None and not self._lock.locked()

    async def async_read(self, keys: Sequence[str], *, connect: bool = True) -> Answers:
        """Read allowlisted keys in order; a failed read drops the link. With connect=False, LinkDown means nothing was read."""
        return await self._read([BY_KEY[key] for key in keys], connect)

    async def async_read_curve(self) -> Answers:
        """Select the stored power curve's window and read it on a live link, in the app's order."""
        return await self._read(CURVE_READS, connect=False)

    async def _read(self, reads: Sequence[Read[object]], connect: bool) -> Answers:
        async with self._lock:
            # Checked under the lock: a poll ahead in the queue may have dropped the link.
            if not connect and (self._paused or self._client is None or not self._client.is_connected):
                raise LinkDown("link down")
            if self._stopped:
                raise BleakError("client stopped")
            if self._paused:
                raise BleakNotFoundError("paused")
            self._stop_idle_timer()
            self._reading = asyncio.current_task()
            try:
                client = await self._connected()
                deadline = time.monotonic() + READ_BUDGET_SECONDS
                return Answers({read.key: await self._request(client, read, deadline) for read in reads})
            except (Exception, asyncio.CancelledError) as err:
                self._reading = None  # the link is closing: a stop waits, since cancelling would leave it open
                await self._drop()
                hide_addresses(err)
                raise err from None  # the cause repeats the addresses in debug tracebacks
            finally:
                self._reading = None
                if self._client is not None:
                    self._cancel_idle = async_call_later(self._hass, CLIENT_IDLE_DISCONNECT_SECONDS, self._idle_expired)

    async def async_stop(self) -> None:
        """End a running read, whoever started it, and disconnect for good so the inverter's single slot is free."""
        self._stopped = True
        await self._release()

    async def async_pause(self) -> None:
        """Refuse reads from now on, end a running one and free the inverter's single slot."""
        self._paused = True
        await self._release()

    def resume(self) -> None:
        """Accept reads again after a pause."""
        self._paused = False

    async def _release(self) -> None:
        if self._reading not in (None, asyncio.current_task()):
            self._reading.cancel()
        async with self._lock:
            await self._drop()

    async def _idle_expired(self, _now: datetime) -> None:
        """Release a link nobody has read for a while, freeing the inverter's single slot."""
        self._cancel_idle = None
        if self._lock.locked():
            return  # the running read re-arms the timer
        async with self._lock:
            if self._client is not None and self._client.is_connected:
                _LOGGER.debug("Disconnected from %s after %s s idle", self._name, CLIENT_IDLE_DISCONNECT_SECONDS)
                await self._drop()

    def _stop_idle_timer(self) -> None:
        if self._cancel_idle is not None:
            self._cancel_idle()
            self._cancel_idle = None

    async def _connected(self) -> BleakClientWithServiceCache:
        if self._client is not None and self._client.is_connected:
            return self._client
        device = await async_find_device(self._hass, self._address, self.adverts)
        _LOGGER.debug("Connecting to %s", self._name)
        async with asyncio.timeout(CONNECT_BUDGET_SECONDS):
            started = time.monotonic()
            client, connected = await async_open_link(device, self._address, self._name, self._on_disconnect)
            try:
                # The inverter drops a link whose first request is not the serial read.
                await client.start_notify(NOTIFY_UUID, partial(self._on_notify, client))
                serial = await self._request(client, SERIAL_NUMBER)
                if not serial:
                    raise ProtocolError("inverter sent no serial number")
                if self.serial and serial != self.serial:
                    raise ProtocolError(f"expected the serial ending {self.serial[-4:]}, read another ending {serial[-4:]}")
                if not serial.endswith(self._suffix):
                    raise ProtocolError(f"serial ending {serial[-4:]} does not match advertised suffix {self._suffix}")
            except BaseException:
                # Never leave a link whose serial was not verified for a later read to reuse.
                self._reading = None  # as in _read: a stop waits for the close
                await self._disconnect(client)
                raise
        _LOGGER.debug(
            "Connected to %s in %.2f s, serial read in %.0f ms",
            self._name,
            connected - started,
            (time.monotonic() - connected) * 1000,
        )
        self._client = client
        self.link_count += 1
        self.serial = serial
        return client

    async def _request[T](self, client: BleakClientWithServiceCache, read: Read[T], deadline: float = float("inf")) -> T | None:
        self._assembler.reset()
        self._requested = client
        self._pending = asyncio.get_running_loop().create_future()
        try:
            # One budget for the whole poll, still capped per request.
            async with asyncio.timeout(max(0.0, min(REQUEST_TIMEOUT_SECONDS, deadline - time.monotonic()))):
                await client.write_gatt_char(WRITE_UUID, read.request, response=False)
                frame = await self._pending
        finally:
            if self._pending.done() and not self._pending.cancelled():
                self._pending.exception()  # mark a drop's error as seen when the write raised first
            self._pending = None
        try:
            return read.decode(parse_reply(read.request, frame))
        except ValueNotAvailable:
            return None

    def _on_notify(self, client: BleakClientWithServiceCache, _char: BleakGATTCharacteristic, data: bytearray) -> None:
        pending = self._pending
        if client is not self._requested or pending is None or pending.done():
            return  # nothing waits on this link: a stray notification, or a late one from a replaced link
        try:
            frame = self._assembler.feed(bytes(data))
        except ProtocolError as err:
            pending.set_exception(err)
            return
        if frame is not None:
            pending.set_result(frame)

    def _on_disconnect(self, up: list[float], client: BleakClientWithServiceCache) -> None:
        if client.is_connected:
            return  # late, from an earlier attempt: a retried connect reuses the client object
        self.adverts.forget(up[0])
        if client is self._client:
            self._client = None
        if client is self._requested and self._pending is not None and not self._pending.done():
            self._pending.set_exception(BleakError("inverter disconnected"))

    async def _drop(self) -> None:
        self._stop_idle_timer()
        client, self._client = self._client, None
        if client is not None:
            await self._disconnect(client)

    async def _disconnect(self, client: BleakClientWithServiceCache) -> None:
        with contextlib.suppress(BleakError, TimeoutError):
            await client.disconnect()
