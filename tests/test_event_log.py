"""The event log decoder and the diagnostics download that shows it."""

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from pytest_homeassistant.components.diagnostics import get_diagnostics_for_config_entry
from pytest_homeassistant.typing import ClientSessionGenerator

from custom_components.delta_m_series.event_log import decode_log

from .captured import CAPTURED_REQUESTS, REGISTER_REFUSED, SERIAL, event_entry
from .conftest import ADDRESS, FakeInverter, poll, setup_entry, state_of

LOG_REQUESTS = {CAPTURED_REQUESTS["event_log_1"], CAPTURED_REQUESTS["event_log_2"]}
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


async def test_polls_never_read_the_log(hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory) -> None:
    await setup_entry(hass)
    await poll(hass, freezer)
    assert not LOG_REQUESTS & {write.hex(" ") for writes in fake_inverter.connections for write in writes}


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
