"""Hold BLE connections to an inverter, poll it on a gap schedule and log every read to CSV.

After a drop it waits for the next advert, reconnects and carries on with the schedule.
Sends only allowlisted reads from protocol.py (beside the script or in the repo).

Needs Python 3.12 or later, as protocol.py does.

Usage (Windows):  py -u delta_ble_hold.py M4-TL-US [--all] [--csv=run.csv] [--gaps=0,30*10] [--no-scan] [-v]
One-shot read of every key:  py -u delta_ble_hold.py M4-TL-US --all --gaps=0
"""

import asyncio
import contextlib
import csv
import inspect
import sys
import time
from collections import deque
from datetime import datetime
from pathlib import Path

from bleak import BleakClient, BleakScanner
from bleak.exc import BleakError

# Repo layout first, then the script directory so a Windows copy beside protocol.py wins.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "custom_components" / "delta_m_series"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from protocol import NOTIFY_UUID, READS, WRITE_UUID, FrameAssembler, ProtocolError, ValueNotAvailable, parse_reply


def parse_gaps(spec: str) -> list[int]:
    """'0,45,30*3' -> [0, 45, 30, 30, 30]."""
    parts = (part.partition("*") for part in spec.split(","))
    return [int(value) for value, _, count in parts for _ in range(int(count or 1))]


SCHEDULE = parse_gaps(next((a[7:] for a in sys.argv if a.startswith("--gaps=")), "0,30*10,60,120,240,300"))
HEADLINE = ("lifetime_energy", "today_energy", "ac_power")
PROBES = list(READS[1:]) if "--all" in sys.argv else [r for r in READS if r.key in HEADLINE]
CSV_PATH = next((a[6:] for a in sys.argv if a.startswith("--csv=")), "")
CSV_HEADER = ["iso_ts", "session", "poll", "key", "status", "latency_ms", "raw_hex", "value"]
START = time.monotonic()
NO_SCAN = "--no-scan" in sys.argv
VERBOSE = "-v" in sys.argv


def stamp() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def log(msg: str) -> None:
    print(f"{stamp()} +{time.monotonic() - START:6.0f}s  {msg}", flush=True)


def emit(session: int, poll_no: int, key: str, status: str, latency_ms="", raw=b"", value="") -> None:
    """Append one CSV row, closing the file each time so an interrupted run loses nothing."""
    if CSV_PATH:
        with open(CSV_PATH, "a", newline="", encoding="utf-8") as fh:
            out = csv.writer(fh)
            if not fh.tell():
                out.writerow(CSV_HEADER)
            out.writerow([stamp(), session, poll_no, key, status, latency_ms, raw.hex(" "), value])


def classify(read, frame: bytes | None) -> tuple[str, str]:
    """Map a reply frame to (status, value): ACK, NAK, EXC, TIMEOUT or BAD."""
    if frame is None:
        return "TIMEOUT", ""
    try:
        return "ACK", str(read.decode(parse_reply(read.request, frame)))
    except ValueNotAvailable as err:
        # parse_reply checks the CRC before it reports a modbus exception.
        return ("EXC", "") if str(err).startswith("modbus exception") else ("NAK", "")
    except ProtocolError as err:
        return "BAD", str(err)


def answers(read, frame: bytes) -> bool:
    """Say whether a frame is a valid reply, refusals included, to this read."""
    try:
        parse_reply(read.request, frame)
    except ValueNotAvailable:
        return True
    except ProtocolError:
        return False
    return True


async def own_reply(got: asyncio.Queue, read, session: int, poll_no: int) -> bytes:
    """Return the next frame, logging late replies to other reads as LATE. Damaged frames are returned, to become BAD."""
    while True:
        frame = await got.get()
        # A modbus exception names no register, so a late one still counts as the answer to any modbus read.
        if answers(read, frame) or not any(answers(r, frame) for r in READS):
            return frame
        log(f"skipped a late reply while waiting for {read.key}")
        emit(session, poll_no, read.key, "LATE", raw=frame)


async def request(client, asm: FrameAssembler, got: asyncio.Queue, read, session: int, poll_no: int) -> tuple[str, str]:
    """Send one allowlisted read, write its CSV row and return (status, value)."""
    if read not in READS:  # the inverter acts on any frame it gets
        raise ValueError(f"not an allowlisted read: {read.key}")
    asm.reset()
    while not got.empty():
        got.get_nowait()
    sent = time.monotonic()
    try:
        await client.write_gatt_char(WRITE_UUID, read.request, response=False)
    except BleakError as err:
        emit(session, poll_no, read.key, "WRITEFAIL", value=repr(err))
        raise
    try:
        frame = await asyncio.wait_for(own_reply(got, read, session, poll_no), timeout=2)
    except TimeoutError:
        frame = None
    status, value = classify(read, frame)
    emit(session, poll_no, read.key, status, round((time.monotonic() - sent) * 1000), frame or b"", value)
    return status, value


PREFIX = next((a for a in sys.argv[1:] if not a.startswith("-")), "M4-TL-US")
ADVERTS: list[float] = []  # monotonic time of every advert from the target
SEEN = {"any": time.monotonic(), "device": None, "at": 0.0}  # last sign of any device, newest target, advert that ended the wait
FOUND = asyncio.Event()


def on_adv(device, adv) -> None:
    SEEN["any"] = now = time.monotonic()
    if (adv.local_name or device.name or "").upper().startswith(PREFIX.upper()):
        ADVERTS.append(now)
        SEEN["device"] = device
        if not FOUND.is_set():
            SEEN["at"] = now
            FOUND.set()


def check_stall(session: int) -> bool:
    quiet = time.monotonic() - SEEN["any"]  # no device of any kind: the PC adapter has gone deaf
    stalled = quiet > 120 and not NO_SCAN
    if stalled:
        log("SCAN STALL: toggle Bluetooth")
        emit(session, 0, "stall", "STALL", value=round(quiet))
    return stalled


class Scan:
    """A scan that can be restarted. Each start uses a new BleakScanner, since one that failed to stop cannot start again."""

    async def start(self) -> None:
        self._scanner = BleakScanner(on_adv)
        await asyncio.wait_for(self._scanner.start(), timeout=10)

    async def stop(self) -> None:
        try:
            await asyncio.wait_for(self._scanner.stop(), timeout=10)
        except AssertionError:  # bleak's Windows backend asserts when the scanner is not running
            pass
        except (OSError, BleakError) as err:  # TimeoutError is an OSError
            log(f"scanner stop failed: {err!r}")

    async def restart(self) -> None:
        """Scan afresh, since a scanner stays deaf after a Bluetooth toggle."""
        await self.stop()
        try:
            await self.start()
        except (OSError, BleakError) as err:  # Bluetooth is still off: the next stall check tries again
            log(f"scanner restart failed: {err!r}")


async def next_advert(scan: Scan, session: int) -> None:
    FOUND.clear()
    while not FOUND.is_set():
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(FOUND.wait(), timeout=30)
        if check_stall(session):
            await scan.restart()


async def poll(client, asm, got, dropped, gaps: deque, session: int) -> str:  # DROP, DEAD or '' when done
    log("serial first: " + " ".join(await request(client, asm, got, READS[0], session, 0)))
    while gaps:
        n, wait = gaps.popleft()
        before = len(ADVERTS)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(dropped.wait(), timeout=wait)
        if dropped.is_set():
            return "DROP"
        results = []
        for r in PROBES:
            status, value = await request(client, asm, got, r, session, n)
            results.append(f"{r.key}={status}{':' + value if value else ''}")
        seen = len(ADVERTS) - before
        emit(session, n, "adverts", "COUNT", value=seen)
        log(f"after {wait:3d}s idle: {'  '.join(results)}  adverts while connected: {seen}")
        if all(x.endswith("=TIMEOUT") for x in results):
            return "DROP" if dropped.is_set() else "DEAD"  # Windows can report the inverter's drop a minute late
        check_stall(session)
    return ""


async def run_session(scan: Scan, gaps: deque, session: int) -> None:
    dropped = asyncio.Event()
    asm, got = FrameAssembler(), asyncio.Queue()

    def on_notify(_char, data: bytearray) -> None:
        if VERBOSE:
            log(f"  rx {bytes(data).hex(' ')}")
        with contextlib.suppress(ProtocolError):  # the assembler drops the junk itself
            if frame := asm.feed(bytes(data)):
                got.put_nowait(frame)

    client = BleakClient(SEEN["device"], timeout=20, disconnected_callback=lambda _c: dropped.set())
    started = time.monotonic()
    try:
        await client.connect()
    except (OSError, BleakError) as err:  # TimeoutError is an OSError
        emit(session, 0, "connect", "FAIL", value=repr(err))
        return log(f"connect failed: {err!r}")
    try:
        up = time.monotonic()
        emit(session, 0, "connect", "OK", round((up - started) * 1000), value=f"{up - SEEN['at']:.1f}")
        log(f"connected {up - SEEN['at']:.1f}s after the advert")
        if NO_SCAN:
            await scan.stop()
        reason = ""
        try:
            await client.start_notify(NOTIFY_UUID, on_notify)
            reason = await poll(client, asm, got, dropped, gaps, session)
        except (OSError, BleakError) as err:
            log(f"session failed: {err!r}")
            reason = "DROP" if dropped.is_set() else "ERROR"
        held = round(time.monotonic() - up)
        if reason:
            emit(session, len(SCHEDULE) - len(gaps), "drop", reason, value=held)
        log(f"session {session} ended: {reason or 'schedule done'} after {held}s connected")
    finally:  # also on a CSV error or cancellation, so the inverter's only slot is freed
        with contextlib.suppress(OSError, BleakError):
            await client.disconnect()


def log_requests() -> None:
    """Log which protocol.py was loaded and what will be sent, so a stale copy beside the script shows."""
    log(f"protocol: {inspect.getfile(parse_reply)}")
    for read in (READS[0], *PROBES):
        log(f"  {read.key}: {read.request.hex(' ')}")


async def main() -> None:
    log_requests()
    scan = Scan()
    await scan.start()
    gaps = deque(enumerate(SCHEDULE, 1))  # one schedule per run: a drop resumes it
    session = 0
    try:
        while gaps:
            session += 1
            await next_advert(scan, session)
            await run_session(scan, gaps, session)
            if NO_SCAN:
                break
    finally:
        await scan.stop()


if __name__ == "__main__":
    asyncio.run(main())
