"""Optional reads run beside the poll: a slow one never holds back the live readings."""

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import async_fire_time_changed

from custom_components.delta_m_series.const import EVENT_LOG_SECONDS

from .captured import CAPTURED_REQUESTS, EVENT_LOG_REPLIES, ack_frame
from .conftest import FakeInverter, inject_advert, setup_entry, state_of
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
