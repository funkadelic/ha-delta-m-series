"""Firmware versions on the device page: read once per connection, filled in as the inverter wakes."""

import asyncio
import logging

import pytest
from bleak.exc import BleakError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.delta_m_series.client import BY_KEY
from custom_components.delta_m_series.const import DOMAIN, FIRMWARE_KEYS, FIRMWARE_PLACEHOLDER_POLLS, FIRMWARE_RETRY_SECONDS
from custom_components.delta_m_series.firmware import firmware_line, replaces

from .captured import M4_DAY_REPLIES, M4_NIGHT_REPLIES, M4_PV_NIGHT_REPLIES, M4_PV_REPLIES, SERIAL, ack_frame, nak_frame
from .conftest import TITLE, FakeInverter, inject_advert, poll, setup_entry, state_of

FULL = "3.2.3 (power 1.6.3, safety 1.6.1)"
ANSWERS = {"firmware_system": "3.2.3", "firmware_power": "1.6.3", "firmware_safety": "1.6.1"}


def shown(hass: HomeAssistant, entry: MockConfigEntry) -> str | None:
    """The firmware line on the entry's device page."""
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, SERIAL), entry.entry_id)
    assert device is not None
    return device.sw_version


def asked(writes: list[bytes]) -> dict[str, int]:
    """How often each firmware version was requested on one connection."""
    return {key: writes.count(BY_KEY[key].request) for key in FIRMWARE_KEYS}


def messages(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.name.startswith("custom_components")]


async def test_new_entry_shows_all_versions_read_once(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, caplog: pytest.LogCaptureFixture
) -> None:
    """A new entry shows all three versions at once and asks for each only once on its link."""
    caplog.set_level(logging.DEBUG, logger="custom_components.delta_m_series")
    entry = await setup_entry(hass)
    assert shown(hass, entry) == FULL
    await poll(hass, freezer)
    await poll(hass, freezer)
    assert asked(fake_inverter.connections[0]) == {key: 1 for key in FIRMWARE_KEYS}
    assert f"Firmware of {TITLE}: {ANSWERS}" in messages(caplog)


async def test_new_connection_shows_a_firmware_update(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A firmware update shows after the next connection, without a reload."""
    entry = await setup_entry(hass)
    fake_inverter.replies["firmware_power"] = ack_frame("firmware_power", bytes((1, 7, 0)))
    fake_inverter.drop()
    await poll(hass, freezer)
    assert shown(hass, entry) == "3.2.3 (power 1.7.0, safety 1.6.1)"
    assert asked(fake_inverter.connections[1]) == {key: 1 for key in FIRMWARE_KEYS}


@pytest.mark.parametrize("error", [BleakError("boom"), TimeoutError("slow")])
async def test_failed_firmware_read_keeps_the_readings(
    hass: HomeAssistant,
    fake_inverter: FakeInverter,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    error: Exception,
) -> None:
    """A version that cannot be read never costs the poll its readings."""
    caplog.set_level(logging.DEBUG, logger="custom_components.delta_m_series")
    fake_inverter.errors["firmware_power"] = error
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert state_of(hass, "ac_power").state == "1003"
    assert shown(hass, entry) is None
    assert entry.runtime_data.client.link_down
    assert f"Firmware read from {TITLE} failed: {error}" in messages(caplog)

    del fake_inverter.errors["firmware_power"]
    await poll(hass, freezer, seconds=FIRMWARE_RETRY_SECONDS)
    assert state_of(hass, "ac_power").state == "1003"
    assert shown(hass, entry) == FULL


async def test_link_lost_after_the_readings_waits_for_the_next_poll(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A poll whose link drops at its end shows its readings without reconnecting for the versions."""

    def drop() -> None:
        fake_inverter.drop()
        inject_advert(hass)

    def drop_after(key: str, fragments: list[bytes]) -> list[bytes]:
        if key == "error_code":  # the last reading of a poll
            loop = asyncio.get_running_loop()
            loop.call_soon(loop.call_soon, drop)  # one step after the reply
        return fragments

    fake_inverter.fault = drop_after
    entry = await setup_entry(hass)
    assert state_of(hass, "ac_power").state == "1003"
    assert len(fake_inverter.connections) == 1
    assert shown(hass, entry) is None

    fake_inverter.fault = lambda _key, fragments: fragments
    await poll(hass, freezer)
    assert shown(hass, entry) == FULL


async def test_failing_firmware_read_drops_the_link_once_an_hour(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A firmware read that keeps failing is not retried every poll, so the link is held."""
    fake_inverter.errors["firmware_power"] = BleakError("boom")
    await setup_entry(hass)
    assert len(fake_inverter.connections) == 1
    await poll(hass, freezer)
    await poll(hass, freezer)
    assert len(fake_inverter.connections) == 2
    assert asked(fake_inverter.connections[1]) == {key: 0 for key in FIRMWARE_KEYS}
    assert state_of(hass, "ac_power").state == "1003"

    await poll(hass, freezer, seconds=FIRMWARE_RETRY_SECONDS)
    # Which timer runs first after the jump decides whether the idle timer drops the link, so any link may carry the retry.
    assert sum(asked(writes)["firmware_power"] for writes in fake_inverter.connections[1:]) == 1
    assert state_of(hass, "ac_power").state == "1003"


def test_line_is_complete_or_the_system_version() -> None:
    assert firmware_line("3.2.3", "1.6.3", "1.6.1") == FULL
    assert firmware_line("3.2.3", None, "1.6.1") == "3.2.3"
    assert firmware_line("3.2.3", "1.6.3", None) == "3.2.3"
    assert firmware_line(None, "1.6.3", "1.6.1") is None


def wake_up(inverter: FakeInverter, power: tuple[int, ...], safety: tuple[int, ...]) -> None:
    """The inverter answers in full by day, reporting these power and safety versions."""
    inverter.replies.update(M4_DAY_REPLIES | M4_PV_REPLIES)
    inverter.replies["firmware_power"] = ack_frame("firmware_power", bytes(power))
    inverter.replies["firmware_safety"] = ack_frame("firmware_safety", bytes(safety))


def go_to_sleep(inverter: FakeInverter) -> None:
    """Everything but the system version answers a NAK, as at night."""
    inverter.replies.update(M4_NIGHT_REPLIES | M4_PV_NIGHT_REPLIES)
    inverter.replies["firmware_power"] = nak_frame("firmware_power")
    inverter.replies["firmware_safety"] = nak_frame("firmware_safety")


async def test_versions_fill_in_as_the_inverter_wakes(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """The wake-up stand-in is not a version; only the real ones complete the line."""
    go_to_sleep(fake_inverter)
    entry = await setup_entry(hass)
    assert shown(hass, entry) == "3.2.3"

    wake_up(fake_inverter, (1, 1, 0), (1, 1, 0))
    await poll(hass, freezer)
    assert shown(hass, entry) == "3.2.3"

    wake_up(fake_inverter, (1, 6, 3), (1, 6, 1))
    await poll(hass, freezer)
    assert shown(hass, entry) == FULL
    await poll(hass, freezer)
    assert len(fake_inverter.connections) == 1
    assert asked(fake_inverter.connections[0]) == {"firmware_system": 1, "firmware_power": 3, "firmware_safety": 3}


async def test_placeholder_is_real_after_awake_polls(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A unit that really reports 1.1.0 is believed once AC power has answered for several polls, then asked no more."""
    wake_up(fake_inverter, (1, 1, 0), (1, 1, 0))
    entry = await setup_entry(hass)
    for _ in range(FIRMWARE_PLACEHOLDER_POLLS - 1):
        assert shown(hass, entry) == "3.2.3"
        await poll(hass, freezer)
    assert shown(hass, entry) == "3.2.3 (power 1.1.0, safety 1.1.0)"
    await poll(hass, freezer)
    asks = FIRMWARE_PLACEHOLDER_POLLS
    assert asked(fake_inverter.connections[0]) == {"firmware_system": 1, "firmware_power": asks, "firmware_safety": asks}


def placeholders(inverter: FakeInverter) -> None:
    """Power and safety answer the stand-in version, with AC power answering."""
    wake_up(inverter, (1, 1, 0), (1, 1, 0))


@pytest.mark.parametrize("middle", ["firmware_nak", "ac_power_nak"])
async def test_placeholder_run_must_be_unbroken(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, middle: str
) -> None:
    """A poll that is not an awake placeholder, in the middle of a run, starts the count again."""
    placeholders(fake_inverter)
    entry = await setup_entry(hass)
    await poll(hass, freezer)
    if middle == "firmware_nak":
        fake_inverter.replies["firmware_power"] = nak_frame("firmware_power")
        fake_inverter.replies["firmware_safety"] = nak_frame("firmware_safety")
    else:
        go_to_sleep(fake_inverter)
        fake_inverter.replies["firmware_power"] = ack_frame("firmware_power", bytes((1, 1, 0)))
        fake_inverter.replies["firmware_safety"] = ack_frame("firmware_safety", bytes((1, 1, 0)))
    await poll(hass, freezer)
    placeholders(fake_inverter)
    await poll(hass, freezer)
    assert shown(hass, entry) == "3.2.3"
    assert asked(fake_inverter.connections[0])["firmware_power"] == 4


async def test_placeholder_run_does_not_span_links(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """Placeholders on one connection do not add to those on the next."""
    placeholders(fake_inverter)
    entry = await setup_entry(hass)
    await poll(hass, freezer)
    fake_inverter.drop()
    await poll(hass, freezer)
    assert shown(hass, entry) == "3.2.3"
    assert [asked(writes)["firmware_power"] for writes in fake_inverter.connections] == [2, 1]


async def test_accepted_placeholder_keeps_a_stored_real_line(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A slow wake-up that ends in the stand-in leaves the real versions shown before."""
    entry = await setup_entry(hass)
    assert shown(hass, entry) == FULL
    placeholders(fake_inverter)
    fake_inverter.drop()
    for _ in range(FIRMWARE_PLACEHOLDER_POLLS + 1):
        await poll(hass, freezer)
    assert asked(fake_inverter.connections[1])["firmware_power"] == FIRMWARE_PLACEHOLDER_POLLS
    assert shown(hass, entry) == FULL


async def test_night_restart_keeps_the_complete_line(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """A restart while the inverter sleeps asks again, but the stored complete line stays."""
    entry = await setup_entry(hass)
    assert shown(hass, entry) == FULL
    go_to_sleep(fake_inverter)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert asked(fake_inverter.connections[1]) == {key: 1 for key in FIRMWARE_KEYS}
    assert shown(hass, entry) == FULL


@pytest.mark.parametrize(
    ("new", "stored", "expected"),
    [
        (None, None, False),
        (None, FULL, False),
        ("3.2.3", None, True),
        ("3.2.4", "3.2.3", True),
        (FULL, "3.2.3", True),
        (FULL, FULL, False),
        ("3.2.4 (power 1.6.3, safety 1.6.1)", FULL, True),
        ("3.2.4", FULL, False),
        ("3.2.3 (power 1.1.0, safety 1.1.0)", FULL, False),
        ("3.2.3 (power 1.1.0, safety 1.1.0)", "3.2.3", True),
        ("3.2.4 (power 1.1.0, safety 1.1.0)", "3.2.3 (power 1.1.0, safety 1.1.0)", True),
    ],
)
def test_a_partial_line_never_replaces_a_complete_one(new: str | None, stored: str | None, expected: bool) -> None:
    assert replaces(new, stored) is expected
