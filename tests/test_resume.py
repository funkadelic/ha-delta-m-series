"""Turning the switch off again: polling resumes on the next advert, whatever the inverter did meanwhile."""

import logging
from datetime import timedelta

import pytest
from bleak.exc import BleakError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import async_fire_time_changed

from custom_components.delta_m_series.const import (
    ADVERT_GAP_MAX_SECONDS,
    ADVERT_WAIT_SECONDS,
    NAK_BACKOFF_COUNT,
    NIGHT_POLL_SECONDS,
    ZIGBEE_SECONDS,
)

from .captured import M4_NIGHT_REPLIES, SERIAL, ack_frame
from .conftest import NEW_ADDRESS, FakeInverter, inject_advert, poll, set_pause, setup_entry, state_of, switch_of
from .test_config_flow import discover
from .test_link_faults import spin
from .test_pause import fetches, loud, resume

DAY = 24 * 3600


async def test_off_and_on_again_before_the_resume_starts(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    entry = await setup_entry(hass)
    await set_pause(hass, True)
    coordinator = entry.runtime_data
    await coordinator.async_set_paused(False)
    await coordinator.async_set_paused(True)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(fake_inverter.clients) == 1
    assert coordinator.update_interval is None
    assert switch_of(hass).state == "on"


async def test_resume_without_an_advert_gives_up_quietly(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="custom_components.delta_m_series")
    await setup_entry(hass)
    await set_pause(hass, True)
    freezer.tick(ADVERT_GAP_MAX_SECONDS + 1)  # the last advert is old; the poll waits for the next one
    await set_pause(hass, False)
    await spin()
    caplog.clear()
    freezer.tick(ADVERT_WAIT_SECONDS + 1)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(fetches(caplog)) == 1
    assert len(fake_inverter.clients) == 1
    assert not loud(caplog)

    inject_advert(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state_of(hass, "ac_power").state == "1003"


@pytest.mark.freeze_time("2026-12-12 04:00:00+00:00")
async def test_resume_at_night_restores_the_long_interval(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    fake_inverter.replies.update(M4_NIGHT_REPLIES)
    entry = await setup_entry(hass)
    for _ in range(NAK_BACKOFF_COUNT - 1):
        await poll(hass, freezer, advert=None)
    assert entry.runtime_data.update_interval == timedelta(seconds=NIGHT_POLL_SECONDS)
    await set_pause(hass, True)
    await resume(hass)
    assert entry.runtime_data.update_interval == timedelta(seconds=NIGHT_POLL_SECONDS)
    assert len(fake_inverter.clients) == 2


async def test_turning_off_twice_leaves_the_long_interval_alone(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """An automation may turn the switch off again and again; the sleeping inverter must stay free."""
    entry = await setup_entry(hass)
    entry.runtime_data.update_interval = timedelta(seconds=NIGHT_POLL_SECONDS)
    asked = len(fake_inverter.connections[0])
    await set_pause(hass, False)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.runtime_data.update_interval == timedelta(seconds=NIGHT_POLL_SECONDS)
    assert len(fake_inverter.connections[0]) == asked


async def test_resume_reads_the_event_log_a_pause_cut_off(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    answer = fake_inverter.replies["event_log_1"]
    fake_inverter.replies["event_log_1"] = None
    await setup_entry(hass, unique_id=SERIAL)
    await spin()
    await set_pause(hass, True)
    assert state_of(hass, "last_event").state == "unavailable"
    fake_inverter.replies["event_log_1"] = answer
    await resume(hass)
    assert state_of(hass, "last_event").state == "2026-12-01T16:48:31+00:00"


async def test_resume_never_shows_the_zigbee_link_from_before_the_pause(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    await setup_entry(hass)
    assert state_of(hass, "zigbee_signal").state == "-51"
    await set_pause(hass, True)
    fake_inverter.errors["zigbee_status"] = BleakError("boom")
    await resume(hass)
    assert state_of(hass, "ac_power").state == "1003"
    assert state_of(hass, "zigbee_signal").state == "unavailable"


async def test_resume_after_days_accepts_the_energy_made_meanwhile(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    await setup_entry(hass)
    await set_pause(hass, True)
    freezer.tick(5 * DAY)
    fake_inverter.replies["lifetime_energy"] = ack_frame("lifetime_energy", (26299280 + 100000).to_bytes(8, "big"))
    await resume(hass)
    assert state_of(hass, "lifetime_energy").state == "26399280"


async def test_a_new_address_changes_nothing_about_the_pause(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    entry = await setup_entry(hass)
    await set_pause(hass, True)
    await discover(hass, NEW_ADDRESS, "M4-TL-US  SN: 7890")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.data[CONF_ADDRESS] == NEW_ADDRESS
    assert entry.state is ConfigEntryState.LOADED
    assert switch_of(hass).state == "on"
    assert len(fake_inverter.clients) == 1

    await set_pause(hass, False)
    inject_advert(hass, NEW_ADDRESS)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert fake_inverter.connect_addresses[-1] == NEW_ADDRESS


async def test_a_failure_before_the_pause_does_not_count_after_it(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """Two failures in a row wait an hour for the next try; one on each side of a pause are not in a row."""
    fake_inverter.errors["zigbee_status"] = BleakError("boom")
    await setup_entry(hass)
    await set_pause(hass, True)
    await resume(hass)
    del fake_inverter.errors["zigbee_status"]
    await poll(hass, freezer, seconds=ZIGBEE_SECONDS + 1)
    assert state_of(hass, "zigbee_signal").state == "-51"
