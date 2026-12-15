"""The event log decoder, the Last event sensor and the diagnostics download."""

from pathlib import Path

import pytest
import yaml
from bleak.exc import BleakError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers.template import Template
from pytest_homeassistant.components.diagnostics import get_diagnostics_for_config_entry
from pytest_homeassistant.typing import ClientSessionGenerator

from custom_components.delta_m_series.const import EVENT_LOG_KEYS, EVENT_LOG_SECONDS
from custom_components.delta_m_series.event_log import decode_log

from .captured import CAPTURED_REQUESTS, REGISTER_REFUSED, SERIAL, ack_frame, event_entry
from .conftest import ADDRESS, FakeInverter, poll, setup_entry, state_of

PV_LOW = "00 01 00 00 00 00 00 00 00 00"


def test_decodes_the_captured_entry_layout() -> None:
    """Seconds come before minutes, and the year sits after the hour."""
    entry = bytes.fromhex("0c 0d 08 1a 1f 30 01 00 00 00 00 00 00 80 84 66 fa 05")
    assert decode_log(entry) == [
        {
            "time": "2026-12-13T08:48:31",
            "change": "on->off",
            "event": "Safety Relative Function Fault, Arc Fault Warning",
            "raw": entry.hex(" "),
        }
    ]


def test_unknown_event_and_change_keep_their_raw_bytes() -> None:
    entry = event_entry("0c 0d 08 1a 1f 30", "80 00 00 00 00 00 00 00 00 00", 9)
    assert decode_log(entry) == [{"time": "2026-12-13T08:48:31", "change": None, "event": None, "raw": entry.hex(" ")}]


@pytest.mark.parametrize(
    "entry",
    [
        bytes(18),  # a possible empty slot: no such date
        event_entry("0c 0d 08 1a 1f 30", PV_LOW, 5)[:-2] + b"\x00\x05",  # checksum wrong
        event_entry("0c 0d 08 1a 1f 30", PV_LOW, 5)[:-1],  # cut short
    ],
)
def test_unreadable_entry_is_shown_raw_without_a_time(entry: bytes) -> None:
    assert decode_log(entry) == [{"time": None, "change": None, "event": None, "raw": entry.hex(" ")}]


async def test_download_holds_the_log_newest_first(
    hass: HomeAssistant, fake_inverter: FakeInverter, hass_client: ClientSessionGenerator
) -> None:
    entry = await setup_entry(hass)
    data = await get_diagnostics_for_config_entry(hass, hass_client, entry)

    assert data["event_log_error"] is None
    times = [event["time"] for event in data["event_log"]]
    assert len(times) == 20
    assert times[0] == "2026-12-01T08:48:31"
    assert times == sorted(times, reverse=True)
    assert SERIAL not in str(data)
    assert ADDRESS not in str(data)


def log_reads(inverter: FakeInverter) -> int:
    """How many times the newest half of the log was requested, over all connections."""
    return sum(write.hex(" ") == CAPTURED_REQUESTS["event_log_1"] for writes in inverter.connections for write in writes)


async def test_sensor_shows_the_newest_event_and_the_list(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """The inverter's clock is read in Home Assistant's time zone, US/Pacific in tests."""
    await setup_entry(hass)
    state = state_of(hass, "last_event")
    assert state.state == "2026-12-01T16:48:31+00:00"
    assert len(state.attributes["events"]) == 20
    assert state.attributes["events"][1]["event"] == "Synchronous Voltage Build Fail"


async def test_readme_card_renders_one_row_per_event(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """People paste this card, so it must work as printed."""
    readme = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")
    card = yaml.safe_load(readme.split("```yaml\n")[1].split("```")[0])
    await setup_entry(hass)
    lines = Template(card["content"], hass).async_render(parse_result=False).splitlines()
    assert len(lines) == 22
    assert lines[2] == "| 2026-12-01 08:48:31 | Safety Relative Function Fault, Arc Fault Warning | on->off |"


async def test_log_is_read_once_an_hour(hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory) -> None:
    await setup_entry(hass)
    await poll(hass, freezer)
    assert log_reads(fake_inverter) == 1
    newest = event_entry("0c 0b 0b 1a 00 1e", PV_LOW, 5)
    fake_inverter.replies["event_log_1"] = ack_frame("event_log_1", newest)
    await poll(hass, freezer, seconds=EVENT_LOG_SECONDS)
    assert log_reads(fake_inverter) == 2
    assert state_of(hass, "last_event").state == "2026-12-11T19:30:00+00:00"


async def test_failed_or_refused_log_read_keeps_the_readings_and_the_last_list(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    await setup_entry(hass)
    fake_inverter.replies["event_log_1"] = REGISTER_REFUSED
    await poll(hass, freezer, seconds=EVENT_LOG_SECONDS)
    assert (log_reads(fake_inverter), state_of(hass, "last_event").state) == (2, "2026-12-01T16:48:31+00:00")
    fake_inverter.errors["event_log_1"] = BleakError("boom")
    await poll(hass, freezer, seconds=EVENT_LOG_SECONDS)
    assert state_of(hass, "ac_power").state == "1003"
    assert state_of(hass, "last_event").state == "2026-12-01T16:48:31+00:00"


async def test_sensor_before_any_log_and_with_an_empty_one(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """Unavailable until a log arrives; unknown when it holds no readable event."""
    fake_inverter.replies["event_log_1"] = REGISTER_REFUSED
    await setup_entry(hass)
    assert state_of(hass, "last_event").state == STATE_UNAVAILABLE
    fake_inverter.replies.update({key: ack_frame(key, bytes(180)) for key in EVENT_LOG_KEYS})
    await poll(hass, freezer, seconds=EVENT_LOG_SECONDS)
    state = state_of(hass, "last_event")
    assert (state.state, state.attributes["events"]) == (STATE_UNKNOWN, [])


async def test_refused_half_still_shows_the_other(
    hass: HomeAssistant, fake_inverter: FakeInverter, hass_client: ClientSessionGenerator
) -> None:
    fake_inverter.replies["event_log_2"] = REGISTER_REFUSED
    entry = await setup_entry(hass)
    data = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert len(data["event_log"]) == 10
    assert data["event_log_error"] == "the inverter returned no data for event_log_2"


async def test_dropped_link_is_reported_and_the_next_poll_recovers(
    hass: HomeAssistant,
    fake_inverter: FakeInverter,
    hass_client: ClientSessionGenerator,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    entry = await setup_entry(hass)
    fake_inverter.drop_on = "event_log_1"
    data = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert data["event_log"] == []
    assert data["event_log_error"] == "read failed (BleakError), see the Home Assistant log"
    assert "Event log read from M4-TL-US 7890 failed: inverter disconnected" in caplog.text

    await poll(hass, freezer)
    assert state_of(hass, "ac_power").state == "1003"


async def test_unloaded_entry_is_not_read(
    hass: HomeAssistant, fake_inverter: FakeInverter, hass_client: ClientSessionGenerator
) -> None:
    entry = await setup_entry(hass)
    await hass.config_entries.async_unload(entry.entry_id)
    data = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert data["event_log_error"] == "the integration is not loaded"
    assert len(fake_inverter.connections) == 1
