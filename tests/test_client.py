"""Client behavior: NAK replies, rejected serials, and concurrent or stale reads."""

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant

from custom_components.delta_m_series.client import BY_KEY

from .captured import M4_NIGHT_REPLIES, ack_frame, nak_frame
from .conftest import FakeInverter, setup_entry


async def test_nak_night_poll_gives_no_value(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """A night NAK must blank the AC values, not fail the poll or drop the energy counters."""
    fake_inverter.replies.update(M4_NIGHT_REPLIES)
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.LOADED
    coordinator = entry.runtime_data
    assert coordinator.last_update_success is True
    data = coordinator.data
    assert (data.ac_power, data.ac_voltage, data.ac_current, data.ac_frequency) == (None, None, None, None)
    assert (data.lifetime_energy, data.today_energy) == (26297981, 6660)
    assert fake_inverter.clients[0].is_connected


@pytest.mark.parametrize(
    "reply",
    [nak_frame("serial_number"), ack_frame("serial_number", b"\x00\x00  ")],
    ids=["nak_serial", "empty_serial"],
)
async def test_missing_serial_rejects_the_connection(hass: HomeAssistant, fake_inverter: FakeInverter, reply: str) -> None:
    """A link that cannot prove which inverter it reached must be dropped before anything else is read."""
    fake_inverter.replies["serial_number"] = reply
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert fake_inverter.connections
    assert all(writes == [BY_KEY["serial_number"].request] for writes in fake_inverter.connections)
    assert not fake_inverter.clients[-1].is_connected
