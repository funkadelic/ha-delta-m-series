"""Fill the hours of an outage in Home Assistant's statistics from the inverter's power curve.

Imported only while the recorder runs: without it there is nothing to fill.
"""

import logging
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Final

from homeassistant.components.recorder import get_instance, is_entity_recorded
from homeassistant.components.recorder.models import StatisticData, StatisticMetaData
from homeassistant.components.recorder.statistics import (
    StatisticsRow,
    async_import_statistics,
    get_metadata,
    statistics_during_period,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfEnergy, UnitOfPower
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.util.unit_conversion import EnergyConverter, PowerConverter

from .const import CURVE_ERROR_SHARE, CURVE_ERROR_WH, DOMAIN, FILL_ATTEMPTS
from .gaps import Gap
from .issues import raise_unfilled
from .power_curve import SAMPLE_INTERVAL, floor_hour, hourly_energy, timed

_LOGGER = logging.getLogger(__name__)

_HOUR: Final = timedelta(hours=1)
_UNITS: Final = {"energy": UnitOfEnergy.WATT_HOUR, "power": UnitOfPower.WATT}


class DoesNotFit(Exception):
    """The curve, the counter and the statistics disagree: filling would invent numbers, now or later."""


def _start(row: StatisticsRow) -> datetime:
    return datetime.fromtimestamp(row["start"], UTC)


def lifetime_rows(gap: Gap, rows: Sequence[StatisticsRow], energy: dict[datetime, float]) -> list[StatisticData]:
    """The hours before the link returned, with the counter rising along the curve.

    The hour of the return and later ones already hold the right total, so they stay as they are.
    """
    pairs = ((row["state"], row["sum"]) for row in rows)
    offsets = {round(total - state) for state, total in pairs if state is not None and total is not None}
    if not offsets:
        raise DoesNotFit("lifetime energy has no hourly statistics near the outage to add to")
    if max(offsets) - min(offsets) > 1:
        raise DoesNotFit("the statistics of lifetime energy were edited, or hold a reset")
    offset = min(offsets)
    counter, hour, filled = float(gap.start_wh), floor_hour(gap.start), []
    while hour < floor_hour(gap.end):
        counter += energy.get(hour, 0.0)
        filled.append(StatisticData(start=hour, state=round(counter), sum=round(counter) + offset))
        hour += _HOUR
    return filled


def measured_start(gap: Gap, rows: Sequence[StatisticsRow]) -> Gap:
    """Start later if the 5-minute rows hold newer readings: after a crash the stored one can be minutes old."""
    for row in rows:
        state, until = row["state"], _start(row) + SAMPLE_INTERVAL
        if state is not None and state > gap.start_wh + 1 and until < gap.end:
            gap = replace(gap, start=until, start_wh=round(state))
    return gap


def power_rows(gap: Gap, rows: Sequence[StatisticsRow], samples: Sequence[int], end: datetime) -> list[StatisticData]:
    """Mean, lowest and highest AC power of the hours Home Assistant did not measure.

    Rows inside the gap are no measurement: after a restart it fills its own downtime with the last state.
    """
    known = {_start(row) for row in rows}
    hours: defaultdict[datetime, list[int]] = defaultdict(list)
    for start, watts in timed(samples, end):
        hours[floor_hour(start)].append(watts)
    return [
        StatisticData(start=hour, mean=sum(watts) / len(watts), min=min(watts), max=max(watts))
        for hour, watts in hours.items()
        if floor_hour(gap.start) <= hour < floor_hour(gap.end)
        and (hour >= gap.start or hour not in known)
        and (max(watts) > 0 or hour in known)  # no new rows at night
    ]


def fine_power_rows(gap: Gap, rows: Sequence[StatisticsRow], samples: Sequence[int], end: datetime) -> list[StatisticData]:
    """One row per sample, on Home Assistant's 5-minute marks, where it did not measure."""
    known = {_start(row) for row in rows}
    filled = []
    for start, watts in timed(samples, end):
        middle = start + SAMPLE_INTERVAL / 2
        mark = middle - (middle - floor_hour(middle)) % SAMPLE_INTERVAL
        if not gap.start < mark + SAMPLE_INTERVAL <= gap.end:
            continue
        if (mark >= gap.start or mark not in known) and (watts > 0 or mark in known):  # no new rows at night
            filled.append(StatisticData(start=mark, mean=watts, min=watts, max=watts))
    return filled


def _in_unit(rows: list[StatisticData], metadata: StatisticMetaData) -> list[StatisticData]:
    """Convert to the unit the statistics are kept in, which follows the unit the user picked for the sensor."""
    unit = metadata["unit_of_measurement"]
    for row in rows:
        if metadata["has_sum"]:
            row["state"] = EnergyConverter.convert(row["state"], UnitOfEnergy.WATT_HOUR, unit)
            row["sum"] = EnergyConverter.convert(row["sum"], UnitOfEnergy.WATT_HOUR, unit)
        else:
            row["mean"] = PowerConverter.convert(row["mean"], UnitOfPower.WATT, unit)
            row["min"] = PowerConverter.convert(row["min"], UnitOfPower.WATT, unit)
            row["max"] = PowerConverter.convert(row["max"], UnitOfPower.WATT, unit)
    return rows


@callback
def report_unfilled(hass: HomeAssistant, entry: ConfigEntry, serial: str, gap: Gap) -> None:
    """Raise a repair issue if the outage leaves energy in the wrong hour of the statistics."""
    lifetime = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{serial}_lifetime_energy")
    if lifetime and is_entity_recorded(hass, lifetime) and floor_hour(gap.start) < floor_hour(gap.end):
        raise_unfilled(hass, entry, gap)


async def async_fill_gaps(
    hass: HomeAssistant, entry: ConfigEntry, serial: str, gaps: Sequence[Gap], samples: Sequence[int], end: datetime
) -> list[Gap]:
    """Fill each gap on its own; returns those worth another try."""
    name, again = entry.title, []
    for gap in gaps:
        try:
            await _fill(hass, name, serial, gap, samples, end)
        except DoesNotFit as err:
            _LOGGER.warning("Not filling the outage of %s %s: %s", name, gap.span, err)
            report_unfilled(hass, entry, serial, gap)
        except Exception as err:
            if gap.tries + 1 >= FILL_ATTEMPTS:
                _LOGGER.warning("Gave up filling the outage of %s %s after %s tries: %s", name, gap.span, FILL_ATTEMPTS, err)
                report_unfilled(hass, entry, serial, gap)
            else:
                _LOGGER.info("Filling the outage of %s %s failed, trying again: %s", name, gap.span, err)
                again.append(replace(gap, tries=gap.tries + 1))
    return again


async def _fill(hass: HomeAssistant, name: str, serial: str, gap: Gap, samples: Sequence[int], end: datetime) -> None:
    """Write one gap's missing hours; raises DoesNotFit, before writing anything, if the numbers do not fit."""
    registry = er.async_get(hass)
    lifetime = registry.async_get_entity_id("sensor", DOMAIN, f"{serial}_lifetime_energy")
    power = registry.async_get_entity_id("sensor", DOMAIN, f"{serial}_ac_power")
    ids = {entity_id for entity_id in (lifetime, power) if entity_id is not None}
    recorder = get_instance(hass)
    await recorder.async_block_till_done()  # after a restart it may still be catching up on its own rows
    fine = await recorder.async_add_executor_job(
        statistics_during_period, hass, gap.start - SAMPLE_INTERVAL, gap.end, ids, "5minute", _UNITS, {"state"}
    )
    gap = measured_start(gap, fine.get(lifetime or "", []))
    energy = hourly_energy(samples, end, gap.start, gap.end)
    total = sum(energy.values())
    if total <= 0 or abs(total - gap.missed_wh) > gap.missed_wh * CURVE_ERROR_SHARE + CURVE_ERROR_WH:
        raise DoesNotFit(f"the curve holds {total:.0f} Wh but the counter rose {gap.missed_wh} Wh")
    energy = {hour: wh * gap.missed_wh / total for hour, wh in energy.items()}
    metadata = await recorder.async_add_executor_job(lambda: get_metadata(hass, statistic_ids=ids))
    rows = await recorder.async_add_executor_job(
        statistics_during_period,
        hass,
        floor_hour(gap.start) - 24 * _HOUR,
        floor_hour(gap.end),
        ids,
        "hour",
        _UNITS,
        {"state", "sum", "mean"},
    )
    filled = {}
    if lifetime in metadata:
        filled[lifetime] = lifetime_rows(gap, rows.get(lifetime, []), energy)
    if power in metadata:
        filled[power] = power_rows(gap, rows.get(power, []), samples, end)
    for entity_id, new in filled.items():
        async_import_statistics(hass, metadata[entity_id][1], _in_unit(new, metadata[entity_id][1]))
    if power in metadata:
        try:
            await _fill_fine_power(hass, power, metadata[power][1], gap, samples, end)
        except Exception as err:
            _LOGGER.warning("Filled only the hours of %s, not its 5-minute statistics: %s", power, err)
    await recorder.async_block_till_done()  # the imports only queue the rows
    _LOGGER.info("Filled the statistics of %s %s: %s Wh", name, gap.span, gap.missed_wh)


async def _fill_fine_power(
    hass: HomeAssistant, power: str, metadata: StatisticMetaData, gap: Gap, samples: Sequence[int], end: datetime
) -> None:
    """Fill the 5-minute averages, which the Energy dashboard's power graph shows for the last days.

    Home Assistant's public import takes whole hours only, so this uses the recorder's own and may break with an update.
    """
    from homeassistant.components.recorder.db_schema import StatisticsShortTerm

    recorder = get_instance(hass)
    rows = await recorder.async_add_executor_job(
        statistics_during_period, hass, gap.start - SAMPLE_INTERVAL, gap.end, {power}, "5minute", _UNITS, {"mean"}
    )
    new = _in_unit(fine_power_rows(gap, rows.get(power, []), samples, end), metadata)
    recorder.async_import_statistics(metadata, new, StatisticsShortTerm)
