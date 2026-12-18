"""Add integration: pick an inverter in range without waiting for a discovery prompt."""

from unittest.mock import patch

import pytest
from bluetooth_data_tools import monotonic_time_coarse
from homeassistant.config_entries import SOURCE_IGNORE, SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry

from custom_components.delta_m_series.const import CONF_KEY, CONF_MODEL, DOMAIN

from .captured import M8_SERIAL, SERIAL
from .conftest import (
    ADDRESS,
    KEY,
    M8_ADDRESS,
    M8_MODEL,
    MODEL,
    NEW_ADDRESS,
    TITLE,
    FakeInverter,
    inject_advert,
    setup_entry,
)

M8_NAME = "M8-TL-US  SN: 7890"


async def start_user_flow(hass: HomeAssistant) -> dict:
    """Open the flow the way "Add integration" does."""
    await hass.async_block_till_done(wait_background_tasks=True)
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})


def choices(result: dict) -> dict[str, str]:
    """The inverters the form offers, by key."""
    (options,) = result["data_schema"].schema.values()
    return options.container


async def test_dismissed_inverter_can_be_added(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """Closing the discovery prompt must not leave the user without a way to add the inverter."""
    inject_advert(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    (prompt,) = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    hass.config_entries.flow.async_abort(prompt["flow_id"])

    form = await start_user_flow(hass)
    assert form["step_id"] == "user"
    assert choices(form) == {KEY: TITLE}
    assert fake_inverter.connections == []

    result = await hass.config_entries.flow.async_configure(form["flow_id"], {CONF_KEY: KEY})
    assert result["title"] == TITLE
    assert result["data"] == {CONF_ADDRESS: ADDRESS, CONF_KEY: KEY, CONF_MODEL: MODEL}
    await hass.async_block_till_done(wait_background_tasks=True)
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.unique_id == SERIAL


@pytest.mark.parametrize(
    ("key", "model", "address", "serial"), [(KEY, MODEL, ADDRESS, SERIAL), ("M8-7890", M8_MODEL, M8_ADDRESS, M8_SERIAL)]
)
async def test_either_of_two_inverters_can_be_picked(
    hass: HomeAssistant, fake_inverter: FakeInverter, fake_m8: FakeInverter, key: str, model: str, address: str, serial: str
) -> None:
    """An M4 and an M8 with equal last four digits are both offered, and the pick adds only that one."""
    inject_advert(hass)
    inject_advert(hass, M8_ADDRESS, M8_NAME)
    form = await start_user_flow(hass)
    assert choices(form) == {KEY: TITLE, "M8-7890": "M8-TL-US 7890"}

    result = await hass.config_entries.flow.async_configure(form["flow_id"], {CONF_KEY: key})
    assert result["data"] == {CONF_ADDRESS: address, CONF_KEY: key, CONF_MODEL: model}
    await hass.async_block_till_done(wait_background_tasks=True)
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    assert (entry.state, entry.unique_id) == (ConfigEntryState.LOADED, serial)


async def test_ignored_inverter_can_be_added(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """Adding an ignored inverter must replace the ignored entry, not abort or duplicate it."""
    MockConfigEntry(domain=DOMAIN, unique_id=KEY, source=SOURCE_IGNORE, data={}).add_to_hass(hass)
    inject_advert(hass)
    form = await start_user_flow(hass)
    result = await hass.config_entries.flow.async_configure(form["flow_id"], {CONF_KEY: KEY})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done(wait_background_tasks=True)
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    assert entry.source == SOURCE_USER


async def test_open_prompt_does_not_block_and_is_closed(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """An unanswered discovery prompt must not stop the add, nor stay behind after it."""
    inject_advert(hass)
    form = await start_user_flow(hass)
    assert len(hass.config_entries.flow.async_progress_by_handler(DOMAIN)) == 2
    result = await hass.config_entries.flow.async_configure(form["flow_id"], {CONF_KEY: KEY})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.config_entries.flow.async_progress_by_handler(DOMAIN) == []


async def test_configured_inverter_is_not_listed(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """A set-up inverter is keyed on its serial by then, and must still be left out."""
    entry = await setup_entry(hass)
    assert entry.unique_id == SERIAL
    inject_advert(hass, NEW_ADDRESS, M8_NAME)
    assert choices(await start_user_flow(hass)) == {"M8-7890": "M8-TL-US 7890"}


async def test_inverter_added_while_the_form_is_open(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """Submitting a stale form must not create a second entry for one inverter."""
    inject_advert(hass)
    form = await start_user_flow(hass)
    entry = await setup_entry(hass)
    assert entry.unique_id == SERIAL
    result = await hass.config_entries.flow.async_configure(form["flow_id"], {CONF_KEY: KEY})
    assert result["reason"] == "already_configured"
    assert hass.config_entries.async_entries(DOMAIN) == [entry]


async def test_newest_address_wins(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """After an address change HA still remembers the old one, which would never connect."""
    inject_advert(hass, ADDRESS)
    with patch("tests.conftest.monotonic_time_coarse", return_value=monotonic_time_coarse() - 30):
        inject_advert(hass, NEW_ADDRESS)
    form = await start_user_flow(hass)
    assert choices(form) == {KEY: TITLE}
    result = await hass.config_entries.flow.async_configure(form["flow_id"], {CONF_KEY: KEY})
    assert result["data"][CONF_ADDRESS] == ADDRESS


async def test_open_form_uses_the_address_heard_at_submit(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """A form left open over an address change must not create an entry that can never connect."""
    with patch("tests.conftest.monotonic_time_coarse", return_value=monotonic_time_coarse() - 30):
        inject_advert(hass, ADDRESS)
    form = await start_user_flow(hass)
    inject_advert(hass, NEW_ADDRESS)
    result = await hass.config_entries.flow.async_configure(form["flow_id"], {CONF_KEY: KEY})
    assert result["data"][CONF_ADDRESS] == NEW_ADDRESS


async def test_open_form_keeps_a_configured_address(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """Submitting an old form must not move an inverter added meanwhile back to its old address."""
    inject_advert(hass, ADDRESS)
    form = await start_user_flow(hass)
    entry = await setup_entry(hass, address=NEW_ADDRESS)
    result = await hass.config_entries.flow.async_configure(form["flow_id"], {CONF_KEY: KEY})
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_ADDRESS] == NEW_ADDRESS


@pytest.mark.parametrize(("name", "connectable"), [("M3-TL-US  SN: 7890", True), ("M4-TL-US  SN: 7890", False)])
async def test_nothing_to_add(hass: HomeAssistant, fake_inverter: FakeInverter, name: str, connectable: bool) -> None:
    """Other devices, and inverters only a passive scanner hears, must not be offered."""
    inject_advert(hass, name=name, connectable=connectable)
    result = await start_user_flow(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_devices_found"
