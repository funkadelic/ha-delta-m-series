"""Shared fixtures: a fake inverter behind the BLE client, and entry and poll helpers."""

import asyncio
from collections.abc import AsyncGenerator, Generator
from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from bluetooth_data_tools import monotonic_time_coarse
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components import bluetooth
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

from custom_components.delta_m_series.client import DeltaClient
from custom_components.delta_m_series.const import CONF_KEY, CONF_MODEL, DOMAIN, POLL_INTERVAL_SECONDS

from .captured import M8_REPLIES, SERIAL
from .fake_inverter import FakeInverter

ADDRESS = "AA:BB:CC:DD:EE:01"
NEW_ADDRESS = "AA:BB:CC:DD:EE:02"
M8_ADDRESS = "AA:BB:CC:DD:EE:08"
KEY = "M4-7890"
MODEL = "M4-TL-US"
M8_MODEL = "M8-TL-US"
TITLE = "M4-TL-US 7890"
NAME = "M4-TL-US  SN: 7890"  # two spaces, as the inverters advertise


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations: None) -> None:
    """Let HA load the integration from custom_components."""


@pytest.fixture
def freezer(request: pytest.FixtureRequest, freezer: FrozenDateTimeFactory) -> FrozenDateTimeFactory:
    """Start at midday at HA's test home, so the sun is up, unless a freeze_time marker picks the time."""
    if request.node.get_closest_marker("freeze_time") is None:
        freezer.move_to("2026-12-11 20:00:00+00:00")
    return freezer


@pytest.fixture
def fake_inverter(freezer: FrozenDateTimeFactory, enable_bluetooth: None) -> Generator[FakeInverter]:
    # Freeze first: bluetooth's expiry timers would otherwise fall due the moment time freezes.
    inverter = FakeInverter()
    # HA forgets unlisted devices every 300 s, which would race a 300 s poll.
    heard = [generate_ble_device(address=address, name=NAME) for address in (ADDRESS, NEW_ADDRESS, M8_ADDRESS)]
    with (
        patch("custom_components.delta_m_series.connect.establish_connection", inverter.establish),
        patch_all_discovered_devices(heard),
    ):
        yield inverter


def inject_advert(hass: HomeAssistant, address: str = ADDRESS, name: str = NAME, connectable: bool = True) -> None:
    """Make HA hear an advert; a connectable one makes the address resolve to a BLEDevice."""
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
            connectable=connectable,
            time=monotonic_time_coarse(),
            tx_power=None,
        ),
    )


@pytest.fixture
def fake_m8(fake_inverter: FakeInverter) -> FakeInverter:
    """A second inverter answering at M8_ADDRESS; the first keeps every other address."""
    m8 = FakeInverter()
    m8.replies.update(M8_REPLIES)

    async def establish(client_class: type, device: Any, *args: Any, **kwargs: Any) -> Any:
        target = m8 if device.address == M8_ADDRESS else fake_inverter
        return await target.establish(client_class, device, *args, **kwargs)

    with patch("custom_components.delta_m_series.connect.establish_connection", establish):
        yield m8


@pytest.fixture
async def link(hass: HomeAssistant, fake_inverter: FakeInverter) -> AsyncGenerator[DeltaClient]:
    """A client with no coordinator that hears injected adverts, stopped at teardown so no idle timer lingers."""
    inject_advert(hass)
    delta = DeltaClient(hass, ADDRESS, "M4-TL-US 7890", "", "")
    unregister = bluetooth.async_register_advertisement_callback(hass, lambda _info: delta.adverts.heard(), ADDRESS)
    yield delta
    unregister()
    await delta.async_stop()


async def setup_entry(
    hass: HomeAssistant,
    *,
    unique_id: str | None = None,
    address: str = ADDRESS,
    advert: bool = True,
    model: str = MODEL,
) -> MockConfigEntry:
    """Add an entry in the discovery flow's data shape and set it up."""
    key = f"{model.removesuffix('-TL-US')}-7890"
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=f"{model} 7890",
        unique_id=unique_id or key,
        data={CONF_ADDRESS: address, CONF_KEY: key, CONF_MODEL: model},
    )
    entry.add_to_hass(hass)
    if advert:
        inject_advert(hass, address, f"{model}  SN: 7890")
    await hass.config_entries.async_setup(entry.entry_id)
    # Let a new entry's optional reads end before a test moves the clock.
    # With a unique_id the first poll can still be running: those tests wait for it themselves.
    await hass.async_block_till_done(wait_background_tasks=unique_id is None)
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
    freezer.tick(timedelta(seconds=seconds))
    if advert is not None:
        inject_advert(hass, advert)  # after the tick, so it is current when the poll runs
    async_fire_time_changed(hass)
    if silent:
        for _ in range(10):
            await asyncio.sleep(0)
        freezer.tick(timedelta(seconds=1))
    await hass.async_block_till_done(wait_background_tasks=True)


def state_of(hass: HomeAssistant, key: str, serial: str = SERIAL) -> State:
    """The state of the `key` sensor, found through its unique_id."""
    entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{serial}_{key}")
    assert entity_id is not None, f"no sensor registered for {key}"
    state = hass.states.get(entity_id)
    assert state is not None
    return state


def wh_of(hass: HomeAssistant, key: str, serial: str = SERIAL) -> str:
    """An energy sensor's state converted back to Wh, so tests compare the counter the inverter reports."""
    state = state_of(hass, key, serial).state
    return state if state in ("unavailable", "unknown") else str(round(float(state) * 1000))


def switch_of(hass: HomeAssistant, serial: str = SERIAL) -> State:
    """The state of the Pause polling switch, found through its unique_id."""
    entity_id = er.async_get(hass).async_get_entity_id("switch", DOMAIN, f"{serial}_pause")
    assert entity_id is not None, "no pause switch registered"
    state = hass.states.get(entity_id)
    assert state is not None
    return state


async def set_pause(hass: HomeAssistant, on: bool, serial: str = SERIAL) -> None:
    """Turn the switch on or off through its service and wait for the call to return."""
    await hass.services.async_call(
        "switch", "turn_on" if on else "turn_off", {"entity_id": switch_of(hass, serial).entity_id}, blocking=True
    )
