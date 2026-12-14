"""Link lifetime: held across polls, released when idle, and every connection opens with the serial read."""

import asyncio
import logging
from datetime import timedelta
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import async_fire_time_changed

from custom_components.delta_m_series import client as client_module
from custom_components.delta_m_series.client import BY_KEY, DeltaClient
from custom_components.delta_m_series.const import CLIENT_IDLE_DISCONNECT_SECONDS, POLL_KEYS
from custom_components.delta_m_series.protocol import ProtocolError

from .captured import SERIAL, ack_frame
from .conftest import ADDRESS, FakeInverter, inject_advert, poll, setup_entry
from .test_link_faults import spin

SERIAL_REQUEST = BY_KEY["serial_number"].request
POLL_REQUESTS = [BY_KEY[key].request for key in POLL_KEYS]


async def go_idle(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.tick(timedelta(seconds=CLIENT_IDLE_DISCONNECT_SECONDS + 1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_idle_link_held_across_polls(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """Reconnecting every 30 s poll would cost a connect and a serial read each time."""
    await setup_entry(hass)
    for _ in range(4):
        await poll(hass, freezer, advert=None)
    assert len(fake_inverter.connections) == 1
    assert fake_inverter.connections[0].count(SERIAL_REQUEST) == 1


async def test_idle_release_after_no_reads(
    hass: HomeAssistant,
    fake_inverter: FakeInverter,
    freezer: FrozenDateTimeFactory,
    link: DeltaClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A link held with nothing to read keeps the vendor app off the inverter's single slot."""
    caplog.set_level(logging.DEBUG, logger="custom_components.delta_m_series")
    await link.async_read(POLL_KEYS)
    await go_idle(hass, freezer)
    assert not fake_inverter.clients[0].is_connected
    assert f"Disconnected from {ADDRESS} after 40 s idle" in caplog.text

    inject_advert(hass)
    await link.async_read(POLL_KEYS)
    assert len(fake_inverter.clients) == 2
    assert fake_inverter.connections[1][0] == SERIAL_REQUEST


async def test_idle_timer_skips_a_link_in_use(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, link: DeltaClient
) -> None:
    """Dropping the link under a running read would fail that read for no reason."""
    await link.async_read(POLL_KEYS)
    async with link._lock:
        await go_idle(hass, freezer)
    assert fake_inverter.clients[0].is_connected


async def test_idle_timer_cancelled_by_stop(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, link: DeltaClient
) -> None:
    """A timer left behind by a stopped client would fire into a torn-down entry."""
    await link.async_read(POLL_KEYS)
    await link.async_stop()
    assert link._cancel_idle is None
    await go_idle(hass, freezer)
    assert len(fake_inverter.clients) == 1


async def test_idle_timer_after_inverter_drop_does_nothing(
    hass: HomeAssistant,
    fake_inverter: FakeInverter,
    freezer: FrozenDateTimeFactory,
    link: DeltaClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A link the inverter already closed must not be reported as released for idling."""
    caplog.set_level(logging.DEBUG, logger="custom_components.delta_m_series")
    await link.async_read(POLL_KEYS)
    fake_inverter.drop()
    await go_idle(hass, freezer)
    assert "s idle" not in caplog.text
    assert len(fake_inverter.clients) == 1


async def test_serial_first_on_every_connection(
    hass: HomeAssistant,
    fake_inverter: FakeInverter,
    freezer: FrozenDateTimeFactory,
    link: DeltaClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The inverter drops a link whose first request is not the serial read, and a reused client is dead."""
    monkeypatch.setattr(client_module, "REQUEST_TIMEOUT_SECONDS", 0.05)
    await link.async_read(POLL_KEYS)
    fake_inverter.drop()
    inject_advert(hass)
    await link.async_read(POLL_KEYS)

    good, fake_inverter.replies["ac_current"] = fake_inverter.replies["ac_current"], None
    task = hass.async_create_task(link.async_read(POLL_KEYS))
    for _ in range(10):
        await asyncio.sleep(0)
    freezer.tick(timedelta(seconds=1))
    with pytest.raises(TimeoutError):
        await task
    fake_inverter.replies["ac_current"] = good
    inject_advert(hass)
    await link.async_read(POLL_KEYS)

    await go_idle(hass, freezer)
    inject_advert(hass)
    await link.async_read(POLL_KEYS)

    assert len(fake_inverter.connect_addresses) == 4
    assert len({id(c) for c in fake_inverter.clients}) == 4
    assert [writes[0] for writes in fake_inverter.connections] == [SERIAL_REQUEST] * 4


async def test_serial_first_then_poll_keys_in_order(fake_inverter: FakeInverter, link: DeltaClient) -> None:
    """Out-of-order or repeated requests would desync replies from the keys they are decoded as."""
    await link.async_read(POLL_KEYS)
    assert fake_inverter.connections[0] == [SERIAL_REQUEST, *POLL_REQUESTS]
    await link.async_read(POLL_KEYS)
    assert fake_inverter.connections[0] == [SERIAL_REQUEST, *POLL_REQUESTS, *POLL_REQUESTS]


async def test_serial_first_old_client_callback_ignored(
    hass: HomeAssistant, fake_inverter: FakeInverter, link: DeltaClient
) -> None:
    """A late disconnect from a replaced client must not orphan the live link."""
    await link.async_read(POLL_KEYS)
    old = fake_inverter.clients[0]
    fake_inverter.drop()
    inject_advert(hass)
    await link.async_read(POLL_KEYS)
    assert old._disconnected is not None
    old._disconnected(old)
    await link.async_read(POLL_KEYS)
    assert len(fake_inverter.clients) == 2


async def test_serial_compared_exactly(hass: HomeAssistant, fake_inverter: FakeInverter, link: DeltaClient) -> None:
    """Padding must not reject the right inverter; one changed character must reject the wrong one."""
    link.serial = SERIAL
    fake_inverter.replies["serial_number"] = ack_frame("serial_number", SERIAL.encode() + b"\x00\x00")
    await link.async_read(POLL_KEYS)
    await link.async_stop()
    inject_advert(hass)

    fake_inverter.replies["serial_number"] = ack_frame("serial_number", b"OAG1234567891")
    with pytest.raises(ProtocolError, match="expected serial"):
        await link.async_read(POLL_KEYS)
    assert not fake_inverter.clients[-1].is_connected
    assert fake_inverter.connections[-1] == [SERIAL_REQUEST]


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
