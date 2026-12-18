"""Discovery by advertised name: the flow lists, confirms and never connects."""

import pytest
from bluetooth_data_tools import monotonic_time_coarse
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_IGNORE, ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.bluetooth import generate_advertisement_data, generate_ble_device

from custom_components.delta_m_series.const import CONF_KEY, CONF_MODEL, DOMAIN

from .captured import SERIAL
from .conftest import ADDRESS, KEY, MODEL, NAME, NEW_ADDRESS, TITLE, FakeInverter, inject_advert, state_of, wh_of


def service_info(address: str = ADDRESS, name: str = NAME) -> BluetoothServiceInfoBleak:
    """An advert as the Bluetooth manager hands it to a discovery flow."""
    return BluetoothServiceInfoBleak(
        name=name,
        address=address,
        rssi=-60,
        manufacturer_data={},
        service_data={},
        service_uuids=[],
        source="local",
        device=generate_ble_device(address=address, name=name),
        advertisement=generate_advertisement_data(local_name=name),
        connectable=True,
        time=monotonic_time_coarse(),
        tx_power=None,
    )


async def discover(hass: HomeAssistant, address: str = ADDRESS, name: str = NAME) -> dict:
    """Start a discovery flow the way the Bluetooth manager does."""
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info(address, name)
    )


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
    assert wh_of(hass, "lifetime_energy") == "26299280"
    assert lifetime.attributes["friendly_name"] == "M4-TL-US 7890 Lifetime energy"


async def test_discover_m8_by_name(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """An M8 advert starts its own flow, so both models are found by name."""
    inject_advert(hass, NEW_ADDRESS, "M8-TL-US  SN: 7890")
    await hass.async_block_till_done(wait_background_tasks=True)
    (flow,) = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert flow["context"]["title_placeholders"] == {"name": "M8-TL-US 7890"}


async def test_same_suffix_m4_and_m8_are_two_entries(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """An M8 sharing the M4's 4 digits must not be taken for the M4."""
    MockConfigEntry(domain=DOMAIN, unique_id=KEY, data={CONF_ADDRESS: ADDRESS, CONF_KEY: KEY}).add_to_hass(hass)
    result = await discover(hass, NEW_ADDRESS, "M8-TL-US  SN: 7890")
    assert result["step_id"] == "bluetooth_confirm"
    created = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert created["data"][CONF_KEY] == "M8-7890"
    keys = {entry.data[CONF_KEY] for entry in hass.config_entries.async_entries(DOMAIN)}
    assert keys == {KEY, "M8-7890"}


async def test_ignored_entry_blocks_flow(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """An ignored inverter has no data and must end the flow quietly, not crash the key lookup."""
    MockConfigEntry(domain=DOMAIN, unique_id=KEY, source=SOURCE_IGNORE, data={}).add_to_hass(hass)
    result = await discover(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_second_flow_for_one_inverter_is_in_progress(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """Two adverts must not leave two confirm prompts for one inverter."""
    first = await discover(hass)
    second = await discover(hass)
    assert second["type"] is FlowResultType.ABORT
    assert second["reason"] == "already_in_progress"
    await hass.config_entries.flow.async_configure(first["flow_id"], {})
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


@pytest.mark.parametrize("name", ["M4-TL-US  SN: 0012", "M4-TL-US  SN: 0012  "])
async def test_suffix_keeps_leading_zeros(hass: HomeAssistant, fake_inverter: FakeInverter, name: str) -> None:
    """The suffix is text, so 0012 must not become 12, and trailing spaces are harmless."""
    result = await discover(hass, name=name)
    created = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert created["title"] == "M4-TL-US 0012"
    assert created["data"][CONF_KEY] == "M4-0012"


@pytest.mark.parametrize(
    "name",
    [
        "",
        ADDRESS,
        "M4-TL-US",
        "M4-TL-US  SN: ",
        "m4-tl-us  SN: 7890",
        "M4-TL-US  SN: ٧٨٩٠",
        "M4-TL-US  SN: 789",
        "M4-TL-US  SN: 78901",
        "M3-TL-US  SN: 7890",
        "M10-TL-EU  SN: 7890",
        "M4-TL-US  SN: 7890 extra",
    ],
)
async def test_not_supported_names(hass: HomeAssistant, fake_inverter: FakeInverter, name: str) -> None:
    """Only the inverters' own advertised names may start a setup."""
    result = await discover(hass, name=name)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_supported"
    assert hass.config_entries.async_entries(DOMAIN) == []
