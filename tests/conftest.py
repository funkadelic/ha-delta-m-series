"""Shared fixtures: a fake inverter behind the BLE client, and entry and poll helpers."""

import asyncio
from collections.abc import Callable, Generator
from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from bleak.exc import BleakError
from bluetooth_data_tools import monotonic_time_coarse
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.components.bluetooth import (
    generate_advertisement_data,
    generate_ble_device,
    inject_bluetooth_service_info_bleak,
    patch_all_discovered_devices,
)

from custom_components.delta_m_series.const import CONF_KEY, CONF_MODEL, DOMAIN, POLL_INTERVAL_SECONDS
from custom_components.delta_m_series.protocol import READS, WRITE_UUID

from .captured import M4_DAY_REPLIES, SERIAL, SERIAL_REPLY

ADDRESS = "AA:BB:CC:DD:EE:01"
NEW_ADDRESS = "AA:BB:CC:DD:EE:02"
KEY = "M4-7890"
MODEL = "M4-TL-US"
TITLE = "M4-TL-US 7890"
NAME = "M4-TL-US  SN: 7890"  # two spaces, as the inverters advertise

_KEY_BY_REQUEST = {read.request: read.key for read in READS}


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations: None) -> None:
    """Let HA load the integration from custom_components."""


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
        assert data in _KEY_BY_REQUEST, f"write is not an allowlisted read: {data.hex(' ')}"
        key = _KEY_BY_REQUEST[data]
        self.writes.append(data)
        if key in self._inverter.errors:
            raise self._inverter.errors[key]
        if key == self._inverter.drop_on:
            self._inverter.drop()
            return
        if (reply := self._inverter.replies[key]) is not None:
            raw = bytes.fromhex(reply)
            for start in range(0, len(raw), 20):
                asyncio.get_running_loop().call_soon(self._deliver, raw[start : start + 20])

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
        self.replies: dict[str, str | None] = {"serial_number": SERIAL_REPLY, **M4_DAY_REPLIES}
        self.errors: dict[str, Exception] = {}
        self.connect_error: Exception | None = None
        self.drop_on: str | None = None  # drop the link as this read is written
        self.clients: list[FakeBleakClient] = []
        self.connect_addresses: list[str] = []
        self.max_attempts: list[int] = []
        self.retry_addresses: list[str] = []  # address the retry device callback resolves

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
        if self.connect_error is not None:
            raise self.connect_error
        client = FakeBleakClient(self, disconnected_callback)
        self.clients.append(client)
        return client

    def drop(self) -> None:
        """The inverter drops the current link."""
        client = self.clients[-1]
        client.is_connected = False
        if client._disconnected is not None:
            client._disconnected(client)


@pytest.fixture
def fake_inverter(freezer: FrozenDateTimeFactory, enable_bluetooth: None) -> Generator[FakeInverter]:
    # Freeze first: bluetooth's expiry timers would otherwise fall due the moment time freezes.
    inverter = FakeInverter()
    # HA forgets unlisted devices every 300 s, which would race a 300 s poll.
    heard = [generate_ble_device(address=address, name=NAME) for address in (ADDRESS, NEW_ADDRESS)]
    with (
        patch("custom_components.delta_m_series.client.establish_connection", inverter.establish),
        patch_all_discovered_devices(heard),
    ):
        yield inverter


def inject_advert(hass: HomeAssistant, address: str = ADDRESS, name: str = NAME) -> None:
    """Make HA hear a connectable advert, so the address resolves to a BLEDevice."""
    inject_bluetooth_service_info_bleak(
        hass,
        BluetoothServiceInfoBleak(
            name=name,
            address=address,
            rssi=-60,
            manufacturer_data={},
            service_data={},
            service_uuids=[],
            source="local",
            device=generate_ble_device(address=address, name=name),
            advertisement=generate_advertisement_data(local_name=name),
            connectable=True,
            time=monotonic_time_coarse(),
            tx_power=None,
        ),
    )


async def setup_entry(
    hass: HomeAssistant, *, unique_id: str = KEY, address: str = ADDRESS, advert: bool = True
) -> MockConfigEntry:
    """Add an entry in the discovery flow's data shape and set it up."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=TITLE,
        unique_id=unique_id,
        data={CONF_ADDRESS: address, CONF_KEY: KEY, CONF_MODEL: MODEL},
    )
    entry.add_to_hass(hass)
    if advert:
        inject_advert(hass, address)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def poll(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    seconds: int = POLL_INTERVAL_SECONDS + 1,
    advert: str | None = ADDRESS,
    silent: bool = False,
) -> None:
    """Advance time to the next poll; adverts keep arriving while nothing is connected.

    With silent=True the clock moves again once the request is waiting, so its timeout can fire.
    """
    if advert is not None:
        inject_advert(hass, advert)
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    if silent:
        for _ in range(10):
            await asyncio.sleep(0)
        freezer.tick(timedelta(seconds=1))
    await hass.async_block_till_done(wait_background_tasks=True)


def state_of(hass: HomeAssistant, key: str) -> State:
    """The state of the `key` sensor, found through its unique_id."""
    entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{SERIAL}_{key}")
    assert entity_id is not None, f"no sensor registered for {key}"
    state = hass.states.get(entity_id)
    assert state is not None
    return state
