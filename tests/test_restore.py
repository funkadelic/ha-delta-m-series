"""Restart and reload of an inverter Home Assistant already knows."""

import logging

import pytest
from bleak_retry_connector import BleakNotFoundError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, State
from pytest_homeassistant.common import MockConfigEntry, mock_restore_cache_with_extra_data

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
