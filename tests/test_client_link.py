"""Link lifetime: held across polls, released when idle, and every connection opens with the serial read."""

import asyncio
import logging
import time
from datetime import timedelta

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import async_fire_time_changed

from custom_components.delta_m_series import client as client_module
from custom_components.delta_m_series.client import BY_KEY, DeltaClient
from custom_components.delta_m_series.const import ADVERT_GAP_MAX_SECONDS, CLIENT_IDLE_DISCONNECT_SECONDS, POLL_KEYS
from custom_components.delta_m_series.protocol import ProtocolError

from .captured import SERIAL, ack_frame
from .conftest import FakeInverter, inject_advert, poll, setup_entry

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
    assert "Disconnected from M4-TL-US 7890 after 40 s idle" in caplog.text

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
        # Not go_idle: waiting on the timer task while holding the lock would hang, not fail, without the guard.
        freezer.tick(timedelta(seconds=CLIENT_IDLE_DISCONNECT_SECONDS + 1))
        async_fire_time_changed(hass)
        for _ in range(10):
            await asyncio.sleep(0)
    await hass.async_block_till_done(wait_background_tasks=True)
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


async def test_late_disconnect_of_an_earlier_attempt_keeps_the_live_link(
    hass: HomeAssistant, fake_inverter: FakeInverter, link: DeltaClient
) -> None:
    """A retried connect reuses the client object, so the first attempt's late callback names the live link."""
    await link.async_read(POLL_KEYS)
    live = fake_inverter.clients[0]
    assert live._disconnected is not None
    live._disconnected(live)
    assert not link.link_down
    await link.async_read(POLL_KEYS)
    assert len(fake_inverter.clients) == 1


async def test_serial_compared_exactly(hass: HomeAssistant, fake_inverter: FakeInverter, link: DeltaClient) -> None:
    """Padding must not reject the right inverter; one changed character must reject the wrong one."""
    link.serial = SERIAL
    fake_inverter.replies["serial_number"] = ack_frame("serial_number", SERIAL.encode() + b"\x00\x00")
    await link.async_read(POLL_KEYS)
    fake_inverter.drop()
    inject_advert(hass)

    fake_inverter.replies["serial_number"] = ack_frame("serial_number", b"OAG1234567891")
    with pytest.raises(ProtocolError, match="expected the serial ending 7890, read another ending 7891"):
        await link.async_read(POLL_KEYS)
    assert not fake_inverter.clients[-1].is_connected
    assert fake_inverter.connections[-1] == [SERIAL_REQUEST]


async def test_late_disconnect_of_a_replaced_link_keeps_a_fresh_advert(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, link: DeltaClient
) -> None:
    """An advert heard after a link ended is current; that link's late callback must not erase it."""
    await link.async_read(POLL_KEYS)
    await go_idle(hass, freezer)
    inject_advert(hass)
    old = fake_inverter.clients[0]
    old._disconnected(old)
    # Checked directly: under frozen time a connect waiting for an advert would hang, not fail.
    assert time.monotonic() - link.adverts._heard <= ADVERT_GAP_MAX_SECONDS
    await link.async_read(POLL_KEYS)
    assert len(fake_inverter.clients) == 2


async def test_an_advert_heard_while_connecting_is_stale_after_the_link_drops(
    fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, link: DeltaClient
) -> None:
    """The inverter stops advertising only once the link is up; an advert from before that is old news after a drop."""

    def advert_while_connecting() -> None:
        freezer.tick(timedelta(seconds=1))
        link.adverts.heard()
        freezer.tick(timedelta(seconds=0.4))

    fake_inverter.while_connecting = advert_while_connecting
    await link.async_read(POLL_KEYS)
    freezer.tick(timedelta(seconds=0.2))
    fake_inverter.drop()
    assert time.monotonic() - link.adverts._heard > ADVERT_GAP_MAX_SECONDS
