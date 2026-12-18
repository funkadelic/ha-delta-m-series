"""Opening a link: a connect that never comes up must not erase adverts heard after it failed."""

import asyncio
import time
from datetime import timedelta
from typing import Any

import pytest
from bleak.exc import BleakError
from bleak_retry_connector import BleakConnectionError, BleakNotFoundError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.delta_m_series import connect
from custom_components.delta_m_series.adverts import AdvertWatch
from custom_components.delta_m_series.const import ADVERT_GAP_MAX_SECONDS

from .conftest import ADDRESS, FakeInverter, poll, setup_entry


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
    """The reason is logged as an error, so it reaches public issues without debug logging."""
    await setup_entry(hass)
    fake_inverter.connect_error = error(f"M4-TL-US 7890 - {ADDRESS}: Failed to connect after 2 attempt(s): {ADDRESS} timed out")
    fake_inverter.drop()
    await poll(hass, freezer)
    ours = [r.getMessage() for r in caplog.records if r.name.startswith("custom_components.delta_m_series")]
    assert any("M4-TL-US 7890: Failed to connect after 2 attempt(s): M4-TL-US 7890 timed out" in m for m in ours)
    assert not [m for m in ours if ADDRESS in m]
