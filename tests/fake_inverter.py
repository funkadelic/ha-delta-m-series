"""A fake inverter behind the BLE client: replies, drops and faults, in 20-byte notifications."""

import asyncio
from collections.abc import Callable
from typing import Any

from bleak.exc import BleakError

from custom_components.delta_m_series.protocol import CURVE_READS, READS, WRITE_UUID

from .captured import (
    CODE_REPLIES,
    EVENT_LOG_REPLIES,
    EXTRA_REPLIES,
    FIRMWARE_REPLIES,
    M4_DAY_REPLIES,
    M4_PV_REPLIES,
    SERIAL_REPLY,
)

_ALL_READS = (*READS, *CURVE_READS)


class FakeBleakClient:
    """Answers allowlisted reads the way the inverter does, in 20-byte notifications."""

    def __init__(self, inverter: FakeInverter, disconnected_callback: Callable[[Any], None] | None) -> None:
        self.is_connected = True
        self.writes: list[bytes] = []
        self._inverter = inverter
        self._disconnected = disconnected_callback
        self._notify: Callable[[Any, bytearray], None] | None = None

    async def start_notify(self, _char: str, callback: Callable[[Any, bytearray], None]) -> None:
        self._notify = callback

    async def write_gatt_char(self, char: str, data: bytes, response: bool) -> None:
        if not self.is_connected:
            raise BleakError("not connected")
        assert char == WRITE_UUID
        assert response is False
        keys = [read.key for read in _ALL_READS if read.request == data]
        assert keys, f"write is not an allowlisted read: {data.hex(' ')}"
        key = keys[self.writes.count(data) % len(keys)]  # the curve reads repeat one request
        self.writes.append(data)
        if key in self._inverter.errors:
            raise self._inverter.errors[key]
        if key == self._inverter.drop_on:
            self._inverter.drop()
            if self._inverter.drop_raises:
                raise BleakError("disconnected while writing")
            return
        if (reply := self._inverter.replies[key]) is not None:
            raw = bytes.fromhex(reply)
            size = self._inverter.fragment_size
            fragments = self._inverter.fault(key, [raw[start : start + size] for start in range(0, len(raw), size)])
            for fragment in fragments:
                if self._inverter.held is None:
                    asyncio.get_running_loop().call_soon(self._deliver, fragment)
                else:
                    self._inverter.held.append((self, fragment))

    def _deliver(self, fragment: bytes) -> None:
        assert self._notify is not None
        self._notify(None, bytearray(fragment))

    def notify(self, reply: str) -> None:
        """Deliver raw notification bytes at once, for stray-frame and junk tests."""
        self._deliver(bytes.fromhex(reply))

    async def disconnect(self) -> None:
        self.is_connected = False
        if self._disconnected is not None:
            self._disconnected(self)


class FakeInverter:
    """Replaces establish_connection; records every connection and what was written to it."""

    def __init__(self) -> None:
        self.replies: dict[str, str | None] = {
            "serial_number": SERIAL_REPLY,
            **FIRMWARE_REPLIES,
            **M4_DAY_REPLIES,
            **M4_PV_REPLIES,
            **CODE_REPLIES,
            **EVENT_LOG_REPLIES,
            **EXTRA_REPLIES,
        }
        self.errors: dict[str, Exception] = {}
        self.connect_error: Exception | None = None
        self.drop_on: str | None = None  # drop the link as this read is written
        self.drop_raises = False  # the write that drops the link also raises
        self.fragment_size = 20
        self.fault: Callable[[str, list[bytes]], list[bytes]] = lambda _key, fragments: fragments  # damage one reply
        self.held: list[tuple[FakeBleakClient, bytes]] | None = None  # when a list, notifications wait here
        self.clients: list[FakeBleakClient] = []
        self.connect_addresses: list[str] = []
        self.max_attempts: list[int] = []
        self.retry_addresses: list[str] = []  # address the retry device callback resolves
        self.while_connecting: Callable[[], None] = lambda: None  # runs before the link comes up

    @property
    def connections(self) -> list[list[bytes]]:
        return [client.writes for client in self.clients]

    async def establish(
        self,
        _client_class: type,
        device: Any,
        _name: str,
        disconnected_callback: Callable[[Any], None] | None = None,
        max_attempts: int = 4,
        **_kwargs: Any,
    ) -> FakeBleakClient:
        self.connect_addresses.append(device.address)
        self.max_attempts.append(max_attempts)
        if (callback := _kwargs.get("ble_device_callback")) is not None:
            self.retry_addresses.append(callback().address)
        self.while_connecting()
        if self.connect_error is not None:
            raise self.connect_error
        client = FakeBleakClient(self, disconnected_callback)
        self.clients.append(client)
        return client

    def release(self) -> None:
        """Deliver every held notification now, each on the link it was sent on."""
        assert self.held is not None
        held, self.held = self.held, []
        for client, fragment in held:
            client._deliver(fragment)

    def drop(self) -> None:
        """The inverter drops the current link."""
        client = self.clients[-1]
        client.is_connected = False
        if client._disconnected is not None:
            client._disconnected(client)
