"""An advert after a failed poll brings the readings back; adverts never disturb a working or sleeping link."""

import asyncio
import logging
from datetime import timedelta

import pytest
from bleak.exc import BleakError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import async_fire_time_changed

from custom_components.delta_m_series.client import BY_KEY
from custom_components.delta_m_series.const import (
    ADVERT_WAIT_SECONDS,
    CLIENT_IDLE_DISCONNECT_SECONDS,
    NAK_BACKOFF_COUNT,
    NIGHT_POLL_SECONDS,
    POLL_INTERVAL_SECONDS,
)

from .captured import M4_NIGHT_REPLIES, SERIAL
from .conftest import ADDRESS, FakeInverter, inject_advert, poll, setup_entry, state_of

SERIAL_REQUEST = BY_KEY["serial_number"].request


async def fail_poll(hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory) -> None:
    """Fail one poll on the held link, which drops it."""
    fake_inverter.errors["ac_voltage"] = BleakError("not connected")
    await poll(hass, freezer, advert=None)
    del fake_inverter.errors["ac_voltage"]


async def test_advert_after_a_failed_poll_recovers_without_a_reload(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """Readings must come back on their own after a gap, without the user reloading the entry."""
    entry = await setup_entry(hass)
    coordinator = entry.runtime_data
    await fail_poll(hass, fake_inverter, freezer)
    assert state_of(hass, "ac_power").state == "unavailable"

    inject_advert(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state_of(hass, "ac_power").state == "1003"
    assert len(fake_inverter.clients) == 2
    assert fake_inverter.connections[1][0] == SERIAL_REQUEST
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data is coordinator


async def test_first_advert_ever_is_enough(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """A restart while the inverter is out of range must recover on the first advert HA hears."""
    await setup_entry(hass, unique_id=SERIAL, advert=False)
    assert state_of(hass, "ac_power").state == "unavailable"

    inject_advert(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state_of(hass, "ac_power").state == "1003"
    assert len(fake_inverter.clients) == 1


async def test_advert_from_a_passive_scanner_triggers_nothing(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A scanner that cannot connect must not start connect attempts."""
    await setup_entry(hass)
    await fail_poll(hass, fake_inverter, freezer)
    attempts = list(fake_inverter.connect_addresses)

    inject_advert(hass, connectable=False)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert fake_inverter.connect_addresses == attempts
    assert state_of(hass, "ac_power").state == "unavailable"


async def test_repeated_adverts_start_one_recovery_per_cooldown(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """Five adverts a second must not become five connect attempts against a failing inverter."""
    await setup_entry(hass)
    await fail_poll(hass, fake_inverter, freezer)
    fake_inverter.connect_error = BleakError("busy")
    attempts = len(fake_inverter.connect_addresses)

    for _ in range(5):
        inject_advert(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert len(fake_inverter.connect_addresses) == attempts + 1


async def test_adverts_during_a_recovery_start_no_second_one(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A second refresh queued behind a running read would reconnect again the moment it ends."""
    entry = await setup_entry(hass)
    await fail_poll(hass, fake_inverter, freezer)
    fake_inverter.replies["serial_number"] = None

    inject_advert(hass)
    for _ in range(20):
        await asyncio.sleep(0)
    tasks = len(entry._background_tasks)
    inject_advert(hass)
    assert len(entry._background_tasks) == tasks

    # Unloading cancels the read; one left waiting on the frozen clock would hang the teardown.
    await hass.config_entries.async_unload(entry.entry_id)
    assert not fake_inverter.clients[1].is_connected


async def test_adverts_leave_night_polling_alone(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """Adverts after a successful night poll must not take the inverter's slot from the vendor app."""
    fake_inverter.replies.update(M4_NIGHT_REPLIES)
    entry = await setup_entry(hass)
    for _ in range(NAK_BACKOFF_COUNT - 1):
        await poll(hass, freezer, advert=None)
    assert entry.runtime_data.update_interval == timedelta(seconds=300)

    for _ in range(5):
        freezer.tick(timedelta(seconds=50))
        async_fire_time_changed(hass)
        inject_advert(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert not fake_inverter.clients[0].is_connected
    assert len(fake_inverter.connect_addresses) == 1
    assert entry.runtime_data.update_interval == timedelta(seconds=300)


@pytest.mark.freeze_time("2026-12-12 04:00:00+00:00")
async def test_failed_night_poll_recovers_on_the_next_advert(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A poll that fails after a 30 min night wait must recover on an advert, not 30 min later."""
    fake_inverter.replies.update(M4_NIGHT_REPLIES)
    entry = await setup_entry(hass)
    for _ in range(NAK_BACKOFF_COUNT - 1):
        await poll(hass, freezer, advert=None)
    coordinator = entry.runtime_data
    assert coordinator.update_interval == timedelta(seconds=NIGHT_POLL_SECONDS)
    freezer.tick(timedelta(seconds=CLIENT_IDLE_DISCONNECT_SECONDS + 1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)

    fake_inverter.errors["ac_voltage"] = BleakError("not connected")
    await poll(hass, freezer, seconds=NIGHT_POLL_SECONDS)
    assert len(fake_inverter.clients) == 2
    assert not coordinator.last_update_success

    del fake_inverter.errors["ac_voltage"]
    inject_advert(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert coordinator.last_update_success
    assert len(fake_inverter.clients) == 3


async def start_poll(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Fire the next poll and let it reach its wait for an advert."""
    freezer.tick(timedelta(seconds=POLL_INTERVAL_SECONDS + 1))
    async_fire_time_changed(hass)
    for _ in range(10):
        await asyncio.sleep(0)


async def test_silent_inverter_fails_the_poll_quietly(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, caplog: pytest.LogCaptureFixture
) -> None:
    """A gap must not start connect attempts or put warnings in the user's log."""
    await setup_entry(hass)
    fake_inverter.drop()
    await start_poll(hass, freezer)
    freezer.tick(timedelta(seconds=ADVERT_WAIT_SECONDS + 1))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state_of(hass, "ac_power").state == "unavailable"
    assert len(fake_inverter.connect_addresses) == 1
    assert [r for r in caplog.records if r.name.startswith("custom_components") and r.levelno >= logging.WARNING] == []


async def test_poll_waits_for_the_advert_after_a_drop(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, caplog: pytest.LogCaptureFixture
) -> None:
    """The ordinary reconnect after a released link must not make the sensors briefly unavailable."""
    caplog.set_level(logging.INFO)
    await setup_entry(hass)
    fake_inverter.drop()
    await start_poll(hass, freezer)
    inject_advert(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state_of(hass, "ac_power").state == "1003"
    assert len(fake_inverter.clients) == 2
    assert "is unavailable" not in caplog.text


async def test_setup_and_connects_are_logged(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, caplog: pytest.LogCaptureFixture
) -> None:
    """The debug log must show every entry setup and connect attempt, failed ones included."""
    caplog.set_level(logging.DEBUG, logger="custom_components.delta_m_series")
    await setup_entry(hass)
    assert caplog.text.count("Setting up entry M4-TL-US 7890") == 1
    assert caplog.text.count(f"Connecting to {ADDRESS}") == 1

    await fail_poll(hass, fake_inverter, freezer)
    fake_inverter.connect_error = BleakError("busy")
    inject_advert(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert caplog.text.count(f"Connecting to {ADDRESS}") == 2
