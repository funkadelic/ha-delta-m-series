"""Shared scenario and helpers for the outage fill tests."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

from bleak.exc import BleakError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.db_schema import Statistics, StatisticsShortTerm
from homeassistant.components.recorder.statistics import get_metadata, statistics_during_period
from homeassistant.core import HomeAssistant, State
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed, mock_restore_cache_with_extra_data
from pytest_homeassistant.components.bluetooth import generate_ble_device, patch_all_discovered_devices
from pytest_homeassistant.components.recorder.common import async_wait_recording_done, do_adhoc_statistics

from .captured import CURVE_ECHOES, SERIAL, ack_frame, number_frame
from .conftest import ADDRESS, NAME, FakeInverter, inject_advert, poll, setup_entry, state_of

START = datetime(2026, 12, 11, 19, 0, tzinfo=UTC)  # 11:00 at HA's test home
STEP = timedelta(minutes=5)
BASE = 26_000_000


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


async def advance(hass: HomeAssistant, inverter: FakeInverter, freezer: FrozenDateTimeFactory, until: datetime) -> None:
    """Poll in 5-minute steps without waiting for background tasks, which would wait for the recorder too."""
    inverter.connect_error = None
    while dt_util.utcnow() < until:
        freezer.tick(STEP)
        produce(inverter, dt_util.utcnow())
        with patch_all_discovered_devices([generate_ble_device(address=ADDRESS, name=NAME)]):
            inject_advert(hass)
            async_fire_time_changed(hass)
            for _ in range(50):
                await asyncio.sleep(0)
            await hass.async_block_till_done()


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


async def restart(hass: HomeAssistant, entry: MockConfigEntry, freezer: FrozenDateTimeFactory, read_at: datetime) -> None:
    """Home Assistant down from 20:20 to 23:05, with a last stored reading from read_at."""
    last = state_of(hass, "lifetime_energy")
    first = (await hours(hass, "lifetime_energy"))["19:00"]
    power = state_of(hass, "ac_power").entity_id
    await hass.config_entries.async_unload(entry.entry_id)
    await async_wait_recording_done(hass)
    # At startup the recorder fills its own downtime with the last state.
    recorder = get_instance(hass)
    ids = {last.entity_id, power}
    metadata = await recorder.async_add_executor_job(lambda: get_metadata(hass, statistic_ids=ids))
    # hours() reads in Wh, the sensor's statistics are kept in kWh.
    now = counter(START + STEP * 16)
    energy = {"state": now / 1000, "sum": (now - first["state"] + first["sum"]) / 1000}
    for entity_id, values in ((last.entity_id, energy), (power, {"mean": 900, "min": 900, "max": 900})):
        fine = [{"start": START + STEP * n, **values} for n in range(16, 49)]
        recorder.async_import_statistics(metadata[entity_id][1], fine, StatisticsShortTerm)
        whole = [{"start": START + timedelta(hours=n), **values} for n in (1, 2, 3)]
        recorder.async_import_statistics(metadata[entity_id][1], whole, Statistics)
    stored = {
        "native_value": counter(read_at),
        "native_unit_of_measurement": "Wh",
        "read_at": read_at.isoformat(),
        "read_value": counter(read_at),
    }
    # Its own time is later: a start without the inverter writes the old value again.
    state = State(last.entity_id, last.state, last.attributes, last_updated=START + timedelta(hours=3))
    mock_restore_cache_with_extra_data(hass, [(state, stored)])
    freezer.move_to(START + timedelta(hours=4, minutes=5))
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def unchanged_after_return(
    hass: HomeAssistant, inverter: FakeInverter, freezer: FrozenDateTimeFactory, minutes: int = 20
) -> None:
    before = [await hours(hass, key) for key in ("lifetime_energy", "ac_power")]
    await run(hass, inverter, freezer, START + timedelta(hours=4, minutes=minutes))
    assert [await hours(hass, key) for key in ("lifetime_energy", "ac_power")] == before
