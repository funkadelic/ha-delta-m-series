"""The Pause polling switch as the user sees it: it frees the inverter, survives a restart and gives it back."""

import asyncio

import pytest
from bleak.exc import BleakError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.entity import EntityCategory
from homeassistant.setup import async_setup_component

from custom_components.delta_m_series.const import CONF_PAUSED, DOMAIN

from .captured import M8_SERIAL, M8_STATES, SERIAL
from .conftest import (
    ADDRESS,
    M8_ADDRESS,
    M8_MODEL,
    TITLE,
    FakeInverter,
    inject_advert,
    poll,
    set_pause,
    setup_entry,
    state_of,
    switch_of,
    wh_of,
)
from .test_link_faults import spin
from .test_restore import ENERGY_KEYS, restart
from .test_sensor import AC_KEYS

LIVE_KEYS = (*AC_KEYS, "pv1_voltage", "pv_power", "status_code")


def assert_paused(hass: HomeAssistant) -> None:
    """Energy keeps its last value, every live reading is unavailable and the switch is on."""
    assert switch_of(hass).state == "on"
    assert [wh_of(hass, key) for key in ENERGY_KEYS] == ["26299280", "1299"]
    assert {state_of(hass, key).state for key in LIVE_KEYS} == {"unavailable"}


@pytest.mark.parametrize("before", [{}, {"other": 1}])
async def test_turning_on_releases_the_link_and_keeps_the_energy(
    hass: HomeAssistant, fake_inverter: FakeInverter, before: dict[str, int]
) -> None:
    entry = await setup_entry(hass)
    hass.config_entries.async_update_entry(entry, options=before)
    coordinator = entry.runtime_data
    assert fake_inverter.clients[0].is_connected

    await set_pause(hass, True)
    assert not fake_inverter.clients[0].is_connected
    assert_paused(hass)
    assert entry.options == {**before, CONF_PAUSED: True}
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data is coordinator


async def test_a_pause_lasts_over_restarts(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    entry = await setup_entry(hass)
    await set_pause(hass, True)
    for _ in range(2):
        await restart(hass, entry)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert entry.state is ConfigEntryState.LOADED
        assert_paused(hass)
        assert len(fake_inverter.clients) == 1
        assert fake_inverter.connect_addresses == [ADDRESS]


async def test_turning_off_returns_at_once_and_the_next_advert_resumes(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    entry = await setup_entry(hass)
    await set_pause(hass, True)
    freezer.tick(60)  # the last advert is old, so a read has to wait for the next one

    await set_pause(hass, False)
    assert len(fake_inverter.clients) == 1
    assert switch_of(hass).state == "off"
    assert entry.options[CONF_PAUSED] is False

    inject_advert(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(fake_inverter.clients) == 2
    assert state_of(hass, "ac_power").state == "1003"
    assert entry.runtime_data.update_interval.total_seconds() == 30


async def test_pausing_one_inverter_leaves_the_other_alone(
    hass: HomeAssistant, fake_inverter: FakeInverter, fake_m8: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    await setup_entry(hass)
    await setup_entry(hass, address=M8_ADDRESS, model=M8_MODEL)
    await set_pause(hass, True)
    reads = len(fake_m8.connections[0])
    await poll(hass, freezer)

    assert len(fake_inverter.clients) == 1
    assert not fake_inverter.clients[0].is_connected
    assert fake_m8.clients[0].is_connected
    assert len(fake_m8.connections[0]) > reads
    assert switch_of(hass, M8_SERIAL).state == "off"
    assert state_of(hass, "ac_power", M8_SERIAL).state == M8_STATES["ac_power"]
    assert state_of(hass, "ac_power").state == "unavailable"


async def test_the_switch_is_a_named_config_entity_that_stays_available(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    entry = await setup_entry(hass)
    fake_inverter.errors["ac_voltage"] = BleakError("not connected")
    await entry.runtime_data.async_refresh()
    assert state_of(hass, "ac_power").state == "unavailable"
    assert switch_of(hass).state == "off"

    switch = er.async_get(hass).async_get(switch_of(hass).entity_id)
    assert switch is not None
    assert (switch.entity_category, switch.unique_id) == (EntityCategory.CONFIG, f"{SERIAL}_pause")
    sensor = er.async_get(hass).async_get(state_of(hass, "ac_power").entity_id)
    assert sensor is not None
    assert sensor.device_id == switch.device_id
    device = dr.async_get(hass).async_get(switch.device_id or "")
    assert device is not None
    assert (device.name, device.serial_number, device.identifiers) == (TITLE, SERIAL, {(DOMAIN, SERIAL)})


async def test_last_event_keeps_its_value_while_paused_and_the_zigbee_link_does_not(
    hass: HomeAssistant, fake_inverter: FakeInverter
) -> None:
    """The log is a past event, not a live reading."""
    await setup_entry(hass)
    last = state_of(hass, "last_event").state
    assert last not in ("unavailable", "unknown")
    assert state_of(hass, "zigbee_status").state == "connected"

    await set_pause(hass, True)
    assert state_of(hass, "last_event").state == last
    for key in ("zigbee_status", "zigbee_signal", "zigbee_pan_id"):
        assert state_of(hass, key).state == "unavailable"


async def test_turning_on_does_not_wait_for_a_refresh_of_the_switch(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """homeassistant.update_entity on the switch would hold back its services until a poll ends."""
    await async_setup_component(hass, "homeassistant", {})
    await setup_entry(hass)
    fake_inverter.replies["ac_power"] = None
    target = {"entity_id": switch_of(hass).entity_id}
    update = asyncio.ensure_future(hass.services.async_call("homeassistant", "update_entity", target, blocking=True))
    await spin()
    call = asyncio.ensure_future(set_pause(hass, True))
    await spin()
    at_once = call.done()
    update.cancel()  # so a failure ends the test instead of hanging it
    await asyncio.gather(call, update, return_exceptions=True)
    assert at_once
