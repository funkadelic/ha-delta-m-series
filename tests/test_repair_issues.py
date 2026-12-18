"""Repair issues: an inverter silent for hours, and an outage that cannot be filled."""

import asyncio
import json
from pathlib import Path

import pytest
from bleak.exc import BleakError
from bleak_retry_connector import BleakNotFoundError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.bluetooth import generate_ble_device, patch_all_discovered_devices

from custom_components.delta_m_series.const import (
    DOMAIN,
    NAK_BACKOFF_COUNT,
    NIGHT_POLL_SECONDS,
    POLL_INTERVAL_SECONDS,
    UNREACHABLE_SECONDS,
)

from .captured import M4_DAY_VALUES, M4_NIGHT_REPLIES, SERIAL, ack_frame
from .conftest import ADDRESS, NAME, FakeInverter, poll, set_pause, setup_entry

TEXTS = Path(__file__).parent.parent / "custom_components" / "delta_m_series" / "translations" / "en.json"


def unreachable(hass: HomeAssistant, entry: MockConfigEntry) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, f"unreachable_{entry.entry_id}")


async def wait(hass: HomeAssistant, freezer: FrozenDateTimeFactory, seconds: int = POLL_INTERVAL_SECONDS + 1) -> None:
    """Poll under a fresh device list: one patch runs out in hours."""
    with patch_all_discovered_devices([generate_ble_device(address=ADDRESS, name=NAME)]):
        await poll(hass, freezer, seconds=seconds)


def lose(inverter: FakeInverter, error: Exception | None = None) -> None:
    inverter.connect_error = error or BleakError("out of range")
    inverter.drop()


@pytest.mark.parametrize("error", [BleakError("link lost"), BleakNotFoundError("out of range"), TimeoutError()])
async def test_two_silent_hours_raise_an_issue_until_the_next_reading(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, error: Exception
) -> None:
    """Any kind of failure counts, a shorter silence does not, and the issue names the inverter."""
    entry = await setup_entry(hass, unique_id=SERIAL)
    lose(fake_inverter, error)
    await wait(hass, freezer, seconds=UNREACHABLE_SECONDS - 60)
    assert unreachable(hass, entry) is None
    await wait(hass, freezer, seconds=60)
    issue = unreachable(hass, entry)
    assert issue is not None
    assert issue.severity is ir.IssueSeverity.WARNING
    assert issue.translation_placeholders == {"name": "M4-TL-US 7890", "hours": "2"}

    fake_inverter.connect_error = None
    await wait(hass, freezer)
    assert unreachable(hass, entry) is None


@pytest.mark.freeze_time("2026-12-12 02:00:00+00:00")
async def test_a_night_raises_nothing(hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory) -> None:
    """A sleeping inverter still answers, and one failed night poll is no outage."""
    fake_inverter.replies.update(M4_NIGHT_REPLIES)
    entry = await setup_entry(hass, unique_id=SERIAL)
    for _ in range(NAK_BACKOFF_COUNT):
        await wait(hass, freezer)
    for number in range(12):
        if number % 2:
            lose(fake_inverter)
        else:
            fake_inverter.connect_error = None
        await wait(hass, freezer, seconds=NIGHT_POLL_SECONDS + 1)
        assert unreachable(hass, entry) is None


async def test_a_pause_clears_the_issue_and_starts_the_count_again(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A paused inverter is not read, so the hours of the pause are no outage."""
    entry = await setup_entry(hass, unique_id=SERIAL)
    lose(fake_inverter)
    await wait(hass, freezer, seconds=UNREACHABLE_SECONDS)
    assert unreachable(hass, entry) is not None
    await set_pause(hass, True)
    assert unreachable(hass, entry) is None
    await wait(hass, freezer, seconds=UNREACHABLE_SECONDS)
    await entry.runtime_data.async_refresh()  # refused, because it is paused
    assert unreachable(hass, entry) is None
    await set_pause(hass, False)
    await wait(hass, freezer)
    assert unreachable(hass, entry) is None
    await wait(hass, freezer, seconds=UNREACHABLE_SECONDS)
    assert unreachable(hass, entry) is not None


async def test_unloading_clears_the_issue(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """Nothing reads a disabled inverter, so nothing could take the issue back later."""
    entry = await setup_entry(hass, unique_id=SERIAL)
    lose(fake_inverter)
    await wait(hass, freezer, seconds=UNREACHABLE_SECONDS)
    assert unreachable(hass, entry) is not None
    await hass.config_entries.async_unload(entry.entry_id)
    assert unreachable(hass, entry) is None


@pytest.mark.parametrize("recorder", [True, False])
async def test_an_outage_longer_than_the_curve_raises_an_issue(
    hass: HomeAssistant,
    fake_inverter: FakeInverter,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    recorder: bool,
) -> None:
    """Without the recorder there are no statistics to miss; a running fill may still succeed, so it is waited for."""
    if recorder:
        hass.config.components.add("recorder")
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
    found = [issue.translation_key for issue in ir.async_get(hass).issues.values()]
    assert found == (["unfilled_outage"] if recorder else [])
    assert ("the inverter's curve no longer covers it" in caplog.text) is recorder


def test_the_texts_use_the_values_they_get() -> None:
    """Home Assistant shows a raw translation when a placeholder has no value."""
    issues = json.loads(TEXTS.read_text(encoding="utf-8"))["issues"]
    for key, values in (("unreachable", {"name": "x", "hours": "2"}), ("unfilled_outage", {"name": "x", "span": "y"})):
        assert "x" in issues[key]["title"].format(**values)
        assert issues[key]["description"].format(**values)
