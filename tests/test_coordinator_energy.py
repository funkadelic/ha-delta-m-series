"""Energy counters: lifetime never steps down or to 0, today passes through."""

import logging

import pytest
from bleak.exc import BleakError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.delta_m_series.const import GAP_MIN_SECONDS
from custom_components.delta_m_series.power_curve import CURVE_SPAN

from .captured import M4_DAY_REPLIES, M4_DAY_VALUES, M4_NIGHT_REPLIES, ack_frame, nak_frame
from .conftest import FakeInverter, poll, setup_entry, state_of


def warnings_of(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name.startswith("custom_components") and r.levelno == logging.WARNING]


def lifetime(value: int) -> str:
    return ack_frame("lifetime_energy", value.to_bytes(8, "big"))


def today(value: int) -> str:
    return ack_frame("today_energy", value.to_bytes(4, "big"))


async def test_lifetime_zero_never_published(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A 0 lifetime reading would make the Energy dashboard add the whole counter as new production."""
    fake_inverter.replies["lifetime_energy"] = lifetime(0)
    await setup_entry(hass)
    assert state_of(hass, "lifetime_energy").state == "unknown"
    fake_inverter.replies["lifetime_energy"] = M4_DAY_REPLIES["lifetime_energy"]
    await poll(hass, freezer)
    assert state_of(hass, "lifetime_energy").state == "26299280"


async def test_lifetime_lower_value_rejected(
    hass: HomeAssistant,
    fake_inverter: FakeInverter,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A lower lifetime reading must be ignored once per episode, and a higher one accepted again."""
    await setup_entry(hass)
    fake_inverter.replies["lifetime_energy"] = M4_NIGHT_REPLIES["lifetime_energy"]
    caplog.set_level(logging.WARNING, logger="custom_components.delta_m_series")
    for _ in range(2):
        await poll(hass, freezer)
        assert state_of(hass, "lifetime_energy").state == "26299280"
    warnings = warnings_of(caplog)
    assert len(warnings) == 1
    assert "26297981" in warnings[0]
    assert "26299280" in warnings[0]

    fake_inverter.replies["lifetime_energy"] = lifetime(26299300)
    await poll(hass, freezer)
    assert state_of(hass, "lifetime_energy").state == "26299300"

    fake_inverter.replies["lifetime_energy"] = M4_NIGHT_REPLIES["lifetime_energy"]
    await poll(hass, freezer)
    assert state_of(hass, "lifetime_energy").state == "26299300"
    assert len(warnings_of(caplog)) == 2


async def test_lifetime_jump_rejected_until_time_allows_it(
    hass: HomeAssistant,
    fake_inverter: FakeInverter,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A step the inverter could not have produced yet must stay out of the Energy dashboard until time allows it."""
    caplog.set_level(logging.WARNING, logger="custom_components.delta_m_series")
    await setup_entry(hass)
    fake_inverter.replies["lifetime_energy"] = lifetime(26299680)
    for _ in range(6):
        await poll(hass, freezer)
        assert state_of(hass, "lifetime_energy").state == "26299280"
    warnings = warnings_of(caplog)
    assert len(warnings) == 1
    assert "26299680" in warnings[0]
    await poll(hass, freezer)
    assert state_of(hass, "lifetime_energy").state == "26299680"


async def test_lifetime_equal_value_accepted(
    hass: HomeAssistant,
    fake_inverter: FakeInverter,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A flat counter overnight is normal and must neither be rejected nor warned about."""
    caplog.set_level(logging.WARNING, logger="custom_components.delta_m_series")
    await setup_entry(hass)
    await poll(hass, freezer)
    assert state_of(hass, "lifetime_energy").state == "26299280"
    assert not warnings_of(caplog)


async def test_lifetime_nak_keeps_last_good(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A NAK on lifetime must keep the last good value, not blank the counter."""
    await setup_entry(hass)
    fake_inverter.replies["lifetime_energy"] = nak_frame("lifetime_energy")
    await poll(hass, freezer)
    state = state_of(hass, "lifetime_energy")
    assert state.state == "26299280"


async def test_today_follows_the_midnight_reset_one_poll_late(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A lone low reading must not show, but the reset to 0 must follow once a second reading confirms it."""
    fake_inverter.replies["today_energy"] = today(6927)
    await setup_entry(hass)
    assert state_of(hass, "today_energy").state == "6927"
    fake_inverter.replies["today_energy"] = today(0)
    await poll(hass, freezer)
    assert state_of(hass, "today_energy").state == "6927"
    await poll(hass, freezer)
    assert state_of(hass, "today_energy").state == "0"
    fake_inverter.replies["today_energy"] = nak_frame("today_energy")
    await poll(hass, freezer)
    assert state_of(hass, "today_energy").state == "0"


async def test_without_a_recorder_an_outage_is_still_dropped_once_the_curve_has_lost_it(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """Nothing fills it there, so it would be kept, and stored, for good."""
    entry = await setup_entry(hass)
    fake_inverter.connect_error = BleakError("out of range")
    fake_inverter.drop()
    await poll(hass, freezer, seconds=GAP_MIN_SECONDS + 1)
    fake_inverter.connect_error = None
    fake_inverter.replies["lifetime_energy"] = lifetime(M4_DAY_VALUES["lifetime_energy"] + 500)
    await poll(hass, freezer)
    assert len(entry.runtime_data.gaps.pending) == 1
    await poll(hass, freezer, seconds=int(CURVE_SPAN.total_seconds()) + 1)
    assert entry.runtime_data.gaps.pending == ()
