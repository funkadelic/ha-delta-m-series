"""The event log decoder and the Last event sensor."""

from pathlib import Path

import pytest
import yaml
from bleak.exc import BleakError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers.template import Template

from custom_components.delta_m_series.const import EVENT_LOG_KEYS, EVENT_LOG_SECONDS
from custom_components.delta_m_series.event_log import decode_log

from .captured import CAPTURED_REQUESTS, REGISTER_REFUSED, ack_frame, event_entry
from .conftest import FakeInverter, poll, setup_entry, state_of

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


def log_reads(inverter: FakeInverter) -> int:
    """How many times the newest half of the log was requested, over all connections."""
    return sum(write.hex(" ") == CAPTURED_REQUESTS["event_log_1"] for writes in inverter.connections for write in writes)


def readme_card(hass: HomeAssistant) -> list[str]:
    """The lines the README's Markdown card renders."""
    readme = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")
    card = yaml.safe_load(readme.split("```yaml\n")[1].split("```")[0])
    return Template(card["content"], hass).async_render(parse_result=False).splitlines()


async def test_sensor_shows_the_newest_event_and_the_list(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """The inverter's clock is read in Home Assistant's time zone, US/Pacific in tests."""
    await setup_entry(hass)
    state = state_of(hass, "last_event")
    assert state.state == "2026-12-01T16:48:31+00:00"
    assert len(state.attributes["events"]) == 20
    assert state.attributes["events"][1]["event"] == "Synchronous Voltage Build Fail"


async def test_readme_card_renders_one_row_per_event(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """People paste this card, so it must work as printed."""
    await setup_entry(hass)
    lines = readme_card(hass)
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


async def test_failed_log_read_is_retried_in_five_minutes_then_in_an_hour(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """One dropped link must not hide the log for an hour; a log that keeps failing must not drop the link every five minutes."""
    fake_inverter.errors["event_log_1"] = BleakError("boom")
    await setup_entry(hass)
    await poll(hass, freezer, seconds=260)
    assert log_reads(fake_inverter) == 1
    await poll(hass, freezer, seconds=40)
    assert log_reads(fake_inverter) == 2

    del fake_inverter.errors["event_log_1"]
    await poll(hass, freezer, seconds=3560)
    assert log_reads(fake_inverter) == 2
    assert state_of(hass, "last_event").state == STATE_UNAVAILABLE
    await poll(hass, freezer, seconds=40)
    assert log_reads(fake_inverter) == 3
    assert state_of(hass, "last_event").state == "2026-12-01T16:48:31+00:00"


async def test_refused_second_half_keeps_the_whole_list(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    await setup_entry(hass)
    fake_inverter.replies["event_log_2"] = REGISTER_REFUSED
    await poll(hass, freezer, seconds=EVENT_LOG_SECONDS)
    assert log_reads(fake_inverter) == 2
    assert len(state_of(hass, "last_event").attributes["events"]) == 20


async def test_unreadable_event_stays_in_the_list_and_empty_slots_do_not(
    hass: HomeAssistant, fake_inverter: FakeInverter
) -> None:
    """An event logged before the inverter's clock was set has no date, but it still happened."""
    undated, dated = event_entry("00 00 00 00 00 00", PV_LOW, 5), event_entry("0c 0b 0b 1a 00 1e", PV_LOW, 5)
    fake_inverter.replies["event_log_1"] = ack_frame("event_log_1", undated + dated + bytes(144))
    fake_inverter.replies["event_log_2"] = ack_frame("event_log_2", bytes([0xFF]) * 180)
    await setup_entry(hass)
    state = state_of(hass, "last_event")
    assert state.state == "2026-12-11T19:30:00+00:00"
    assert [event["time"] for event in state.attributes["events"]] == [None, "2026-12-11T11:30:00"]
    assert readme_card(hass)[2] == "| unknown | PV Under Voltage | on->off |"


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
