"""One damaged, late or foreign notification must never become a reading, and a failed read costs the link."""

import asyncio
import gc
from collections.abc import Callable, Coroutine
from typing import Any

import pytest
from bleak.exc import BleakError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.delta_m_series.client import BY_KEY, DeltaClient
from custom_components.delta_m_series.const import POLL_KEYS, PV_KEYS, READ_BUDGET_SECONDS, REQUEST_TIMEOUT_SECONDS
from custom_components.delta_m_series.protocol import ProtocolError

from .captured import M4_DAY_REPLIES, M4_DAY_VALUES, ack_frame, nak_frame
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
        read = link.async_read(POLL_KEYS)
        with pytest.raises((ProtocolError, TimeoutError)):
            await run(freezer, read)
        assert not fake_inverter.clients[0].is_connected

    fake_inverter.fault = lambda _key, fragments: fragments
    inject_advert(hass)
    assert await run(freezer, link.async_read(POLL_KEYS)) == M4_DAY_VALUES
    assert len(fake_inverter.clients) == (1 if name in HARMLESS else 2)
    assert fake_inverter.connections[-1][0] == SERIAL_REQUEST


async def finish(task: asyncio.Future[Any]) -> Any:
    """Let a read settle without moving the clock; an unfinished read is cancelled so it cannot hang the teardown."""
    await spin()
    if not task.done():
        task.cancel()
        pytest.fail("read did not finish")
    return task.result()


def take(inverter: FakeInverter) -> list[tuple[Any, bytes]]:
    """Remove and return the notifications held back so far."""
    assert inverter.held is not None
    held, inverter.held = inverter.held, []
    return held


async def test_slow_reply_inside_the_timeout_is_read(
    fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, link: DeltaClient
) -> None:
    """A reply that takes almost the whole request timeout is still a good reply."""
    fake_inverter.held = []
    task = asyncio.ensure_future(link.async_read(["ac_power"]))
    await spin()
    fake_inverter.release()  # serial reply
    await spin()
    freezer.tick(REQUEST_TIMEOUT_SECONDS - 1)
    await spin()
    assert not task.done()
    fake_inverter.release()
    assert await finish(task) == {"ac_power": 1003}
    assert fake_inverter.clients[0].is_connected


async def test_slow_replies_run_out_of_the_read_budget(
    fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, link: DeltaClient
) -> None:
    """Replies that are each in time but together outlast the poll budget end the poll and drop the link."""
    fake_inverter.held = []
    slow = REQUEST_TIMEOUT_SECONDS - 1
    replies = READ_BUDGET_SECONDS // slow + 1
    task = asyncio.ensure_future(link.async_read((*POLL_KEYS, *PV_KEYS)[:replies]))
    await spin()
    fake_inverter.release()  # serial reply
    for _ in range(replies):
        await spin()
        freezer.tick(slow)
        await spin()
        fake_inverter.release()
    with pytest.raises(TimeoutError):
        await finish(task)
    assert not fake_inverter.clients[0].is_connected


async def test_late_reply_from_a_replaced_link_is_ignored(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, link: DeltaClient
) -> None:
    """A valid reply to the request now waiting must not count when it arrives on the old link."""
    fake_inverter.held = []
    fake_inverter.replies["ac_power"] = ack_frame("ac_power", b"\x00\x07")
    task = asyncio.ensure_future(link.async_read(["ac_power"]))
    await spin()
    fake_inverter.release()
    await spin()
    freezer.tick(REQUEST_TIMEOUT_SECONDS + 1)
    with pytest.raises(TimeoutError):
        await finish(task)
    stale = take(fake_inverter)

    fake_inverter.replies["ac_power"] = M4_DAY_REPLIES["ac_power"]
    inject_advert(hass)
    task = asyncio.ensure_future(link.async_read(["ac_power"]))
    await spin()
    fake_inverter.release()  # serial reply on the new link
    await spin()
    own = take(fake_inverter)
    for client, fragment in stale:
        client._deliver(fragment)
    await spin()
    assert not task.done()
    for client, fragment in own:
        client._deliver(fragment)
    assert await finish(task) == {"ac_power": 1003}
    assert len(fake_inverter.clients) == 2


async def test_drop_during_the_serial_read_fails_at_once(fake_inverter: FakeInverter, link: DeltaClient) -> None:
    """A link that drops before its serial is read must not wait out the request timeout."""
    fake_inverter.drop_on = "serial_number"
    task = asyncio.ensure_future(link.async_read(POLL_KEYS))
    with pytest.raises(BleakError):
        await finish(task)


async def test_drop_during_a_write_leaves_no_unretrieved_error(fake_inverter: FakeInverter, link: DeltaClient) -> None:
    """A write that raises as the link drops must not leave a failed future for asyncio to report."""
    await link.async_read(POLL_KEYS)
    reported: list[str] = []
    loop = asyncio.get_running_loop()
    previous = loop.get_exception_handler()
    loop.set_exception_handler(lambda _loop, context: reported.append(context["message"]))
    try:
        fake_inverter.drop_on, fake_inverter.drop_raises = "ac_power", True
        with pytest.raises(BleakError):
            await link.async_read(POLL_KEYS)
        gc.collect()
        await spin()
    finally:
        loop.set_exception_handler(previous)
    assert reported == []
