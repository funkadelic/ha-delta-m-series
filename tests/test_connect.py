"""Opening a link: a connect that never comes up must not erase adverts heard after it failed."""

import asyncio
import time
from datetime import timedelta
from typing import Any

import pytest
from bleak.exc import BleakError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.delta_m_series import connect
from custom_components.delta_m_series.adverts import AdvertWatch
from custom_components.delta_m_series.const import ADVERT_GAP_MAX_SECONDS

from .conftest import ADDRESS


@pytest.mark.parametrize("failure", [BleakError("connect failed"), asyncio.CancelledError()], ids=["error", "budget"])
async def test_late_disconnect_of_a_failed_connect_keeps_a_later_advert(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch, failure: BaseException
) -> None:
    """The proxy may report a failed attempt's disconnect after the inverter has advertised again."""
    adverts = AdvertWatch()
    callbacks: list[Any] = []

    async def failing_connect(*_args: Any, disconnected_callback: Any, **_kwargs: Any) -> None:
        callbacks.append(disconnected_callback)
        raise failure

    monkeypatch.setattr(connect, "establish_connection", failing_connect)
    with pytest.raises(type(failure)):
        await connect.async_open_link(hass, object(), ADDRESS, lambda up, _client: adverts.forget(up[0]))  # type: ignore[arg-type]
    freezer.tick(timedelta(seconds=1))
    adverts.heard()
    callbacks[0](object())
    assert time.monotonic() - adverts._heard <= ADVERT_GAP_MAX_SECONDS
