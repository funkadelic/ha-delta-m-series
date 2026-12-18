"""A pause at any moment is immediate and quiet, and a paused inverter sees no attempt to connect."""

import asyncio
import logging
from unittest.mock import patch

import pytest
from bleak.exc import BleakError
from bleak_retry_connector import BleakNotFoundError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from pytest_homeassistant.components.diagnostics import get_diagnostics_for_config_entry
from pytest_homeassistant.typing import ClientSessionGenerator

from custom_components.delta_m_series.client import DeltaClient
from custom_components.delta_m_series.const import FIRMWARE_KEYS, POLL_KEYS

from .captured import M4_DAY_VALUES, SERIAL
from .conftest import ADDRESS, FakeInverter, inject_advert, poll, set_pause, setup_entry, state_of, switch_of
from .fake_inverter import FakeBleakClient
from .test_link_faults import spin
from .test_restore import restart

DAY = 24 * 3600


def loud(caplog: pytest.LogCaptureFixture) -> list[str]:
    """What the integration logged at warning or above."""
    return [r.getMessage() for r in caplog.records if r.name.startswith("custom_components") and r.levelno >= logging.WARNING]


def fetches(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [m for m in caplog.messages if m.startswith("Finished fetching")]


async def pause_at_once(hass: HomeAssistant) -> None:
    """Turn the switch on and prove the call returns with the clock still."""
    call = asyncio.ensure_future(set_pause(hass, True))
    await spin()
    assert call.done()
    await call


async def resume(hass: HomeAssistant) -> None:
    """Turn the switch off; the next advert starts the poll."""
    await set_pause(hass, False)
    inject_advert(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize("waited_for", ["ac_power", "firmware_system", "event_log_1", "zigbee_status"])
async def test_pause_while_a_read_is_waited_for(
    hass: HomeAssistant, fake_inverter: FakeInverter, caplog: pytest.LogCaptureFixture, waited_for: str
) -> None:
    """A reading, a firmware version, the event log or the ZigBee link: the read ends, the link closes, nothing is logged."""
    fake_inverter.replies[waited_for] = None
    entry = await setup_entry(hass, unique_id=SERIAL)
    await spin()
    await pause_at_once(hass)
    assert not fake_inverter.clients[0].is_connected
    assert len(fake_inverter.clients) == 1
    assert switch_of(hass).state == "on"
    assert state_of(hass, "ac_power").state == "unavailable"
    assert not entry.runtime_data.optional._failing
    assert FIRMWARE_KEYS[0] not in entry.runtime_data.optional._due  # a cancelled read is not a failed one
    assert not loud(caplog)


async def test_pause_during_a_connect(hass: HomeAssistant, fake_inverter: FakeInverter, caplog: pytest.LogCaptureFixture) -> None:
    gate = asyncio.Event()

    async def held(*args: object, **kwargs: object) -> object:
        await gate.wait()
        return await fake_inverter.establish(*args, **kwargs)  # type: ignore[arg-type]

    with patch("custom_components.delta_m_series.connect.establish_connection", held):
        await setup_entry(hass, unique_id=SERIAL)
        await spin()
        await pause_at_once(hass)
    assert fake_inverter.clients == []
    assert not loud(caplog)


async def test_a_read_queued_behind_the_pause_opens_nothing(fake_inverter: FakeInverter, link: DeltaClient) -> None:
    fake_inverter.replies["serial_number"] = None
    running = asyncio.ensure_future(link.async_read(POLL_KEYS))
    await spin()
    queued = asyncio.ensure_future(link.async_read(POLL_KEYS))
    await spin()
    await link.async_pause()
    with pytest.raises(BleakNotFoundError, match="paused"):
        await queued
    assert running.cancelled()
    assert len(fake_inverter.clients) == 1
    assert not fake_inverter.clients[0].is_connected


async def test_only_the_client_changes_its_pause_state(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    inject_advert(hass)
    link = DeltaClient(hass, ADDRESS, "", "", "", paused=True)
    with pytest.raises(BleakNotFoundError, match="paused"):
        await link.async_read(POLL_KEYS)
    assert fake_inverter.clients == []
    with pytest.raises(AttributeError):
        link.paused = False
    await link.async_pause()
    link.resume()
    assert await link.async_read(POLL_KEYS) == M4_DAY_VALUES
    await link.async_stop()


async def test_a_refresh_queued_before_the_pause_is_refused_quietly(
    hass: HomeAssistant, fake_inverter: FakeInverter, caplog: pytest.LogCaptureFixture
) -> None:
    """The one info line is allowed here; an error is not."""
    caplog.set_level(logging.INFO, logger="custom_components.delta_m_series")
    entry = await setup_entry(hass)
    fake_inverter.replies["ac_power"] = None
    running = asyncio.ensure_future(entry.runtime_data.client.async_read(POLL_KEYS))
    await spin()
    queued = asyncio.ensure_future(entry.runtime_data.async_refresh())
    await spin()
    await pause_at_once(hass)
    await queued
    assert [r.getMessage() for r in caplog.records if r.name.startswith("custom_components")] == [
        "M4-TL-US 7890 is unavailable: paused"
    ]
    assert entry.runtime_data.last_exception.translation_key == "paused"
    assert running.cancelled()
    assert len(fake_inverter.clients) == 1
    assert state_of(hass, "ac_power").state == "unavailable"


async def test_pause_waits_for_a_link_that_is_closing(
    hass: HomeAssistant, fake_inverter: FakeInverter, caplog: pytest.LogCaptureFixture
) -> None:
    """A failed firmware read closes its link; the pause must not cut that short."""
    release = asyncio.Event()
    disconnect = FakeBleakClient.disconnect

    async def slow_disconnect(client: FakeBleakClient) -> None:
        await release.wait()
        await disconnect(client)

    fake_inverter.errors["firmware_system"] = BleakError("boom")
    with patch.object(FakeBleakClient, "disconnect", slow_disconnect):
        await setup_entry(hass, unique_id=SERIAL)
        await spin()
        call = asyncio.ensure_future(set_pause(hass, True))
        await spin()
        assert not call.done()
        release.set()
        await call
    assert not fake_inverter.clients[0].is_connected
    assert state_of(hass, "ac_power").state == "unavailable"
    assert not loud(caplog)


async def test_a_paused_inverter_is_not_polled_also_after_a_restart(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="custom_components.delta_m_series")
    entry = await setup_entry(hass)
    await set_pause(hass, True)
    caplog.clear()
    for _ in range(4):
        await poll(hass, freezer)
    assert len(fetches(caplog)) <= 1  # the tick that was scheduled before the pause

    await entry.runtime_data.async_request_refresh()  # what homeassistant.update_entity does
    caplog.clear()
    await restart(hass, entry)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(fetches(caplog)) == 1  # setup's own refused read
    assert not [m for m in caplog.messages if "is unavailable" in m]
    caplog.clear()
    for _ in range(4):
        await poll(hass, freezer)
    assert fetches(caplog) == []
    assert len(fake_inverter.clients) == 1
    assert not loud(caplog)


async def test_the_download_opens_no_connection_while_paused(
    hass: HomeAssistant, fake_inverter: FakeInverter, hass_client: ClientSessionGenerator, caplog: pytest.LogCaptureFixture
) -> None:
    """The file says why it holds no fresh values, so nobody looks for a Bluetooth fault."""
    entry = await setup_entry(hass)
    await set_pause(hass, True)
    data = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert data["model"] == "M4-TL-US"
    assert data["polling"]["paused"] is True
    assert {data[key] for key in ("event_log_error", "zigbee_error", "raw_error")} == {"not read: polling is paused"}
    assert not loud(caplog)
    assert len(fake_inverter.clients) == 1
    assert SERIAL not in str(data)
