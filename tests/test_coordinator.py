"""Poll interval: 30 s by day, slow after repeated AC-power NAKs, link released overnight."""

import logging
from datetime import timedelta

import pytest
from bleak.exc import BleakError
from bleak_retry_connector import BleakNotFoundError, BleakOutOfConnectionSlotsError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import SUN_EVENT_SUNRISE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.sun import get_astral_event_next
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.delta_m_series import client
from custom_components.delta_m_series.client import BY_KEY
from custom_components.delta_m_series.const import (
    CLIENT_IDLE_DISCONNECT_SECONDS,
    NAK_BACKOFF_COUNT,
    NIGHT_POLL_SECONDS,
    SLOW_POLL_SECONDS,
)

from .captured import M4_DAY_REPLIES, M4_NIGHT_REPLIES, SERIAL, SERIAL_REPLY, number_frame
from .conftest import FakeInverter, poll, setup_entry

FAST = timedelta(seconds=30)
SLOW = timedelta(seconds=SLOW_POLL_SECONDS)
NIGHT = timedelta(seconds=NIGHT_POLL_SECONDS)
SERIAL_REQUEST = BY_KEY["serial_number"].request


def interval(entry: MockConfigEntry) -> timedelta | None:
    return entry.runtime_data.update_interval


async def night_entry(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, polls: int
) -> MockConfigEntry:
    """Set up at night (poll 1), then run until `polls` night polls have happened."""
    fake_inverter.replies.update(M4_NIGHT_REPLIES)
    entry = await setup_entry(hass)
    for _ in range(polls - 1):
        await poll(hass, freezer)
    return entry


async def release_link(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Let the client's idle timer drop the link, as it does between slow polls."""
    freezer.tick(timedelta(seconds=CLIENT_IDLE_DISCONNECT_SECONDS + 1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_interval_30s_by_day(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """Daylight must poll at the held-link cadence."""
    assert interval(await setup_entry(hass)) == FAST


async def test_interval_stays_fast_below_nak_count(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """NAK polls below the backoff count must not slow polling."""
    entry = await night_entry(hass, fake_inverter, freezer, NAK_BACKOFF_COUNT - 1)
    assert interval(entry) == FAST


async def test_interval_slow_at_nak_count(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """Night must slow polling exactly at the NAK count, not later."""
    entry = await night_entry(hass, fake_inverter, freezer, NAK_BACKOFF_COUNT)
    assert interval(entry) == SLOW


async def test_interval_restored_by_first_ack(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """Dawn must bring back 30 s on the first AC-power ACK and restart the streak."""
    entry = await night_entry(hass, fake_inverter, freezer, NAK_BACKOFF_COUNT)
    await release_link(hass, freezer)
    fake_inverter.replies.update(M4_DAY_REPLIES)
    await poll(hass, freezer, seconds=SLOW_POLL_SECONDS)
    assert interval(entry) == FAST
    fake_inverter.replies.update(M4_NIGHT_REPLIES)
    for _ in range(NAK_BACKOFF_COUNT - 1):
        await poll(hass, freezer)
    assert interval(entry) == FAST


# At HA's test home on 2026-12-11 the sun rises at 14:41:45 UTC and sets at 00:42:46 UTC the next day.
@pytest.mark.freeze_time("2026-12-12 00:39:00+00:00")
async def test_interval_night_once_the_sun_is_down(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """An inverter asleep before sunset must keep 5 min until the sun is down, then wait 30 min."""
    entry = await night_entry(hass, fake_inverter, freezer, NAK_BACKOFF_COUNT)
    assert interval(entry) == SLOW
    await release_link(hass, freezer)
    await poll(hass, freezer, seconds=SLOW_POLL_SECONDS)
    assert interval(entry) == NIGHT


@pytest.mark.freeze_time("2026-12-12 02:00:00+00:00")
async def test_interval_stays_fast_while_producing_after_sunset(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """The sun alone must never slow polling while AC power answers."""
    entry = await setup_entry(hass)
    for _ in range(NAK_BACKOFF_COUNT):
        await poll(hass, freezer)
    assert interval(entry) == FAST


@pytest.mark.freeze_time("2026-12-11 14:30:00+00:00")
async def test_interval_night_wait_ends_at_sunrise(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A night wait must not run past sunrise, or the morning's first readings come late."""
    entry = await night_entry(hass, fake_inverter, freezer, NAK_BACKOFF_COUNT)
    wait = interval(entry)
    assert wait is not None
    assert SLOW < wait < NIGHT
    sunrise = get_astral_event_next(hass, SUN_EVENT_SUNRISE)
    assert timedelta(0) <= sunrise - (dt_util.utcnow() + wait) < timedelta(seconds=1)


@pytest.mark.freeze_time("2026-12-11 14:38:00+00:00")
async def test_interval_just_before_sunrise_is_not_shortened(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """Sunrise seconds away must not make polls faster than the 5 min that leaves the app room."""
    entry = await night_entry(hass, fake_inverter, freezer, NAK_BACKOFF_COUNT)
    assert interval(entry) == SLOW


async def test_interval_failed_poll_keeps_streak(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A failed poll must neither count as a NAK nor reset the streak."""
    entry = await night_entry(hass, fake_inverter, freezer, 1)
    fake_inverter.errors["ac_voltage"] = BleakError("not connected")
    await poll(hass, freezer)
    assert interval(entry) == FAST
    failure = entry.runtime_data.last_exception
    assert (failure.translation_key, str(failure)) == ("read_failed", "not connected")
    del fake_inverter.errors["ac_voltage"]
    await poll(hass, freezer)
    assert interval(entry) == FAST
    await poll(hass, freezer)
    assert interval(entry) == SLOW
    await release_link(hass, freezer)
    fake_inverter.errors["ac_voltage"] = BleakError("not connected")
    await poll(hass, freezer, seconds=SLOW_POLL_SECONDS)
    assert interval(entry) == SLOW


@pytest.mark.parametrize("ac_power", [M4_DAY_REPLIES["ac_power"], number_frame("ac_power", 0xFFFF)])
async def test_interval_only_ac_power_decides(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, ac_power: str
) -> None:
    """NAKs on voltage, current and frequency alone must not read as night, nor must -1 W."""
    fake_inverter.replies.update(M4_NIGHT_REPLIES)
    fake_inverter.replies["ac_power"] = ac_power
    entry = await setup_entry(hass)
    for _ in range(NAK_BACKOFF_COUNT + 1):
        await poll(hass, freezer)
    assert interval(entry) == FAST


async def test_interval_night_releases_link(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """Slow night polls must free the inverter's single slot, and dawn must re-hold the link."""
    entry = await night_entry(hass, fake_inverter, freezer, NAK_BACKOFF_COUNT)
    assert interval(entry) == SLOW
    assert len(fake_inverter.clients) == 1

    await release_link(hass, freezer)
    assert not fake_inverter.clients[0].is_connected

    fake_inverter.replies.update(M4_DAY_REPLIES)
    await poll(hass, freezer, seconds=SLOW_POLL_SECONDS)
    assert len(fake_inverter.clients) == 2
    assert fake_inverter.connections[1][0] == SERIAL_REQUEST
    assert interval(entry) == FAST

    await poll(hass, freezer)
    await poll(hass, freezer)
    assert len(fake_inverter.clients) == 2
    assert fake_inverter.connections[1].count(SERIAL_REQUEST) == 1


async def test_timeout_is_logged_with_a_reason(
    hass: HomeAssistant,
    fake_inverter: FakeInverter,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A poll that times out must log a reason."""
    monkeypatch.setattr(client, "REQUEST_TIMEOUT_SECONDS", 0.05)
    entry = await setup_entry(hass)
    fake_inverter.replies["ac_power"] = None
    await poll(hass, freezer, silent=True)
    assert "M4-TL-US 7890 is unavailable: the inverter did not answer in time" in caplog.text
    assert entry.runtime_data.last_exception.translation_key == "no_answer"


@pytest.mark.parametrize("error", [BleakNotFoundError, BleakOutOfConnectionSlotsError])
async def test_failed_connect_is_logged_with_its_reason(
    hass: HomeAssistant,
    fake_inverter: FakeInverter,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    error: type[BleakError],
) -> None:
    """A poll that cannot connect must log why."""
    entry = await setup_entry(hass)
    fake_inverter.connect_error = error("no free {slot}")
    fake_inverter.drop()
    await poll(hass, freezer, silent=True)
    assert "M4-TL-US 7890 is unavailable: no free {slot}" in caplog.text
    assert entry.runtime_data.last_exception.translation_key == "unreachable"


@pytest.mark.parametrize(
    ("key", "reply", "reason"),
    [
        ("serial_number", SERIAL_REPLY.replace("da ad", "da ae"), "serial reply CRC mismatch"),
        ("serial_number", SERIAL_REPLY[:-2] + "00", "bad serial reply"),
        ("pv_power", SERIAL_REPLY, "modbus reply CRC mismatch"),
    ],
    ids=["crc", "end-byte", "late-serial"],
)
async def test_a_bad_reply_does_not_log_the_serial(
    hass: HomeAssistant,
    fake_inverter: FakeInverter,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    key: str,
    reply: str,
    reason: str,
) -> None:
    """Users post these logs, so a damaged reply is described but never quoted."""
    caplog.set_level(logging.DEBUG, logger="custom_components.delta_m_series")
    await setup_entry(hass)
    fake_inverter.replies[key] = reply
    fake_inverter.drop()
    await poll(hass, freezer)
    ours = [caplog.handler.format(r) for r in caplog.records if r.name.startswith("custom_components.delta_m_series")]
    assert any(reason in m for m in ours)
    assert not [m for m in ours if SERIAL in m or SERIAL.encode().hex(" ") in m]
