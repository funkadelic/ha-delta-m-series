"""Rediscovery moves the one entry to the new address, before and after the serial upgrade."""

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry

from custom_components.delta_m_series.const import CONF_KEY, DOMAIN

from .captured import SERIAL
from .conftest import ADDRESS, KEY, NEW_ADDRESS, FakeInverter, inject_advert, setup_entry, state_of
from .test_config_flow import discover


@pytest.mark.parametrize("model", ["M4-TL-US", "M8-TL-US"])
@pytest.mark.parametrize("unique_id", ["key", SERIAL])
async def test_rediscover_at_new_address_updates_the_one_entry(
    hass: HomeAssistant, fake_inverter: FakeInverter, model: str, unique_id: str
) -> None:
    """A new BLE address must update the configured inverter, never add a second entry."""
    key = f"{model[:2]}-7890"
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=key if unique_id == "key" else unique_id,
        data={CONF_ADDRESS: ADDRESS, CONF_KEY: key},
    )
    entry.add_to_hass(hass)
    result = await discover(hass, NEW_ADDRESS, f"{model}  SN: 7890")
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert hass.config_entries.async_entries(DOMAIN) == [entry]
    assert entry.data == {CONF_ADDRESS: NEW_ADDRESS, CONF_KEY: key}


async def test_rediscover_loaded_entry_reconnects_at_new_address(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """The reload after an address change must connect to the new address and keep the serial identity."""
    entry = await setup_entry(hass)
    inject_advert(hass, NEW_ADDRESS)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.data[CONF_ADDRESS] == NEW_ADDRESS
    assert entry.unique_id == SERIAL
    assert entry.state is ConfigEntryState.LOADED
    assert not fake_inverter.clients[0].is_connected
    assert fake_inverter.connect_addresses[-1] == NEW_ADDRESS
    assert state_of(hass, "lifetime_energy").state == "26299280"


async def test_rediscover_setup_retry_entry_sets_up_at_new_address(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """An entry stuck in setup retry must recover once the inverter is heard at a new address."""
    entry = await setup_entry(hass, advert=False)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.unique_id == KEY
    inject_advert(hass, NEW_ADDRESS)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.data[CONF_ADDRESS] == NEW_ADDRESS
    assert entry.state is ConfigEntryState.LOADED
    assert entry.unique_id == SERIAL
    assert fake_inverter.connect_addresses == [NEW_ADDRESS]


async def test_rediscover_same_address_changes_nothing(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """An advert at the known address must not reload the entry and drop a healthy link."""
    entry = await setup_entry(hass)
    before = dict(entry.data)
    result = await discover(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert result["reason"] == "already_configured"
    assert entry.data == before
    assert len(fake_inverter.clients) == 1
    assert fake_inverter.clients[0].is_connected
