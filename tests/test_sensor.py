"""Sensor states at night and on failed polls."""

from bleak.exc import BleakError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from .captured import M4_DAY_REPLIES, M4_DAY_VALUES, M4_NIGHT_REPLIES, nak_frame
from .conftest import FakeInverter, poll, setup_entry, state_of

AC_KEYS = ("ac_power", "ac_voltage", "ac_current", "ac_frequency")


async def test_night_ac_unavailable_energy_held(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A NAKed AC reading must not show as 0 or unknown, and the energy counters must keep their numbers."""
    fake_inverter.replies.update({key: M4_NIGHT_REPLIES[key] for key in AC_KEYS})
    await setup_entry(hass)
    for key in AC_KEYS:
        assert state_of(hass, key).state == "unavailable"
    assert state_of(hass, "lifetime_energy").state == "26299280"
    assert state_of(hass, "today_energy").state == "1299"

    fake_inverter.replies.update(M4_DAY_REPLIES)
    await poll(hass, freezer)
    for key, value in M4_DAY_VALUES.items():
        assert float(state_of(hass, key).state) == value


async def test_night_failed_poll_keeps_energy(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A failed poll must blank the live readings but not the energy counters."""
    await setup_entry(hass)
    fake_inverter.errors["ac_voltage"] = BleakError("not connected")
    await poll(hass, freezer)
    for key in AC_KEYS:
        assert state_of(hass, key).state == "unavailable"
    assert state_of(hass, "lifetime_energy").state == "26299280"
    assert state_of(hass, "today_energy").state == "1299"


async def test_night_energy_unknown_before_first_value(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """With no good energy value yet, nothing may be invented: unknown after a poll, unavailable after a failure."""
    fake_inverter.replies["lifetime_energy"] = nak_frame("lifetime_energy")
    await setup_entry(hass)
    assert state_of(hass, "lifetime_energy").state == "unknown"
    assert state_of(hass, "today_energy").state == "1299"

    fake_inverter.errors["ac_voltage"] = BleakError("not connected")
    await poll(hass, freezer)
    assert state_of(hass, "lifetime_energy").state == "unavailable"

    del fake_inverter.errors["ac_voltage"]
    fake_inverter.replies.update(M4_DAY_REPLIES)
    await poll(hass, freezer)
    assert state_of(hass, "lifetime_energy").state == "26299280"
