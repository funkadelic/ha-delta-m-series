"""An outage that spans a Home Assistant restart is filled from the stored reading."""

from collections.abc import Generator
from datetime import timedelta
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.recorder import Recorder
from homeassistant.core import HomeAssistant
from homeassistant.helpers.restore_state import async_get

from .backfill_support import START, counter, hours, produce, restart, run
from .captured import SERIAL
from .conftest import FakeInverter, setup_entry, state_of, wh_of


@pytest.fixture(autouse=True)
def _custom_integrations(recorder_mock: Recorder, enable_custom_integrations: None) -> None:
    """The recorder has to exist before Home Assistant starts."""


@pytest.fixture
def sunny(fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory) -> Generator[FakeInverter]:
    freezer.move_to(START)
    yield fake_inverter


@pytest.mark.parametrize("stale", [0, 25])
async def test_the_downtime_of_home_assistant_is_filled(
    hass: HomeAssistant, sunny: FakeInverter, freezer: FrozenDateTimeFactory, stale: int
) -> None:
    """The stored reading tells when it began; after a crash it can be older than the newest rows, which then win."""
    produce(sunny, START)
    entry = await setup_entry(hass, unique_id=SERIAL)
    await run(hass, sunny, freezer, START + timedelta(hours=1, minutes=20))
    measured = {mark: row for mark, row in (await hours(hass, "ac_power", "5minute")).items() if mark < "20:15"}
    before = (await hours(hass, "lifetime_energy"))["19:00"]
    await restart(hass, entry, freezer, START + timedelta(hours=1, minutes=20 - stale))
    await run(hass, sunny, freezer, START + timedelta(hours=5, minutes=5))

    rows = await hours(hass, "lifetime_energy")
    assert rows["19:00"] == before
    assert [rows[hour]["state"] for hour in ("20:00", "21:00", "22:00")] == pytest.approx(
        [counter(START + timedelta(hours=n)) for n in (2, 3, 4)],
        abs=100 if stale else 5,  # a row says when to within 5 minutes
    )
    power = await hours(hass, "ac_power")
    assert (power["21:00"]["mean"], power["22:00"]["mean"]) == (pytest.approx(2400), pytest.approx(1200))
    fine = await hours(hass, "ac_power", "5minute")
    assert {mark: fine[mark] for mark in measured} == measured
    assert (fine["20:40"]["mean"], fine["21:30"]["mean"]) == (1350, 2400)


async def test_the_time_of_the_last_reading_is_stored(
    hass: HomeAssistant, sunny: FakeInverter, freezer: FrozenDateTimeFactory, hass_storage: dict[str, Any]
) -> None:
    """The state's own time is no substitute: it stays at dusk all night and moves with every restart."""
    produce(sunny, START)
    await setup_entry(hass, unique_id=SERIAL)
    await run(hass, sunny, freezer, START + timedelta(minutes=10))
    last = state_of(hass, "lifetime_energy")
    await async_get(hass).async_dump_states()
    stored = {item["state"]["entity_id"]: item["extra_data"] for item in hass_storage["core.restore_state"]["data"]}
    assert stored[last.entity_id]["read_at"] == (START + timedelta(minutes=10)).isoformat()
    assert stored[last.entity_id]["read_value"] == stored[last.entity_id]["native_value"] == int(wh_of(hass, "lifetime_energy"))
