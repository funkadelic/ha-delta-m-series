"""An outage fill runs beside the polls, one at a time, and keeps its outage until the statistics are written."""

import asyncio
from collections.abc import Generator
from datetime import timedelta

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.recorder import Recorder
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import async_fire_time_changed
from pytest_homeassistant.components.bluetooth import generate_ble_device, patch_all_discovered_devices

from custom_components.delta_m_series.const import REQUEST_TIMEOUT_SECONDS

from .conftest import ADDRESS, NAME, FakeInverter, inject_advert, state_of
from .test_backfill import START, STEP, counter, curve_reads, outage, produce, run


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
            assert state_of(hass, "lifetime_energy").state == str(counter(dt_util.utcnow()))
        finally:  # let the curve read time out
            freezer.tick(timedelta(seconds=REQUEST_TIMEOUT_SECONDS + 1))
            async_fire_time_changed(hass)
            await hass.async_block_till_done(wait_background_tasks=True)
