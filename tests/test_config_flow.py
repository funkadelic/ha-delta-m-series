"""Discovery by advertised name: the flow lists, confirms and never connects."""

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant

from custom_components.delta_m_series.const import CONF_KEY, CONF_MODEL, DOMAIN

from .captured import SERIAL
from .conftest import ADDRESS, KEY, MODEL, NEW_ADDRESS, TITLE, FakeInverter, inject_advert, state_of


async def test_discover_by_name_creates_entry_and_readings(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """A nearby inverter advert becomes a confirm-only flow that never connects, then a working entry."""
    inject_advert(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    (flow,) = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert flow["step_id"] == "bluetooth_confirm"
    assert flow["context"]["title_placeholders"] == {"name": TITLE}
    assert fake_inverter.connections == []

    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {})
    assert result["title"] == TITLE
    assert result["data"] == {CONF_ADDRESS: ADDRESS, CONF_KEY: KEY, CONF_MODEL: MODEL}
    await hass.async_block_till_done(wait_background_tasks=True)

    (entry,) = hass.config_entries.async_entries(DOMAIN)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.unique_id == SERIAL
    lifetime = state_of(hass, "lifetime_energy")
    assert lifetime.state == "26299280"
    assert lifetime.attributes["friendly_name"] == "M4-TL-US 7890 Lifetime energy"


async def test_discover_m8_by_name(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """An M8 advert starts its own flow, so both models are found by name."""
    inject_advert(hass, NEW_ADDRESS, "M8-TL-US  SN: 7890")
    await hass.async_block_till_done(wait_background_tasks=True)
    (flow,) = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert flow["context"]["title_placeholders"] == {"name": "M8-TL-US 7890"}
