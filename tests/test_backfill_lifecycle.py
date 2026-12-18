"""An outage fill runs beside the polls, one at a time, and keeps its outage until the statistics are written."""

import asyncio
import logging
import threading
from collections.abc import Generator
from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.recorder import Recorder
from homeassistant.components.recorder.tasks import ImportStatisticsTask
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.restore_state import async_get
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import async_fire_time_changed, mock_restore_cache_with_extra_data
from pytest_homeassistant.components.bluetooth import generate_ble_device, patch_all_discovered_devices

from custom_components.delta_m_series.const import DOMAIN, FILL_ATTEMPTS, REQUEST_TIMEOUT_SECONDS

from .backfill_support import START, STEP, advance, counter, curve_reads, hours, outage, produce, run
from .conftest import ADDRESS, NAME, FakeInverter, inject_advert, state_of, wh_of


@pytest.fixture(autouse=True)
def _custom_integrations(recorder_mock: Recorder, enable_custom_integrations: None) -> None:
    """The recorder has to exist before Home Assistant starts."""


@pytest.fixture
def sunny(fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory) -> Generator[FakeInverter]:
    freezer.move_to(START)
    yield fake_inverter


async def test_the_poll_does_not_wait_for_the_curve(
    hass: HomeAssistant, sunny: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """An inverter slow to send its curve must not hold back the readings taken just before."""
    await outage(hass, sunny, freezer)
    await run(hass, sunny, freezer, START + timedelta(hours=4, minutes=10))
    freezer.tick(STEP)
    produce(sunny, dt_util.utcnow())
    sunny.replies["curve_1"] = None
    with patch_all_discovered_devices([generate_ble_device(address=ADDRESS, name=NAME)]):
        inject_advert(hass)
        async_fire_time_changed(hass)
        try:
            for _ in range(1000):
                if curve_reads(sunny):
                    break
                await asyncio.sleep(0)
            for _ in range(10):
                await asyncio.sleep(0)
            assert curve_reads(sunny) == 1
            assert wh_of(hass, "lifetime_energy") == str(counter(dt_util.utcnow()))
        finally:  # let the curve read time out
            freezer.tick(timedelta(seconds=REQUEST_TIMEOUT_SECONDS + 1))
            async_fire_time_changed(hass)
            await hass.async_block_till_done(wait_background_tasks=True)


async def test_an_outage_survives_a_restart_before_it_is_written(
    hass: HomeAssistant, sunny: FakeInverter, freezer: FrozenDateTimeFactory, hass_storage: dict[str, Any]
) -> None:
    """Home Assistant can stop while the recorder is still busy with the fill."""
    entry = await outage(hass, sunny, freezer)
    never = asyncio.Event()
    with patch.object(Recorder, "async_block_till_done", lambda _self: never.wait()):
        await advance(hass, sunny, freezer, START + timedelta(hours=4, minutes=15))
        assert curve_reads(sunny) == 1
        await async_get(hass).async_dump_states()
        last = state_of(hass, "lifetime_energy")
        await hass.config_entries.async_unload(entry.entry_id)
    stored = {item["state"]["entity_id"]: item["extra_data"] for item in hass_storage["core.restore_state"]["data"]}
    mock_restore_cache_with_extra_data(hass, [(last, stored[last.entity_id])])
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await run(hass, sunny, freezer, START + timedelta(hours=4, minutes=30))
    assert (await hours(hass, "lifetime_energy"))["21:00"]["change"] == pytest.approx(2400, abs=5)


async def test_a_fill_that_keeps_failing_is_given_up(
    hass: HomeAssistant, sunny: FakeInverter, freezer: FrozenDateTimeFactory, caplog: pytest.LogCaptureFixture
) -> None:
    """Each try reads the whole curve, which must not go on for as long as the curve covers the outage."""
    entry = await outage(hass, sunny, freezer)
    until = START + timedelta(hours=4, minutes=10 + 5 * (FILL_ATTEMPTS + 1))
    with patch("custom_components.delta_m_series.backfill.get_metadata", side_effect=OSError("database is locked")):
        await run(hass, sunny, freezer, until)
    await run(hass, sunny, freezer, until + timedelta(minutes=15))
    assert curve_reads(sunny) == FILL_ATTEMPTS
    assert caplog.text.count("Gave up filling the outage of M4-TL-US 7890") == 1
    assert (await hours(hass, "lifetime_energy"))["21:00"]["change"] == 0
    (issue,) = [issue for issue in ir.async_get(hass).issues.values() if issue.translation_key == "unfilled_outage"]
    assert issue.domain == DOMAIN
    assert issue.issue_id == f"unfilled_outage_{entry.entry_id}_{int((START + timedelta(hours=1, minutes=20)).timestamp())}"
    assert issue.translation_placeholders == {
        "name": "M4-TL-US 7890",
        "span": "from 2026-12-11 12:20:00-08:00 to 2026-12-11 15:10:00-08:00",
    }


async def test_a_fill_is_logged_once_written(
    hass: HomeAssistant, sunny: FakeInverter, freezer: FrozenDateTimeFactory, caplog: pytest.LogCaptureFixture
) -> None:
    """The imports only queue the rows; the log must not claim them before the recorder has them."""
    caplog.set_level(logging.INFO, logger="custom_components.delta_m_series")
    await outage(hass, sunny, freezer)
    release = threading.Event()
    real = ImportStatisticsTask.run

    def held(task: ImportStatisticsTask, instance: Recorder) -> None:
        release.wait(10)
        real(task, instance)

    with patch.object(ImportStatisticsTask, "run", held):
        await advance(hass, sunny, freezer, START + timedelta(hours=4, minutes=20))
        assert curve_reads(sunny) == 1
        assert "Filled the statistics" not in caplog.text
        release.set()
        await hass.async_block_till_done(wait_background_tasks=True)
    assert "Filled the statistics of M4-TL-US 7890 from 2026-12-11 12:20:00-08:00 to 2026-12-11 15:10:00-08:00" in caplog.text
