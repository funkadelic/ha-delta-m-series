"""Sensor states at night and on failed polls."""

import pytest
from bleak.exc import BleakError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import EntityCategory

from custom_components.delta_m_series.const import NAK_BACKOFF_COUNT

from .captured import M4_DAY_REPLIES, M4_DAY_VALUES, M4_NIGHT_REPLIES, ack_frame, nak_frame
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


async def test_stray_nak_keeps_live_readings_until_night(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """One or two stray AC NAKs must not blank the live readings, and a third must read as night."""
    await setup_entry(hass)
    fake_inverter.replies.update({key: nak_frame(key) for key in AC_KEYS})
    for _ in range(NAK_BACKOFF_COUNT - 1):
        await poll(hass, freezer)
        for key in AC_KEYS:
            assert float(state_of(hass, key).state) == M4_DAY_VALUES[key]
    await poll(hass, freezer)
    for key in AC_KEYS:
        assert state_of(hass, key).state == "unavailable"


async def test_stray_nak_after_a_failed_poll_shows_nothing(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """Readings from before a failed poll are stale and must not come back as live."""
    await setup_entry(hass)
    fake_inverter.errors["ac_voltage"] = BleakError("not connected")
    await poll(hass, freezer)
    del fake_inverter.errors["ac_voltage"]
    fake_inverter.replies.update({key: nak_frame(key) for key in AC_KEYS})
    await poll(hass, freezer)
    for key in AC_KEYS:
        assert state_of(hass, key).state == "unavailable"


async def test_only_a_power_nak_keeps_live_readings(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A NAK on voltage alone, with 0 W reported, is that sensor's own gap and must not borrow the old value."""
    await setup_entry(hass)
    fake_inverter.replies["ac_power"] = ack_frame("ac_power", (0).to_bytes(2, "big"))
    fake_inverter.replies["ac_voltage"] = nak_frame("ac_voltage")
    await poll(hass, freezer)
    assert state_of(hass, "ac_voltage").state == "unavailable"
    assert state_of(hass, "ac_power").state == "0"


@pytest.mark.parametrize("key", ["status_code", "error_code"])
async def test_codes_are_plain_diagnostic_numbers(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, key: str
) -> None:
    """A code shows as the raw number, and a missing one is unavailable, never 0."""
    await setup_entry(hass)
    state = state_of(hass, key)
    assert state.state == "0"
    for attribute in ("device_class", "state_class", "unit_of_measurement", "options"):
        assert attribute not in state.attributes
    entry = er.async_get(hass).async_get(state.entity_id)
    assert entry is not None
    assert entry.entity_category is EntityCategory.DIAGNOSTIC

    fake_inverter.replies[key] = ack_frame(key, b"\xc8")
    await poll(hass, freezer)
    assert state_of(hass, key).state == "200"
    for reply in (nak_frame(key), ack_frame(key, b"")):
        fake_inverter.replies[key] = reply
        await poll(hass, freezer)
        assert state_of(hass, key).state == "unavailable"
        assert state_of(hass, "ac_power").state == "1003"
