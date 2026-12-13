"""Link failures: the poll fails, the link drops, and the next poll starts over with the serial read."""

import asyncio
from datetime import timedelta

import pytest
from bleak.exc import BleakError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import async_fire_time_changed

from custom_components.delta_m_series import client
from custom_components.delta_m_series.client import BY_KEY
from custom_components.delta_m_series.const import POLL_INTERVAL_SECONDS

from .captured import M4_DAY_REPLIES, M4_NIGHT_REPLIES
from .conftest import FakeInverter, poll, setup_entry, state_of

BAD_CRC = M4_DAY_REPLIES["ac_power"].replace("2b 03", "2c 03")


@pytest.mark.parametrize(
    ("table", "key", "bad"),
    [
        ("errors", "ac_voltage", BleakError("not connected")),
        ("replies", "ac_current", None),
        ("replies", "ac_power", BAD_CRC),
        ("replies", "ac_frequency", "ff 00"),
    ],
    ids=["read_error", "silence", "corrupt_crc", "junk"],
)
async def test_failed_read_drops_the_link_and_recovers(
    hass: HomeAssistant,
    fake_inverter: FakeInverter,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    table: str,
    key: str,
    bad: object,
) -> None:
    """A failed poll must show AC power unavailable, then reconnect through the serial read, never reuse the link."""
    monkeypatch.setattr(client, "REQUEST_TIMEOUT_SECONDS", 0.05)
    await setup_entry(hass)
    values = getattr(fake_inverter, table)
    good = values.get(key)
    values[key] = bad

    await poll(hass, freezer, silent=True)
    assert state_of(hass, "ac_power").state == "unavailable"
    assert not fake_inverter.clients[0].is_connected

    if good is None:
        del values[key]
    else:
        values[key] = good
    await poll(hass, freezer)
    assert state_of(hass, "ac_power").state == "1003"
    assert len(fake_inverter.clients) == 2
    assert fake_inverter.connections[1][0] == BY_KEY["serial_number"].request


async def test_dropped_link_is_replaced_by_a_new_connection(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A link the inverter closed must be replaced on the next poll, starting with the serial read."""
    await setup_entry(hass)
    fake_inverter.drop()
    await poll(hass, freezer)
    assert state_of(hass, "ac_power").state == "1003"
    assert len(fake_inverter.clients) == 2
    assert fake_inverter.connections[1][0] == BY_KEY["serial_number"].request


async def test_stray_notifications_change_nothing(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """Junk or a valid frame arriving while no request waits must not break the next poll."""
    await setup_entry(hass)
    for stray in ("ff 00", M4_NIGHT_REPLIES["ac_power"]):
        fake_inverter.clients[0].notify(stray)
    await poll(hass, freezer)
    assert state_of(hass, "ac_power").state == "1003"
    assert len(fake_inverter.clients) == 1


async def test_drop_mid_poll_fails_the_poll_at_once(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """A drop while a request waits must end the poll now, not after the request timeout."""
    await setup_entry(hass)
    coordinator = hass.config_entries.async_entries("delta_m_series")[0].runtime_data
    fake_inverter.drop_on = "ac_current"
    freezer.tick(timedelta(seconds=POLL_INTERVAL_SECONDS + 1))
    async_fire_time_changed(hass)
    for _ in range(100):
        if not coordinator.last_update_success:
            break
        await asyncio.sleep(0)
    assert coordinator.last_update_success is False
    await hass.async_block_till_done(wait_background_tasks=True)
    for key in ("ac_power", "ac_current"):
        assert state_of(hass, key).state == "unavailable"
    assert state_of(hass, "lifetime_energy").state == "26299280"

    fake_inverter.drop_on = None
    await poll(hass, freezer)
    assert state_of(hass, "ac_power").state == "1003"
    assert len(fake_inverter.clients) == 2
    assert fake_inverter.connections[1][0] == BY_KEY["serial_number"].request
