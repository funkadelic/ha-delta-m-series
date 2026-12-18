"""Readings and statistics the fill must not trust or overwrite."""

import asyncio
from collections.abc import Generator
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from bleak.exc import BleakError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.recorder import Recorder, get_instance
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from . import backfill_support as support
from .backfill_support import (
    START,
    advance,
    counter,
    curve_reads,
    hours,
    outage,
    produce,
    run,
    unchanged_after_return,
)
from .captured import SERIAL, ack_frame, nak_frame
from .conftest import FakeInverter, poll, setup_entry, state_of, wh_of


@pytest.fixture(autouse=True)
def _custom_integrations(recorder_mock: Recorder, enable_custom_integrations: None) -> None:
    """The recorder has to exist before Home Assistant starts."""


@pytest.fixture
def sunny(fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory) -> Generator[FakeInverter]:
    freezer.move_to(START)
    yield fake_inverter


async def test_a_curve_that_does_not_match_the_counter_is_not_used(
    hass: HomeAssistant,
    sunny: FakeInverter,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A curve from another day would put made-up numbers in the history."""
    await outage(hass, sunny, freezer)
    real = counter
    monkeypatch.setattr(support, "counter", lambda at: real(at) + 3000)
    await unchanged_after_return(hass, sunny, freezer)
    assert "Not filling the outage of M4-TL-US 7890" in caplog.text
    assert "but the counter rose" in caplog.text
    assert [issue.translation_key for issue in ir.async_get(hass).issues.values()] == ["unfilled_outage"]
    assert curve_reads(sunny) == 1


async def test_rejected_readings_are_no_outage(
    hass: HomeAssistant, sunny: FakeInverter, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC power was measured all along, so its rows must not be replaced by the coarser curve."""
    produce(sunny, START)
    await setup_entry(hass, unique_id=SERIAL)
    await run(hass, sunny, freezer, START + timedelta(minutes=20))
    real = counter
    monkeypatch.setattr(support, "counter", lambda at: real(at) - 5000)
    await run(hass, sunny, freezer, START + timedelta(minutes=40))
    monkeypatch.undo()
    await run(hass, sunny, freezer, START + timedelta(minutes=60))
    assert wh_of(hass, "lifetime_energy") == str(counter(START + timedelta(minutes=60)))
    assert curve_reads(sunny) == 0


async def test_edited_statistics_are_left_alone(
    hass: HomeAssistant, sunny: FakeInverter, freezer: FrozenDateTimeFactory, caplog: pytest.LogCaptureFixture
) -> None:
    """After a manual correction the sum no longer follows the counter, so there is nothing safe to add to."""
    await outage(hass, sunny, freezer)
    get_instance(hass).async_adjust_statistics(state_of(hass, "lifetime_energy").entity_id, START + timedelta(hours=2), 500, "Wh")
    await unchanged_after_return(hass, sunny, freezer)
    assert "were edited" in caplog.text


@pytest.mark.parametrize("reply", [nak_frame("curve_count"), ack_frame("curve_4", b"")])
async def test_a_refused_or_short_curve_is_asked_again(
    hass: HomeAssistant, sunny: FakeInverter, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch, reply: str
) -> None:
    """It must cost neither the poll's readings nor the outage, while the curve still covers it."""
    await outage(hass, sunny, freezer)
    key = "curve_count" if reply == nak_frame("curve_count") else "curve_4"
    real = produce

    def spoiled(inverter: FakeInverter, at: datetime) -> None:
        real(inverter, at)
        inverter.replies[key] = reply

    monkeypatch.setattr(support, "produce", spoiled)
    await unchanged_after_return(hass, sunny, freezer)
    assert state_of(hass, "ac_power").state == "1200"
    monkeypatch.undo()
    await run(hass, sunny, freezer, START + timedelta(hours=4, minutes=35))
    assert (await hours(hass, "lifetime_energy"))["21:00"]["change"] == pytest.approx(2400, abs=5)


async def test_a_database_error_does_not_lose_the_outage(
    hass: HomeAssistant, sunny: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A locked database is usually free again a few minutes later."""
    await outage(hass, sunny, freezer)
    with patch("custom_components.delta_m_series.backfill.get_metadata", side_effect=OSError("database is locked")):
        await unchanged_after_return(hass, sunny, freezer)
    await run(hass, sunny, freezer, START + timedelta(hours=4, minutes=35))
    assert (await hours(hass, "lifetime_energy"))["21:00"]["change"] == pytest.approx(2400, abs=5)


async def test_a_busy_recorder_does_not_hold_back_readings(
    hass: HomeAssistant, sunny: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A database migration can keep the recorder busy for minutes."""
    await outage(hass, sunny, freezer)
    free = asyncio.Event()
    until = START + timedelta(hours=4, minutes=20)
    with patch.object(Recorder, "async_block_till_done", lambda _self: free.wait()):
        await advance(hass, sunny, freezer, until)
        assert curve_reads(sunny) == 1
        assert wh_of(hass, "lifetime_energy") == str(counter(until))
        free.set()
        await hass.async_block_till_done(wait_background_tasks=True)
    assert (await hours(hass, "lifetime_energy"))["21:00"]["change"] == pytest.approx(2400, abs=5)


async def test_sensors_without_statistics_are_skipped(
    hass: HomeAssistant, sunny: FakeInverter, freezer: FrozenDateTimeFactory, caplog: pytest.LogCaptureFixture
) -> None:
    """Sensors the user excluded from the recorder must not appear in it."""
    produce(sunny, START)
    await setup_entry(hass, unique_id=SERIAL)
    await hass.async_block_till_done(wait_background_tasks=True)
    sunny.connect_error = BleakError("out of range")
    sunny.drop()
    freezer.move_to(START + timedelta(hours=2))
    produce(sunny, START + timedelta(hours=2))
    sunny.connect_error = None
    await poll(hass, freezer)
    await poll(hass, freezer, seconds=150)
    assert curve_reads(sunny) == 1
    assert await hours(hass, "lifetime_energy") == await hours(hass, "ac_power") == {}
    assert "Not filling" not in caplog.text
