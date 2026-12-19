"""Opening a link: a connect that never comes up must not erase adverts heard after it failed."""

import asyncio
import logging
import time
from datetime import timedelta
from typing import Any

import pytest
from bleak.exc import BleakError
from bleak_retry_connector import BleakConnectionError, BleakNotFoundError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant
from pytest_homeassistant.components.bluetooth import FakeRemoteScanner, generate_advertisement_data, generate_ble_device

from custom_components.delta_m_series import connect
from custom_components.delta_m_series.adverts import AdvertWatch
from custom_components.delta_m_series.const import ADVERT_GAP_MAX_SECONDS

from .conftest import ADDRESS, NAME, FakeInverter, poll, setup_entry

RECEIVER = "AA:BB:CC:DD:EE:F1"
UNNAMED_RECEIVER = "AA:BB:CC:DD:EE:F2"


def logged(caplog: pytest.LogCaptureFixture) -> list[str]:
    """The integration's log records as a user would paste them, tracebacks included."""
    return [caplog.handler.format(r) for r in caplog.records if r.name.startswith("custom_components.delta_m_series")]


@pytest.mark.parametrize("failure", [BleakError("connect failed"), asyncio.CancelledError()], ids=["error", "budget"])
async def test_late_disconnect_of_a_failed_connect_keeps_a_later_advert(
    freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch, failure: BaseException
) -> None:
    """The proxy may report a failed attempt's disconnect after the inverter has advertised again."""
    adverts = AdvertWatch()
    callbacks: list[Any] = []

    async def failing_connect(*_args: Any, disconnected_callback: Any, **_kwargs: Any) -> None:
        callbacks.append(disconnected_callback)
        raise failure

    monkeypatch.setattr(connect, "establish_connection", failing_connect)
    with pytest.raises(type(failure)):
        await connect.async_open_link(object(), ADDRESS, "M4", lambda up, _client: adverts.forget(up[0]))  # type: ignore[arg-type]
    freezer.tick(timedelta(seconds=1))
    adverts.heard()
    callbacks[0](object())
    assert time.monotonic() - adverts._heard <= ADVERT_GAP_MAX_SECONDS


@pytest.mark.parametrize("error", [BleakConnectionError, BleakNotFoundError])
async def test_a_failed_connect_does_not_log_the_address(
    hass: HomeAssistant,
    fake_inverter: FakeInverter,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    error: type[BleakError],
) -> None:
    """The reason is logged above debug level, so it reaches public issues without debug logging."""
    caplog.set_level(logging.DEBUG, logger="custom_components.delta_m_series")
    await setup_entry(hass)
    reason = f"{ADDRESS} timed out: garage-proxy ({RECEIVER}), device 'dev_{ADDRESS.replace(':', '_')}' not found"
    fake_inverter.connect_error = error(f"M4-TL-US 7890 - {ADDRESS}: Failed to connect after 2 attempt(s): {reason}")
    fake_inverter.connect_error.__cause__ = BleakError(reason)  # as the connector chains it
    fake_inverter.drop()
    await poll(hass, freezer)
    ours = logged(caplog)
    expected = "M4-TL-US 7890: Failed to connect after 2 attempt(s): M4-TL-US 7890 timed out: garage-proxy"
    assert any(expected in r.getMessage() for r in caplog.records if r.levelno >= logging.INFO)
    assert not [m for m in ours if "AA:BB" in m or "AA_BB" in m]


async def test_an_unreachable_inverter_does_not_log_a_receiver_address(
    hass: HomeAssistant,
    fake_inverter: FakeInverter,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Home Assistant names the receivers that hear the inverter; only their readable names may be logged."""
    caplog.set_level(logging.DEBUG, logger="custom_components.delta_m_series")
    monkeypatch.setattr("custom_components.delta_m_series.adverts.ADVERT_WAIT_SECONDS", 0.05)
    await setup_entry(hass)
    for source, adapter in ((RECEIVER, "garage-proxy"), (UNNAMED_RECEIVER, UNNAMED_RECEIVER)):
        scanner = FakeRemoteScanner(source, adapter, None, True)
        bluetooth.async_register_scanner(hass, scanner)
        scanner.inject_advertisement(
            generate_ble_device(address=ADDRESS, name=NAME), generate_advertisement_data(local_name=NAME, rssi=-60)
        )
    fake_inverter.drop()
    await poll(hass, freezer, advert=None, silent=True)
    ours = logged(caplog)
    assert any("M4-TL-US 7890 is unavailable" in m and "garage-proxy" in m for m in ours)
    assert not [m for m in ours if "AA:BB" in m]


@pytest.mark.parametrize("key", ["serial_number", "ac_voltage", "firmware_power"], ids=["connect", "poll", "optional"])
@pytest.mark.parametrize(
    "reason",
    [
        f"garage-proxy ({RECEIVER}): M4-TL-US  SN: 7890 - {ADDRESS} is not connected",
        f"Peripheral {ADDRESS} changed connection status while waiting for BluetoothGATTWriteResponse",
    ],
    ids=["before", "during"],
)
async def test_a_link_lost_during_a_read_does_not_log_an_address(
    hass: HomeAssistant,
    fake_inverter: FakeInverter,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    key: str,
    reason: str,
) -> None:
    """An ESPHome proxy names the inverter, and often itself, when a request finds the link gone."""
    caplog.set_level(logging.DEBUG, logger="custom_components.delta_m_series")
    await setup_entry(hass)
    fake_inverter.errors[key] = BleakError(reason)
    fake_inverter.errors[key].__cause__ = RuntimeError(reason)  # as the proxy's client chains it
    fake_inverter.drop()
    await poll(hass, freezer)
    ours = logged(caplog)
    assert any(reason.rpartition(ADDRESS)[2] in m for m in ours)
    assert not [m for m in ours if "AA:BB" in m]


async def test_a_failing_disconnect_does_not_log_an_address(
    hass: HomeAssistant,
    fake_inverter: FakeInverter,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unexpected error while closing the link is logged with the read error it interrupted."""

    async def broken_disconnect() -> None:
        raise OSError("transport gone")

    await setup_entry(hass)
    fake_inverter.errors["ac_voltage"] = BleakError(f"{ADDRESS} is not connected")
    fake_inverter.errors["ac_voltage"].__cause__ = RuntimeError(f"Peripheral {ADDRESS} changed connection status")
    monkeypatch.setattr(fake_inverter.clients[0], "disconnect", broken_disconnect)
    await poll(hass, freezer)
    ours = logged(caplog)
    assert any("transport gone" in m and "is not connected" in m for m in ours)
    assert not [m for m in ours if "AA:BB" in m]
