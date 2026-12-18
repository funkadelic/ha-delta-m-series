"""Optional reads run beside the poll: a slow one never holds back the live readings."""

import asyncio
from datetime import timedelta

import pytest
from bleak.exc import BleakError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import async_fire_time_changed

from custom_components.delta_m_series.const import EVENT_LOG_SECONDS

from .captured import CAPTURED_REQUESTS, EVENT_LOG_REPLIES, ack_frame
from .conftest import FakeInverter, inject_advert, poll, setup_entry, state_of
from .test_link_faults import spin


def reads(inverter: FakeInverter, key: str) -> int:
    """How many times a key was requested, over all connections."""
    return sum(write.hex(" ") == CAPTURED_REQUESTS[key] for writes in inverter.connections for write in writes)


async def test_stalled_event_log_does_not_hold_back_the_readings(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """Readings show while the log is still awaited; the next poll goes ahead of the reads left over, which run once."""
    entry = await setup_entry(hass)
    fake_inverter.replies["event_log_1"] = None
    fake_inverter.replies["ac_power"] = ack_frame("ac_power", (2000).to_bytes(2, "big"))
    fake_inverter.replies["zigbee_status"] = ack_frame("zigbee_status", bytes(4))
    freezer.tick(timedelta(seconds=EVENT_LOG_SECONDS))
    inject_advert(hass)
    async_fire_time_changed(hass)
    await spin()
    assert reads(fake_inverter, "event_log_1") == 2
    assert state_of(hass, "ac_power").state == "2000"

    fake_inverter.replies["ac_power"] = ack_frame("ac_power", (2100).to_bytes(2, "big"))
    queued = hass.async_create_task(entry.runtime_data.async_refresh())
    fake_inverter.clients[-1].notify(EVENT_LOG_REPLIES["event_log_1"])
    await queued
    assert state_of(hass, "ac_power").state == "2100"
    await hass.async_block_till_done(wait_background_tasks=True)
    assert (reads(fake_inverter, "event_log_1"), reads(fake_inverter, "zigbee_status")) == (2, 2)
    assert state_of(hass, "zigbee_status").state == "0x00"  # shown when the read ends, not at the next poll


async def test_a_poll_with_nothing_else_due_updates_the_sensors_once(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A second update with the previous readings would skew helpers that integrate AC power."""
    coordinator = (await setup_entry(hass)).runtime_data
    seen: list[int | None] = []
    coordinator.async_add_listener(lambda: seen.append(coordinator.data.ac_power))
    fake_inverter.replies["ac_power"] = ack_frame("ac_power", (2000).to_bytes(2, "big"))
    await poll(hass, freezer)
    assert seen == [2000]


@pytest.mark.parametrize("first", ["firmware_system", "event_log_1"])
async def test_an_optional_read_behind_a_dropped_link_opens_no_new_one(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, first: str
) -> None:
    """Reads whose link went down while they waited leave reconnecting to the next poll, and stay due."""
    coordinator = (await setup_entry(hass)).runtime_data
    optional = coordinator.optional
    optional.reset()
    if first == "firmware_system":
        optional._firmware.clear()
    fake_inverter.replies["ac_power"] = None
    ahead = asyncio.ensure_future(coordinator.client.async_read(["ac_power"]))
    await spin()
    waiting = asyncio.ensure_future(optional.async_poll(awake=True))
    await spin()
    fake_inverter.drop()
    inject_advert(hass)  # so a read that wanted to connect could
    with pytest.raises(BleakError, match="disconnected"):
        await ahead
    await waiting
    assert len(fake_inverter.connections) == 1
    assert coordinator.client.link_down
    assert not optional._failing

    fake_inverter.replies["ac_power"] = ack_frame("ac_power", (2000).to_bytes(2, "big"))
    await poll(hass, freezer)
    assert len(fake_inverter.connections) == 2
    assert [reads(fake_inverter, key) for key in (first, "zigbee_status")] == [2, 2]
