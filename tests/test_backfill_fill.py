"""Outages filled in Home Assistant's statistics, against a real in-memory recorder."""

import logging
from collections.abc import Generator
from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.recorder import Recorder, get_instance
from homeassistant.components.recorder.db_schema import Statistics
from homeassistant.components.recorder.statistics import get_metadata
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.delta_m_series.backfill import DoesNotFit, fine_power_rows, lifetime_rows, measured_start, power_rows
from custom_components.delta_m_series.gaps import Gap

from .backfill_support import START, STEP, curve_reads, hours, outage, run, watts
from .captured import SERIAL
from .conftest import FakeInverter, state_of


@pytest.fixture(autouse=True)
def _custom_integrations(recorder_mock: Recorder, enable_custom_integrations: None) -> None:
    """The recorder has to exist before Home Assistant starts."""


@pytest.fixture
def sunny(fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory) -> Generator[FakeInverter]:
    freezer.move_to(START)
    yield fake_inverter


async def test_energy_lands_in_the_hours_it_was_made(
    hass: HomeAssistant, sunny: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """Without the fill, every missed Wh shows up in the hour the link returns."""
    await outage(hass, sunny, freezer)
    flat = await hours(hass, "lifetime_energy")
    assert flat["21:00"]["change"] == flat["22:00"]["change"] == 0

    await run(hass, sunny, freezer, START + timedelta(hours=5, minutes=5))
    rows = await hours(hass, "lifetime_energy")
    # A 5-minute reading on the hour counts for the next one, so 20:00 gains 100 Wh and the last hour lacks them.
    changes = {hour: round(row["change"]) for hour, row in rows.items() if hour != "19:00"}
    assert changes == pytest.approx({"20:00": 1300, "21:00": 2400, "22:00": 1200, "23:00": 1100}, abs=5)
    assert rows["23:00"]["state"] - rows["19:00"]["state"] == rows["23:00"]["sum"] - rows["19:00"]["sum"]
    assert curve_reads(sunny) == 1


async def test_ac_power_gets_only_the_hours_without_a_row(
    hass: HomeAssistant, sunny: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """Hours Home Assistant measured itself, even in part, keep its own averages."""
    await outage(hass, sunny, freezer)
    before = await hours(hass, "ac_power")
    assert set(before) == {"19:00", "20:00"}
    await run(hass, sunny, freezer, START + timedelta(hours=4, minutes=20))
    rows = await hours(hass, "ac_power")
    assert set(rows) == {"19:00", "20:00", "21:00", "22:00"}
    assert {hour: rows[hour] for hour in before} == before
    assert (rows["21:00"]["mean"], rows["22:00"]["mean"]) == (pytest.approx(2400), pytest.approx(1200))


async def test_the_power_graph_has_no_hole(hass: HomeAssistant, sunny: FakeInverter, freezer: FrozenDateTimeFactory) -> None:
    """The Energy dashboard draws recent days from 5-minute rows and ignores hourly ones once a day has any."""
    await outage(hass, sunny, freezer)
    before = await hours(hass, "ac_power", "5minute")
    assert "20:15" in before
    assert "21:00" not in before
    await run(hass, sunny, freezer, START + timedelta(hours=4, minutes=20))
    rows = await hours(hass, "ac_power", "5minute")
    marks = [START + STEP * n for n in range(2, 52)]  # the sensor's first row to 23:15
    assert list(rows) == [f"{mark:%H:%M}" for mark in marks]
    measured = [mark for mark in before if mark < "20:20"]
    assert [rows[mark] for mark in measured] == [before[mark] for mark in measured]
    filled = [mark for mark in marks if f"{mark:%H:%M}" not in before and mark < START + timedelta(hours=4)]
    assert len(filled) == 30  # 20:30 to 22:55
    assert [rows[f"{mark:%H:%M}"]["mean"] for mark in filled] == [watts(mark) for mark in filled]


async def test_hours_are_filled_even_if_the_recorder_changes(
    hass: HomeAssistant, sunny: FakeInverter, freezer: FrozenDateTimeFactory, caplog: pytest.LogCaptureFixture
) -> None:
    """The 5-minute rows go through a function Home Assistant does not promise to keep."""
    caplog.set_level(logging.INFO, logger="custom_components.delta_m_series")
    await outage(hass, sunny, freezer)
    real = Recorder.async_import_statistics

    def hourly_only(self: Recorder, metadata: Any, stats: Any, table: type) -> None:
        if table is not Statistics:
            raise TypeError("no such table")
        real(self, metadata, stats, table)

    with patch.object(Recorder, "async_import_statistics", hourly_only):
        await run(hass, sunny, freezer, START + timedelta(hours=4, minutes=20))
    assert (await hours(hass, "lifetime_energy"))["21:00"]["change"] == pytest.approx(2400, abs=5)
    warnings = [record.getMessage() for record in caplog.records if record.levelno == logging.WARNING]
    assert any("Filled only the hours of sensor.m4_tl_us_7890_ac_power" in line for line in warnings)
    assert set(await hours(hass, "ac_power")) == {"19:00", "20:00", "21:00", "22:00"}


async def test_statistics_in_another_unit_stay_in_it(
    hass: HomeAssistant, sunny: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """Choosing kWh for the sensor stores its statistics in kWh; Wh written there would be 1000 times too much."""
    registry = er.async_get(hass)
    for key, unit in (("lifetime_energy", "kWh"), ("ac_power", "kW")):
        created = registry.async_get_or_create("sensor", "delta_m_series", f"{SERIAL}_{key}")
        registry.async_update_entity_options(created.entity_id, "sensor", {"unit_of_measurement": unit})
    await outage(hass, sunny, freezer)
    await run(hass, sunny, freezer, START + timedelta(hours=4, minutes=20))
    assert (await hours(hass, "lifetime_energy"))["21:00"]["change"] == pytest.approx(2400, abs=5)
    assert (await hours(hass, "ac_power"))["21:00"]["mean"] == pytest.approx(2400)
    ids = {state_of(hass, key).entity_id for key in ("lifetime_energy", "ac_power")}
    metadata = await get_instance(hass).async_add_executor_job(lambda: get_metadata(hass, statistic_ids=ids))
    assert {meta["unit_of_measurement"] for _, meta in metadata.values()} == {"kWh", "kW"}


def test_fine_rows_start_on_home_assistants_marks() -> None:
    """The recorder looks its 5-minute rows up by exact start time, and a curve is never read on the mark."""
    end = START + timedelta(hours=1, minutes=2, seconds=20)
    gap = Gap(START + timedelta(minutes=12), START + timedelta(minutes=41), 0, 500)
    rows = fine_power_rows(gap, [], [1000] * 12, end)
    assert [row["start"] for row in rows] == [START + timedelta(minutes=minute) for minute in (10, 15, 20, 25, 30, 35)]


def test_night_adds_no_rows_but_replaces_made_up_ones() -> None:
    """AC power has no statistics at night, yet a restart after dark must not keep the last daylight value."""
    end = START + timedelta(hours=3)
    gap = Gap(START, end, 0, 500)
    dark = [0] * 36
    assert power_rows(gap, [], dark, end) == fine_power_rows(gap, [], dark, end) == []
    made_up: list[Any] = [{"start": (START + timedelta(hours=1)).timestamp(), "mean": 900}]
    assert [row["mean"] for row in power_rows(gap, made_up, dark, end)] == [0]
    assert [row["mean"] for row in fine_power_rows(gap, made_up, dark, end)] == [0]


def test_rows_after_the_return_do_not_move_the_start() -> None:
    gap = Gap(START, START + timedelta(minutes=62), 100, 900)
    rows: list[Any] = [
        {"start": (START + STEP * n).timestamp(), "state": state} for n, state in ((0, None), (1, 150), (2, 150), (12, 900))
    ]
    assert measured_start(gap, rows) == Gap(START + STEP * 2, gap.end, 150, 900)


@pytest.mark.parametrize("rows", [[], [{"start": START.timestamp(), "state": None, "sum": None}]])
def test_missing_statistics_are_not_reported_as_an_edit(rows: list[Any]) -> None:
    """The warning is all a user has to go on, and a fresh install has no edits."""
    with pytest.raises(DoesNotFit, match="no hourly statistics near the outage"):
        lifetime_rows(Gap(START, START + timedelta(hours=2), 0, 500), rows, {})
