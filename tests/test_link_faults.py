"""One damaged, late or foreign notification must never become a reading, and a failed read costs the link."""

import asyncio
from collections.abc import Callable, Coroutine
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.delta_m_series.client import BY_KEY, DeltaClient
from custom_components.delta_m_series.const import POLL_KEYS
from custom_components.delta_m_series.protocol import ProtocolError

from .captured import M4_DAY_VALUES, nak_frame
from .conftest import FakeInverter, inject_advert

SERIAL_REQUEST = BY_KEY["serial_number"].request
JUNK = bytes.fromhex("ff 00")
OTHER = bytes.fromhex(nak_frame("pv1_voltage"))  # a valid frame nobody asked for

type Fragments = list[bytes]

FAULTS: dict[str, Callable[[Fragments], Fragments]] = {
    "drop_first": lambda f: f[1:],
    "drop_middle": lambda f: [f[0], *f[2:]],
    "drop_last": lambda f: f[:-1],
    "drop_all": lambda f: [],
    "repeat_first": lambda f: [f[0], *f],
    "repeat_last": lambda f: [*f, f[-1]],
    "repeat_all": lambda f: [*f, *f],
    "swap": lambda f: [f[1], f[0], *f[2:]],
    "junk_before": lambda f: [JUNK, *f],
    "junk_between": lambda f: [f[0], JUNK, *f[1:]],
    "junk_after": lambda f: [*f, JUNK],
    "other_before": lambda f: [OTHER, *f],
    "other_between": lambda f: [f[0], OTHER, *f[1:]],
    "other_after": lambda f: [*f, OTHER],
}
HARMLESS = {"repeat_last", "repeat_all", "junk_after", "other_after"}  # the whole reply is in before the damage


async def spin(turns: int = 50) -> None:
    for _ in range(turns):
        await asyncio.sleep(0)


async def run(freezer: FrozenDateTimeFactory, read: Coroutine[Any, Any, Any], seconds: int = 60) -> Any:
    """Drive a read on the frozen clock; a read still stuck after `seconds` fails the test."""
    task = asyncio.ensure_future(read)
    for _ in range(seconds):
        await spin()
        if task.done():
            return task.result()
        freezer.tick(1)
    task.cancel()
    pytest.fail(f"read still waiting after {seconds} s")


@pytest.mark.parametrize("key", ["serial_number", *POLL_KEYS])
@pytest.mark.parametrize("name", FAULTS)
async def test_one_damaged_reply_never_becomes_a_reading(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, link: DeltaClient, name: str, key: str
) -> None:
    """A damaged reply fails the read or still decodes right; the next read is right either way."""
    fake_inverter.fragment_size = 4
    fake_inverter.fault = lambda k, fragments: FAULTS[name](fragments) if k == key else fragments
    if name in HARMLESS:
        assert await run(freezer, link.async_read(POLL_KEYS)) == M4_DAY_VALUES
    else:
        with pytest.raises((ProtocolError, TimeoutError)):
            await run(freezer, link.async_read(POLL_KEYS))
        assert not fake_inverter.clients[0].is_connected

    fake_inverter.fault = lambda _key, fragments: fragments
    inject_advert(hass)
    assert await run(freezer, link.async_read(POLL_KEYS)) == M4_DAY_VALUES
    assert len(fake_inverter.clients) == (1 if name in HARMLESS else 2)
    assert fake_inverter.connections[-1][0] == SERIAL_REQUEST
