"""Outages filled in Home Assistant's statistics, against a real in-memory recorder."""

import logging
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from bleak.exc import BleakError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.recorder import Recorder, get_instance
from homeassistant.components.recorder.db_schema import Statistics
from homeassistant.components.recorder.statistics import get_metadata, statistics_during_period
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry, mock_restore_cache_with_extra_data
from pytest_homeassistant.components.bluetooth import generate_ble_device, patch_all_discovered_devices
from pytest_homeassistant.components.recorder.common import async_wait_recording_done, do_adhoc_statistics

from custom_components.delta_m_series.backfill import fine_power_rows
from custom_components.delta_m_series.gaps import Gap

from .captured import CURVE_ECHOES, SERIAL, ack_frame, nak_frame, number_frame
from .conftest import ADDRESS, NAME, FakeInverter, poll, setup_entry, state_of

START = datetime(2026, 12, 11, 19, 0, tzinfo=UTC)  # 11:00 at HA's test home
STEP = timedelta(minutes=5)
BASE = 26_000_000


@pytest.fixture(autouse=True)
def _custom_integrations(recorder_mock: Recorder, enable_custom_integrations: None) -> None:
    """The recorder has to exist before Home Assistant starts."""


@pytest.fixture
def sunny(fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory) -> Generator[FakeInverter]:
    freezer.move_to(START)
    yield fake_inverter


def watts(at: datetime) -> int:
    """1200 Wh every hour, but 2400 from 21:00 to 22:00 UTC; from 20:00 to 21:00 more of it after the link is lost."""
    if at.hour == 20:
        return 900 if at.minute < 20 else 1350
    return 0 if at < START else 2400 if at.hour == 21 else 1200


def counter(at: datetime) -> int:
    return BASE + sum(watts(START + STEP * n) for n in range((at - START) // STEP)) // 12


def produce(inverter: FakeInverter, at: datetime) -> None:
    """What the inverter would answer at this moment."""
    data = b"".join(watts(at - STEP * n).to_bytes(2, "big") for n in range(193, 0, -1))
    inverter.replies |= {
        "lifetime_energy": ack_frame("lifetime_energy", counter(at).to_bytes(8, "big")),
        "ac_power": number_frame("ac_power", watts(at)),
        **CURVE_ECHOES,
        **{f"curve_{n + 1}": ack_frame(f"curve_{n + 1}", data[n * 126 : (n + 1) * 126]) for n in range(4)},
    }


async def run(
    hass: HomeAssistant, inverter: FakeInverter, freezer: FrozenDateTimeFactory, until: datetime, down: bool = False
) -> None:
    """Go on in 5-minute steps, with Home Assistant compiling its own statistics at each."""
    if down:
        inverter.connect_error = BleakError("out of range")
        inverter.drop()
    else:
        inverter.connect_error = None
    while dt_util.utcnow() < until:
        produce(inverter, dt_util.utcnow() + STEP)
        with patch_all_discovered_devices([generate_ble_device(address=ADDRESS, name=NAME)]):  # one patch runs out in hours
            await poll(hass, freezer, seconds=300)
        await async_wait_recording_done(hass)
        do_adhoc_statistics(hass)
        await async_wait_recording_done(hass)


async def hours(hass: HomeAssistant, key: str, period: str = "hour") -> dict[str, dict[str, Any]]:
    """The statistics of a sensor, by UTC start time."""
    entity_id = state_of(hass, key).entity_id
    await async_wait_recording_done(hass)
    rows = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        START - timedelta(days=1),
        None,
        {entity_id},
        period,
        {"energy": "Wh", "power": "W"},
        {"change", "sum", "state", "mean", "min", "max"},
    )
    return {f"{datetime.fromtimestamp(row['start'], UTC):%H:%M}": dict(row) for row in rows.get(entity_id, [])}


def curve_reads(inverter: FakeInverter) -> int:
    return sum(write[4:6] == b"\x78\xe4" for writes in inverter.connections for write in writes)


async def outage(hass: HomeAssistant, inverter: FakeInverter, freezer: FrozenDateTimeFactory) -> MockConfigEntry:
    """Read from 19:00, lose the link from 20:20 to 23:10."""
    produce(inverter, START)
    entry = await setup_entry(hass, unique_id=SERIAL)
    await run(hass, inverter, freezer, START + timedelta(hours=1, minutes=20))
    await run(hass, inverter, freezer, START + timedelta(hours=4, minutes=5), down=True)
    return entry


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
    assert {mark: rows[mark] for mark in before} == before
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
    assert "Filled only the hours of sensor.m4_tl_us_7890_ac_power" in caplog.text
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


async def test_hours_home_assistant_was_down_are_added(
    hass: HomeAssistant, sunny: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """While Home Assistant is down nobody writes rows at all, and only the restored state tells when that began."""
    produce(sunny, START)
    entry = await setup_entry(hass, unique_id=SERIAL)
    await run(hass, sunny, freezer, START + timedelta(hours=1, minutes=20))
    last = state_of(hass, "lifetime_energy")
    await hass.config_entries.async_unload(entry.entry_id)
    stored = State(last.entity_id, last.state, last.attributes, last_updated=dt_util.utcnow())
    mock_restore_cache_with_extra_data(hass, [(stored, {"native_value": int(last.state), "native_unit_of_measurement": "Wh"})])
    freezer.move_to(START + timedelta(hours=4, minutes=5))
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await run(hass, sunny, freezer, START + timedelta(hours=5, minutes=5))
    rows = await hours(hass, "lifetime_energy")
    assert [round(rows[hour]["change"]) for hour in ("20:00", "21:00", "22:00")] == pytest.approx([1300, 2400, 1200], abs=5)
    assert rows["23:00"]["state"] - rows["19:00"]["state"] == rows["23:00"]["sum"] - rows["19:00"]["sum"]


async def unchanged_after_return(
    hass: HomeAssistant, inverter: FakeInverter, freezer: FrozenDateTimeFactory, minutes: int = 20
) -> None:
    before = [await hours(hass, key) for key in ("lifetime_energy", "ac_power")]
    await run(hass, inverter, freezer, START + timedelta(hours=4, minutes=minutes))
    assert [await hours(hass, key) for key in ("lifetime_energy", "ac_power")] == before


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
    monkeypatch.setitem(globals(), "counter", lambda at: real(at) + 3000)
    await unchanged_after_return(hass, sunny, freezer)
    assert "Not filling the outage of M4-TL-US 7890" in caplog.text
    assert "but the counter rose" in caplog.text
    assert curve_reads(sunny) == 1


async def test_edited_statistics_are_left_alone(
    hass: HomeAssistant, sunny: FakeInverter, freezer: FrozenDateTimeFactory, caplog: pytest.LogCaptureFixture
) -> None:
    """After a manual correction the sum no longer follows the counter, so there is nothing safe to add to."""
    await outage(hass, sunny, freezer)
    get_instance(hass).async_adjust_statistics(state_of(hass, "lifetime_energy").entity_id, START + timedelta(hours=2), 500, "Wh")
    await unchanged_after_return(hass, sunny, freezer)
    assert "were edited" in caplog.text


async def test_a_refused_curve_is_asked_again(
    hass: HomeAssistant, sunny: FakeInverter, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refusal, such as at night, must not lose the outage while the curve still covers it."""
    await outage(hass, sunny, freezer)
    monkeypatch.setitem(CURVE_ECHOES, "curve_count", nak_frame("curve_count"))
    await unchanged_after_return(hass, sunny, freezer)
    monkeypatch.undo()
    await run(hass, sunny, freezer, START + timedelta(hours=4, minutes=35))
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


def test_fine_rows_start_on_home_assistants_marks() -> None:
    """The recorder looks its 5-minute rows up by exact start time, and a curve is never read on the mark."""
    end = START + timedelta(hours=1, minutes=2, seconds=20)
    gap = Gap(START + timedelta(minutes=12), START + timedelta(minutes=41), 0, 500)
    rows = fine_power_rows(gap, [], [1000] * 12, end)
    assert [row["start"] for row in rows] == [START + timedelta(minutes=minute) for minute in (10, 15, 20, 25, 30, 35)]
