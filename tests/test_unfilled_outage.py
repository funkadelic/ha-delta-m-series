"""The repair issue for an outage that stays unfilled appears only when the statistics are wrong."""

import asyncio
from collections.abc import Generator
from datetime import timedelta

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.recorder import Recorder, get_instance
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from . import backfill_support as support
from .backfill_support import START, counter, produce, run
from .captured import M4_DAY_VALUES, SERIAL, ack_frame
from .conftest import FakeInverter, setup_entry
from .test_repair_issues import lose, wait


@pytest.fixture(autouse=True)
def _custom_integrations(recorder_mock: Recorder, enable_custom_integrations: None) -> None:
    """The recorder has to exist before Home Assistant starts."""


@pytest.fixture
def sunny(fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory) -> Generator[FakeInverter]:
    freezer.move_to(START)
    yield fake_inverter


@pytest.mark.parametrize("recorded", [True, False])
async def test_an_outage_longer_than_the_curve_raises_an_issue(
    hass: HomeAssistant,
    fake_inverter: FakeInverter,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    recorded: bool,
) -> None:
    """It survives a restart, waits for a running fill, and needs a sensor that the recorder keeps."""
    if not recorded:
        get_instance(hass).entity_filter = lambda _entity_id: False
    entry = await setup_entry(hass, unique_id=SERIAL)
    await hass.async_block_till_done(wait_background_tasks=True)  # the first reading, where the outage starts
    lose(fake_inverter)
    await wait(hass, freezer, seconds=17 * 3600)
    fake_inverter.connect_error = None
    value = M4_DAY_VALUES["lifetime_energy"] + 5000
    fake_inverter.replies["lifetime_energy"] = ack_frame("lifetime_energy", value.to_bytes(8, "big"))
    running = entry.runtime_data._filling = asyncio.get_running_loop().create_future()
    await wait(hass, freezer)
    assert not ir.async_get(hass).issues
    running.set_result(None)
    await wait(hass, freezer)
    assert "the inverter's curve no longer covers it" in caplog.text
    found = [(issue.translation_key, issue.is_persistent) for issue in ir.async_get(hass).issues.values()]
    assert found == ([("unfilled_outage", True)] if recorded else [])


async def test_an_outage_within_one_hour_raises_nothing(
    hass: HomeAssistant,
    sunny: FakeInverter,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The missed energy already lands in the right hour."""
    produce(sunny, START)
    await setup_entry(hass, unique_id=SERIAL)
    await hass.async_block_till_done(wait_background_tasks=True)  # the first reading, where the outage starts
    await run(hass, sunny, freezer, START + timedelta(minutes=20), down=True)
    real = counter
    monkeypatch.setattr(support, "counter", lambda at: real(at) + 800)  # more than the curve holds
    await run(hass, sunny, freezer, START + timedelta(minutes=35))
    assert "Not filling the outage of M4-TL-US 7890" in caplog.text
    assert not ir.async_get(hass).issues
