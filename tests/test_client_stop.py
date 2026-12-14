"""Stopping the client: a running read ends, the link closes, and nothing connects afterwards."""

import asyncio
from unittest.mock import patch

import pytest
from bleak.exc import BleakError
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant

from custom_components.delta_m_series.client import DeltaClient
from custom_components.delta_m_series.const import POLL_KEYS

from .captured import M4_DAY_REPLIES, SERIAL_REPLY
from .conftest import FakeInverter, inject_advert, setup_entry
from .fake_inverter import FakeBleakClient
from .test_link_faults import spin


async def test_second_stop_does_not_cut_the_disconnect_short(
    hass: HomeAssistant, fake_inverter: FakeInverter, link: DeltaClient
) -> None:
    """Unload and Home Assistant stop can overlap; the link must still end up closed."""
    await link.async_read(POLL_KEYS)
    client = fake_inverter.clients[0]
    release = asyncio.Event()
    disconnect = client.disconnect

    async def slow_disconnect() -> None:
        await release.wait()
        await disconnect()

    fake_inverter.replies["ac_power"] = None  # the next read waits for a reply
    with patch.object(client, "disconnect", slow_disconnect):
        read = asyncio.ensure_future(link.async_read(POLL_KEYS))
        await spin()
        first = asyncio.ensure_future(link.async_stop())
        await spin()
        second = asyncio.ensure_future(link.async_stop())
        await spin()
        release.set()
        await asyncio.gather(read, first, second, return_exceptions=True)
    assert not client.is_connected


async def test_stop_never_cancels_its_own_task(link: DeltaClient) -> None:
    """A stop issued from the task that holds the read would otherwise end itself."""
    link._reading = asyncio.current_task()
    await link.async_stop()


@pytest.mark.parametrize("stops", [1, 2])
async def test_stop_while_an_unverified_link_closes_waits_for_it(
    hass: HomeAssistant, fake_inverter: FakeInverter, link: DeltaClient, stops: int
) -> None:
    """A link that failed its serial read is closing; a stop must not cut that short and leave it open."""
    release = asyncio.Event()
    disconnect = FakeBleakClient.disconnect

    async def slow_disconnect(client: FakeBleakClient) -> None:
        await release.wait()
        await disconnect(client)

    fake_inverter.replies["serial_number"] = "ff 00"
    with patch.object(FakeBleakClient, "disconnect", slow_disconnect):
        read = asyncio.ensure_future(link.async_read(POLL_KEYS))
        await spin()
        pending = [asyncio.ensure_future(link.async_stop()) for _ in range(stops)]
        await spin()
        release.set()
        await asyncio.gather(read, *pending, return_exceptions=True)
    assert len(fake_inverter.clients) == 1
    assert not fake_inverter.clients[0].is_connected


async def test_no_connect_after_home_assistant_stops(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """Adverts go on while Home Assistant shuts down; a new link then would hold the inverter's only slot."""
    entry = await setup_entry(hass)
    fake_inverter.replies["ac_power"] = None
    poll = asyncio.ensure_future(entry.runtime_data.async_refresh())
    await spin()
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await spin()
    await asyncio.gather(poll, return_exceptions=True)
    fake_inverter.replies.update(M4_DAY_REPLIES)
    inject_advert(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(fake_inverter.clients) == 1
    assert not fake_inverter.clients[0].is_connected


async def test_read_waiting_behind_a_stop_does_not_connect(fake_inverter: FakeInverter, link: DeltaClient) -> None:
    """A read queued behind the one a stop ends must not open a new link."""
    fake_inverter.replies["serial_number"] = None
    running = asyncio.ensure_future(link.async_read(POLL_KEYS))
    await spin()
    waiting = asyncio.ensure_future(link.async_read(POLL_KEYS))
    await spin()
    fake_inverter.replies["serial_number"] = SERIAL_REPLY
    stop = asyncio.ensure_future(link.async_stop())
    await spin()
    link.adverts.heard()
    await stop
    with pytest.raises(BleakError, match="stopped"):
        await waiting
    assert running.cancelled()
    assert len(fake_inverter.clients) == 1


async def test_unexpected_error_drops_the_link(fake_inverter: FakeInverter, link: DeltaClient) -> None:
    """An error the Bluetooth library did not wrap must not leave a half-used link for the next poll."""
    fake_inverter.errors["ac_power"] = BrokenPipeError("transport gone")
    with pytest.raises(BrokenPipeError):
        await link.async_read(POLL_KEYS)
    assert not fake_inverter.clients[0].is_connected
