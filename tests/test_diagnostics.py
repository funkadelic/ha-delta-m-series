"""The diagnostics download: Home Assistant's own state, then fresh reads in groups that fail alone."""

from unittest.mock import Mock, patch

import pytest
from bleak.exc import BleakError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from pytest_homeassistant.components.diagnostics import get_diagnostics_for_config_entry
from pytest_homeassistant.typing import ClientSessionGenerator

from custom_components.delta_m_series.const import RAW_KEYS

from .captured import CAPTURED_REQUESTS, M4_DAY_VALUES, REGISTER_REFUSED, SERIAL
from .conftest import ADDRESS, FakeInverter, poll, setup_entry, state_of


async def test_download_by_day(
    hass: HomeAssistant, fake_inverter: FakeInverter, hass_client: ClientSessionGenerator, freezer: FrozenDateTimeFactory
) -> None:
    entry = await setup_entry(hass)
    data = await get_diagnostics_for_config_entry(hass, hass_client, entry)

    assert (data["model"], data["state"], data["firmware"]) == ("M4-TL-US", "loaded", "3.2.3 (power 1.6.3, safety 1.6.1)")
    assert data["polling"] == {
        "interval_seconds": 30,
        "paused": False,
        "last_poll_ok": True,
        "last_error": None,
        "connections": 1,
    }
    assert data["last_advert"]["rssi"] == -60
    assert M4_DAY_VALUES.items() <= data["readings"].items()
    assert data["zigbee"] == {"status": "connected", "signal": -51, "pan_id": "1234"}
    assert data["raw"]["0133"] == "00 00 00 00"
    assert data["raw"]["7b01"] == "00 00 03 ff"
    assert (data["event_log_error"], data["zigbee_error"], data["raw_error"]) == (None, None, None)

    times = [event["time"] for event in data["event_log"]]
    assert len(times) == 20
    assert times[0] == "2026-12-01T08:48:31"
    assert times == sorted(times, reverse=True)
    assert SERIAL not in str(data)
    assert ADDRESS not in str(data)


async def test_download_holds_no_address_or_serial(
    hass: HomeAssistant, fake_inverter: FakeInverter, hass_client: ClientSessionGenerator, freezer: FrozenDateTimeFactory
) -> None:
    """Their error messages name both, and people attach this file to public issues."""
    entry = await setup_entry(hass)
    fake_inverter.errors["ac_power"] = BleakError(f"{ADDRESS} {SERIAL}")
    await poll(hass, freezer)
    with patch.object(entry.runtime_data.client, "async_read", side_effect=BleakError(f"{ADDRESS} {SERIAL}")):
        data = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert (data["polling"]["last_poll_ok"], data["polling"]["last_error"]) == (False, "BleakError")
    assert data["raw_error"] == "read failed (BleakError), see the Home Assistant log"
    assert SERIAL not in str(data)
    assert ADDRESS not in str(data)


async def test_polls_never_read_the_raw_values(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """They are read only for a download."""
    await setup_entry(hass)
    await poll(hass, freezer)
    extra = {CAPTURED_REQUESTS[key] for key in RAW_KEYS}
    assert not extra & {write.hex(" ") for writes in fake_inverter.connections for write in writes}


async def test_refused_values_are_named_and_the_rest_is_kept(
    hass: HomeAssistant, fake_inverter: FakeInverter, hass_client: ClientSessionGenerator
) -> None:
    fake_inverter.replies.update({"event_log_2": REGISTER_REFUSED, "raw_c557": REGISTER_REFUSED})
    entry = await setup_entry(hass)
    data = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert len(data["event_log"]) == 10
    assert data["event_log_error"] == "the inverter returned no data for event_log_2"
    assert (data["raw"]["c557"], data["raw"]["c559"]) == (None, "00 00")
    assert data["raw_error"] == "the inverter returned no data for raw_c557"


async def test_failed_group_costs_no_other_group_and_the_next_poll_recovers(
    hass: HomeAssistant,
    fake_inverter: FakeInverter,
    hass_client: ClientSessionGenerator,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    entry = await setup_entry(hass)
    fake_inverter.errors["raw_0133"] = BleakError("boom")
    data = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert len(data["event_log"]) == 20
    assert data["zigbee"]["status"] == "connected"
    assert set(data["raw"].values()) == {None}
    assert data["raw_error"] == "read failed (BleakError), see the Home Assistant log"
    assert "Diagnostics read of raw_0133 from M4-TL-US 7890 failed: boom" in caplog.text

    await poll(hass, freezer)
    assert state_of(hass, "ac_power").state == "1003"


async def test_unloaded_entry_is_not_read(
    hass: HomeAssistant, fake_inverter: FakeInverter, hass_client: ClientSessionGenerator
) -> None:
    entry = await setup_entry(hass)
    await hass.config_entries.async_unload(entry.entry_id)
    data = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert data == {"model": "M4-TL-US", "state": "not_loaded"}
    assert len(fake_inverter.connections) == 1


async def test_forgotten_advert_is_shown_as_none(
    hass: HomeAssistant, fake_inverter: FakeInverter, hass_client: ClientSessionGenerator
) -> None:
    """Home Assistant forgets the last advert during a long connection, when the inverter sends none."""
    entry = await setup_entry(hass)
    with patch("homeassistant.components.bluetooth.async_last_service_info", return_value=None):
        data = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert data["last_advert"] is None


async def test_timeout_is_named_in_the_log(
    hass: HomeAssistant, fake_inverter: FakeInverter, hass_client: ClientSessionGenerator, caplog: pytest.LogCaptureFixture
) -> None:
    """A TimeoutError carries no message of its own."""
    entry = await setup_entry(hass)
    fake_inverter.errors["raw_0133"] = TimeoutError()
    await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert "Diagnostics read of raw_0133 from M4-TL-US 7890 failed: the inverter did not answer in time" in caplog.text


@pytest.mark.parametrize(
    ("name", "shown"),
    [("hci0 (AA:BB:CC:DD:EE:FF)", "hci0"), ("proxy (AA:BB:CC:DD:EE:FF)", "proxy"), ("AA:BB:CC:DD:EE:FF", None)],
)
async def test_receiver_is_shown_without_its_address(
    hass: HomeAssistant, fake_inverter: FakeInverter, hass_client: ClientSessionGenerator, name: str, shown: str | None
) -> None:
    """Home Assistant names a receiver by its address when it has no other name."""
    entry = await setup_entry(hass)
    scanner = Mock(source="AA:BB:CC:DD:EE:FF")
    scanner.name = name
    with patch("custom_components.delta_m_series.diagnostics.bluetooth.async_scanner_by_source", return_value=scanner):
        data = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert data["last_advert"]["heard_by"] == shown


async def test_error_is_gone_once_polls_work_again(
    hass: HomeAssistant, fake_inverter: FakeInverter, hass_client: ClientSessionGenerator, freezer: FrozenDateTimeFactory
) -> None:
    """Home Assistant never clears the last error itself."""
    entry = await setup_entry(hass)
    fake_inverter.errors["ac_power"] = BleakError("boom")
    await poll(hass, freezer)
    assert not entry.runtime_data.last_update_success
    del fake_inverter.errors["ac_power"]
    await poll(hass, freezer)
    data = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert (data["polling"]["last_poll_ok"], data["polling"]["last_error"]) == (True, None)
