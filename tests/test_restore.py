"""Restart and reload of an inverter Home Assistant already knows."""

import asyncio
import logging
from unittest.mock import patch

import pytest
from bleak_retry_connector import BleakNotFoundError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, State
from pytest_homeassistant.common import MockConfigEntry, mock_restore_cache_with_extra_data

from custom_components.delta_m_series.client import DeltaClient

from .captured import SERIAL, ack_frame, nak_frame
from .conftest import FakeInverter, poll, setup_entry, state_of
from .test_sensor import AC_KEYS

ENERGY_KEYS = ("lifetime_energy", "today_energy")


async def restart(hass: HomeAssistant, entry: MockConfigEntry, stored: dict[str, object] | None = None) -> None:
    """Unload and set the entry up again; `stored` replaces what the energy sensors saved."""
    states = [(state_of(hass, key).entity_id, key) for key in ENERGY_KEYS]
    await hass.config_entries.async_unload(entry.entry_id)
    if stored is not None:
        mock_restore_cache_with_extra_data(
            hass,
            [
                (State(entity_id, "0"), {"native_value": stored[key], "native_unit_of_measurement": "Wh"})
                for entity_id, key in states
            ],
        )
    await hass.config_entries.async_setup(entry.entry_id)


async def test_restart_out_of_range_shows_stored_energy(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, caplog: pytest.LogCaptureFixture
) -> None:
    """A restart while the inverter is asleep must load at once, with saved energy and no AC numbers."""
    entry = await setup_entry(hass)
    fake_inverter.connect_error = BleakNotFoundError("asleep")
    await restart(hass, entry)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED
    assert state_of(hass, "lifetime_energy").state == "26299280"
    assert state_of(hass, "today_energy").state == "1299"
    for key in AC_KEYS:
        assert state_of(hass, key).state == "unavailable"
    assert not [r for r in caplog.records if r.name.startswith("custom_components") and r.levelno >= logging.WARNING]

    fake_inverter.connect_error = None
    await poll(hass, freezer)
    assert state_of(hass, "ac_power").state == "1003"


async def test_first_read_is_checked_against_stored_energy(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """A low first lifetime reading after a restart must not look like a meter reset."""
    entry = await setup_entry(hass)
    fake_inverter.replies["lifetime_energy"] = ack_frame("lifetime_energy", (5).to_bytes(8, "big"))
    fake_inverter.replies["today_energy"] = nak_frame("today_energy")
    await restart(hass, entry, {"lifetime_energy": 26299280, "today_energy": 1299})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state_of(hass, "ac_power").state == "1003"
    assert state_of(hass, "lifetime_energy").state == "26299280"
    assert state_of(hass, "today_energy").state == "1299"


def lifetime(value: int) -> str:
    return ack_frame("lifetime_energy", value.to_bytes(8, "big"))


STORED = {"lifetime_energy": 26299280, "today_energy": 1299}


async def test_first_reading_after_a_restart_may_jump_but_the_next_may_not(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """Energy made while HA was down must show at once; the rate bound holds from the next reading on."""
    entry = await setup_entry(hass)
    fake_inverter.replies["lifetime_energy"] = lifetime(26309280)
    await restart(hass, entry, STORED)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state_of(hass, "lifetime_energy").state == "26309280"
    fake_inverter.replies["lifetime_energy"] = lifetime(26319280)
    await poll(hass, freezer)
    assert state_of(hass, "lifetime_energy").state == "26309280"


async def test_absurd_first_reading_after_a_restart_is_not_kept(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A bad value that stuck would be stored and restored as the floor."""
    entry = await setup_entry(hass)
    fake_inverter.replies["lifetime_energy"] = lifetime(26299280 + 5000000)
    await restart(hass, entry, STORED)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state_of(hass, "lifetime_energy").state == "26299280"
    fake_inverter.replies["lifetime_energy"] = lifetime(26299290)
    await poll(hass, freezer)
    assert state_of(hass, "lifetime_energy").state == "26299290"


@pytest.mark.parametrize("bad", [-5, None, True, 12.5, "26299280"])
async def test_invalid_stored_energy_is_ignored(hass: HomeAssistant, fake_inverter: FakeInverter, bad: object) -> None:
    """A damaged stored value must not become a number or break setup."""
    entry = await setup_entry(hass)
    fake_inverter.connect_error = BleakNotFoundError("asleep")
    await restart(hass, entry, {key: bad for key in ENERGY_KEYS})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED
    for key in ENERGY_KEYS:
        assert state_of(hass, key).state == "unavailable"


async def test_stored_zero_today_shows_until_production_starts(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """A restart between midnight and dawn must keep today's real 0 Wh; a lifetime of 0 is never real."""
    entry = await setup_entry(hass)
    fake_inverter.connect_error = BleakNotFoundError("asleep")
    await restart(hass, entry, {"lifetime_energy": 0, "today_energy": 0})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state_of(hass, "today_energy").state == "0"
    assert state_of(hass, "lifetime_energy").state == "unavailable"


async def test_stored_zero_today_seeds_the_guard(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """With the stored 0 as its start, a missing first reading leaves 0 showing."""
    entry = await setup_entry(hass)
    fake_inverter.replies["today_energy"] = nak_frame("today_energy")
    await restart(hass, entry, {"lifetime_energy": 26299280, "today_energy": 0})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state_of(hass, "today_energy").state == "0"


async def test_nothing_stored_shows_no_number(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A known inverter never heard before must load with no invented numbers, then fill in."""
    entry = await setup_entry(hass, unique_id=SERIAL, advert=False)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED
    assert fake_inverter.clients == []
    for key in (*ENERGY_KEYS, *AC_KEYS):
        assert state_of(hass, key).state == "unavailable"
    await poll(hass, freezer)
    for key in (*ENERGY_KEYS, *AC_KEYS):
        assert state_of(hass, key).state != "unavailable"


async def test_first_read_starts_after_the_restore(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """The first read must never run against guards the stored values have not seeded."""
    entry = await setup_entry(hass)
    seen: list[str] = []

    async def read(_self: DeltaClient, _keys: object) -> dict[str, object]:
        seen.append(state_of(hass, "lifetime_energy").state)
        raise BleakNotFoundError("asleep")

    with patch.object(DeltaClient, "async_read", read):
        await restart(hass, entry)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert seen == ["26299280"]


async def test_stored_value_never_replaces_a_fresh_read(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """On the blocking path the first reading lands before the sensors, so a stored value must lose."""
    entry = await setup_entry(hass)
    hass.config_entries.async_update_entry(entry, unique_id=entry.data["key"])
    await restart(hass, entry, {"lifetime_energy": 27000000, "today_energy": 6660})
    await hass.async_block_till_done(wait_background_tasks=True)
    await poll(hass, freezer)
    assert state_of(hass, "lifetime_energy").state == "26299280"
    assert state_of(hass, "today_energy").state == "1299"


async def test_stored_lifetime_counts_when_the_first_read_has_none(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A re-added inverter that skips lifetime energy once must still be checked against the stored value."""
    entry = await setup_entry(hass)
    hass.config_entries.async_update_entry(entry, unique_id=entry.data["key"])
    fake_inverter.replies["lifetime_energy"] = nak_frame("lifetime_energy")
    await restart(hass, entry, STORED)
    fake_inverter.replies["lifetime_energy"] = lifetime(5)
    await poll(hass, freezer)
    assert state_of(hass, "lifetime_energy").state == "26299280"


async def test_unload_during_the_first_read_releases_the_link(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """An unload while the first read waits must end it and free the inverter's single slot."""
    entry = await setup_entry(hass)
    fake_inverter.replies["ac_power"] = None
    await restart(hass, entry)
    for _ in range(20):
        await asyncio.sleep(0)
    assert entry.state is ConfigEntryState.LOADED
    assert fake_inverter.clients[1].is_connected
    await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert not fake_inverter.clients[1].is_connected


async def test_unreadable_stored_outages_do_not_cost_the_sensor(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """Another version may have stored them differently."""
    entry = await setup_entry(hass)
    entity_id = state_of(hass, "lifetime_energy").entity_id
    await hass.config_entries.async_unload(entry.entry_id)
    stored = {"native_value": 5, "native_unit_of_measurement": "Wh", "gaps": [{"start": "soon"}]}
    mock_restore_cache_with_extra_data(hass, [(State(entity_id, "0"), stored)])
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert state_of(hass, "lifetime_energy").state != "unavailable"
    assert entry.runtime_data.gaps.pending == ()
