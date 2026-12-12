"""Setup, polling and teardown of an M4 entry against a fake inverter."""

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from custom_components.delta_m_series.client import BY_KEY
from custom_components.delta_m_series.const import DOMAIN

from .captured import SERIAL
from .conftest import ADDRESS, MODEL, FakeInverter, poll, setup_entry, state_of

DAY_STATES = [
    ("lifetime_energy", "26299280", "Wh"),
    ("today_energy", "1299", "Wh"),
    ("ac_power", "1003", "W"),
    ("ac_voltage", "244", "V"),
    ("ac_current", "4.4", "A"),
    ("ac_frequency", "60.04", "Hz"),
]


async def test_day_readings_reach_home_assistant(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """The six captured midday readings must show with Energy-dashboard metadata on one held link."""
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.unique_id == SERIAL
    for key, value, unit in DAY_STATES:
        state = state_of(hass, key)
        assert (state.state, state.attributes["unit_of_measurement"]) == (value, unit)
    for key in ("lifetime_energy", "today_energy"):
        assert state_of(hass, key).attributes["device_class"] == "energy"
        assert state_of(hass, key).attributes["state_class"] == "total_increasing"
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, SERIAL), entry.entry_id)
    assert device is not None
    assert (device.serial_number, device.model) == (SERIAL, MODEL)
    assert entry.runtime_data.update_interval == timedelta(seconds=30)

    await poll(hass, freezer)
    await poll(hass, freezer)
    assert len(fake_inverter.connections) == 1
    writes = fake_inverter.connections[0]
    assert writes[0] == BY_KEY["serial_number"].request
    assert len(writes) == 1 + 3 * 6
    assert fake_inverter.connect_addresses == [ADDRESS]
    assert fake_inverter.max_attempts == [2]
