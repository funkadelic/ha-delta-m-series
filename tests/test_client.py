"""Client behavior: NAK replies, rejected serials, and concurrent or stale reads."""

import asyncio
from datetime import timedelta

import pytest
from bleak_retry_connector import BleakNotFoundError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant

from custom_components.delta_m_series.client import BY_KEY, DeltaClient
from custom_components.delta_m_series.const import ADVERT_WAIT_SECONDS, POLL_KEYS
from custom_components.delta_m_series.protocol import ProtocolError

from .captured import M4_DAY_REPLIES, M4_DAY_VALUES, M4_NIGHT_REPLIES, SERIAL, ack_frame, nak_frame
from .conftest import FakeInverter, inject_advert, setup_entry

SERIAL_REQUEST = BY_KEY["serial_number"].request
POLL_REQUESTS = [BY_KEY[key].request for key in POLL_KEYS]


async def test_nak_night_poll_gives_no_value(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """A night NAK must blank the AC values, not fail the poll or drop the energy counters."""
    fake_inverter.replies.update(M4_NIGHT_REPLIES)
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.LOADED
    coordinator = entry.runtime_data
    assert coordinator.last_update_success is True
    data = coordinator.data
    assert (data.ac_power, data.ac_voltage, data.ac_current, data.ac_frequency) == (None, None, None, None)
    assert (data.lifetime_energy, data.today_energy) == (26297981, 6660)
    assert fake_inverter.clients[0].is_connected


@pytest.mark.parametrize(
    "reply",
    [nak_frame("serial_number"), ack_frame("serial_number", b"\x00\x00  ")],
    ids=["nak_serial", "empty_serial"],
)
async def test_missing_serial_rejects_the_connection(hass: HomeAssistant, fake_inverter: FakeInverter, reply: str) -> None:
    """A link that cannot prove which inverter it reached must be dropped before anything else is read."""
    fake_inverter.replies["serial_number"] = reply
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert fake_inverter.connections
    assert all(writes == [BY_KEY["serial_number"].request] for writes in fake_inverter.connections)
    assert not fake_inverter.clients[-1].is_connected


async def test_concurrent_reads_share_one_link(fake_inverter: FakeInverter, link: DeltaClient) -> None:
    """Interleaved requests on one link would feed one read's reply to the other."""
    first, second = await asyncio.gather(link.async_read(POLL_KEYS), link.async_read(POLL_KEYS))
    assert first == second == M4_DAY_VALUES
    assert fake_inverter.connections == [[SERIAL_REQUEST, *POLL_REQUESTS, *POLL_REQUESTS]]


async def test_reply_for_another_read_drops_the_link(hass: HomeAssistant, fake_inverter: FakeInverter, link: DeltaClient) -> None:
    """A desynced link must never decode one read's value as another's."""
    fake_inverter.replies["ac_voltage"] = M4_DAY_REPLIES["ac_power"]
    with pytest.raises(ProtocolError):
        await link.async_read(POLL_KEYS)
    assert not fake_inverter.clients[0].is_connected

    fake_inverter.replies["ac_voltage"] = M4_DAY_REPLIES["ac_voltage"]
    inject_advert(hass)
    assert await link.async_read(POLL_KEYS) == M4_DAY_VALUES
    assert fake_inverter.connections[1][0] == SERIAL_REQUEST


async def test_late_reply_after_an_interrupted_read_is_ignored(
    hass: HomeAssistant, fake_inverter: FakeInverter, link: DeltaClient
) -> None:
    """A reply arriving after its read was cancelled must not answer the next request."""
    fake_inverter.replies["ac_power"] = None
    task = asyncio.create_task(link.async_read(POLL_KEYS))
    for _ in range(20):
        await asyncio.sleep(0)
    assert fake_inverter.connections[0][-1] == BY_KEY["ac_power"].request
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    fake_inverter.replies["ac_power"] = M4_DAY_REPLIES["ac_power"]
    fake_inverter.clients[0].notify(M4_NIGHT_REPLIES["ac_power"])  # a NAK, so consuming it would blank ac_power
    inject_advert(hass)
    assert await link.async_read(POLL_KEYS) == M4_DAY_VALUES


async def test_cancelled_connect_is_not_reused_without_the_serial_check(
    hass: HomeAssistant, fake_inverter: FakeInverter, link: DeltaClient
) -> None:
    """A link interrupted before its serial was verified must never serve a later read."""
    link.serial = SERIAL
    fake_inverter.replies["serial_number"] = None
    task = asyncio.create_task(link.async_read(POLL_KEYS))
    for _ in range(20):
        await asyncio.sleep(0)
    assert fake_inverter.connections == [[SERIAL_REQUEST]]
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not fake_inverter.clients[0].is_connected

    fake_inverter.replies["serial_number"] = ack_frame("serial_number", b"     OAG9999999999")
    inject_advert(hass)
    with pytest.raises(ProtocolError):
        await link.async_read(POLL_KEYS)
    assert fake_inverter.connections[1] == [SERIAL_REQUEST]


@pytest.mark.parametrize("quiet_seconds", [0, 60], ids=["just_dropped", "advert_gone_stale"])
async def test_reconnect_waits_for_a_current_advert(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, link: DeltaClient, quiet_seconds: int
) -> None:
    """Dialing on an advert from before the drop, or one that went stale, hits an inverter that is not listening."""
    await link.async_read(POLL_KEYS)
    fake_inverter.drop()
    if quiet_seconds:
        inject_advert(hass)
        freezer.tick(timedelta(seconds=quiet_seconds))
    task = asyncio.create_task(link.async_read(POLL_KEYS))
    for _ in range(20):
        await asyncio.sleep(0)
    assert len(fake_inverter.clients) == 1

    inject_advert(hass)
    for _ in range(50):
        await asyncio.sleep(0)
    assert await task == M4_DAY_VALUES
    assert len(fake_inverter.clients) == 2


async def test_reconnect_gives_up_on_a_silent_inverter(
    fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, link: DeltaClient
) -> None:
    """An inverter that stays silent must cost a short wait, not a connect attempt."""
    await link.async_read(POLL_KEYS)
    fake_inverter.drop()
    task = asyncio.create_task(link.async_read(POLL_KEYS))
    for _ in range(10):
        await asyncio.sleep(0)
    freezer.tick(timedelta(seconds=ADVERT_WAIT_SECONDS + 1))
    with pytest.raises(BleakNotFoundError):
        await task
    assert len(fake_inverter.connect_addresses) == 1
