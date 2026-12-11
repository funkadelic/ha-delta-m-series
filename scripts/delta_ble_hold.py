"""Hold one BLE connection to an inverter and poll it, logging drops and adverts.

Measures how long an idle connection survives and whether the inverter keeps
advertising while connected. Sends only allowlisted reads from protocol.py.

Usage (Windows, protocol.py copied alongside):  py -u delta_ble_hold.py M4-TL-US [--no-scan] [-v] [--gaps=0,30*60]
"""

import asyncio
import contextlib
import csv
import sys
import time
from datetime import datetime
from pathlib import Path

from bleak import BleakClient, BleakScanner

# Repo layout first, then the script directory so a Windows copy beside protocol.py wins.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "custom_components" / "delta_m_series"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from protocol import NOTIFY_UUID, READS, WRITE_UUID, FrameAssembler, ProtocolError, parse_reply


def parse_gaps(spec: str) -> list[int]:
    """'0,45,30*3' -> [0, 45, 30, 30, 30]."""
    gaps: list[int] = []
    for part in spec.split(","):
        value, _, count = part.partition("*")
        gaps += [int(value)] * int(count or 1)
    return gaps


def arg(name: str, default: str) -> str:
    """Value of a --name=value flag, or the default."""
    prefix = f"--{name}="
    return next((a[len(prefix) :] for a in sys.argv if a.startswith(prefix)), default)


# Seconds to wait before each poll (default: 30 s cadence, then growing idle gaps).
SCHEDULE = parse_gaps(arg("gaps", "0,30*10,60,120,240,300"))
PROBES = (
    list(READS[1:]) if "--all" in sys.argv else [r for r in READS if r.key in ("lifetime_energy", "today_energy", "ac_power")]
)
CSV_PATH = arg("csv", "")
CSV_HEADER = ["iso_ts", "session", "poll", "key", "status", "latency_ms", "raw_hex", "value"]
START = time.monotonic()
NO_SCAN = "--no-scan" in sys.argv
VERBOSE = "-v" in sys.argv
NO_SERIAL = "--no-serial" in sys.argv  # skip the opening serial read the app always sends


def stamp() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def log(msg: str) -> None:
    print(f"{stamp()} +{time.monotonic() - START:6.0f}s  {msg}", flush=True)


def emit(
    session: int, poll_no: int, key: str, status: str, latency_ms: object = "", raw: bytes = b"", value: object = ""
) -> None:
    """Append one CSV row, closing the file each time so an interrupted run loses nothing."""
    if not CSV_PATH:
        return
    path = Path(CSV_PATH)
    fresh = not path.exists() or path.stat().st_size == 0
    with path.open("a", newline="", encoding="utf-8") as fh:
        out = csv.writer(fh)
        if fresh:
            out.writerow(CSV_HEADER)
        out.writerow([stamp(), session, poll_no, key, status, latency_ms, raw.hex(" "), value])


def classify(read, frame: bytes | None) -> tuple[str, str]:
    """Map a reply frame to (status, value): ACK, NAK, EXC, TIMEOUT or BAD."""
    if frame is None:
        return "TIMEOUT", ""
    if frame[0] == 0x02 and frame[1] == 0x15:
        return "NAK", ""
    if frame[0] == 0x01 and frame[1] & 0x80:
        return "EXC", ""
    try:
        return "ACK", str(read.decode(parse_reply(read.request, frame)))
    except ProtocolError as err:
        return "BAD", str(err)


async def request(client: BleakClient, asm: FrameAssembler, got: asyncio.Queue, read) -> tuple[str, str, bytes, int]:
    """Send one allowlisted read; return (status, value, raw reply, latency in ms)."""
    asm.reset()
    while not got.empty():
        got.get_nowait()
    sent = time.monotonic()
    await client.write_gatt_char(WRITE_UUID, read.request, response=False)
    try:
        frame = await asyncio.wait_for(got.get(), timeout=2)
    except TimeoutError:
        frame = None
    status, value = classify(read, frame)
    return status, value, frame or b"", round((time.monotonic() - sent) * 1000)


async def probe(
    client: BleakClient, asm: FrameAssembler, got: asyncio.Queue, read, session: int, poll_no: int
) -> tuple[str, str]:
    status, value, raw, ms = await request(client, asm, got, read)
    emit(session, poll_no, read.key, status, ms, raw, value)
    return status, value


async def scan_for(prefix: str, adverts: list[float]):
    """Start a scan that records every advert from the target; return (scanner, device)."""
    target: dict = {}
    found = asyncio.Event()

    def on_adv(device, adv) -> None:
        name = adv.local_name or device.name or ""
        if name.upper().startswith(prefix.upper()):
            adverts.append(time.monotonic())
            target.setdefault("device", device)
            found.set()

    scanner = BleakScanner(on_adv)
    await scanner.start()
    log(f"scanning for {prefix} (up to 300 s)")
    await asyncio.wait_for(found.wait(), timeout=300)
    return scanner, target["device"]


async def poll(client: BleakClient, asm: FrameAssembler, got: asyncio.Queue, dropped: asyncio.Event, adverts: list) -> None:
    session = 1
    if not NO_SERIAL:
        status, value = await probe(client, asm, got, READS[0], session, 0)
        log(f"serial first: {status} {value}")
    for n, wait in enumerate(SCHEDULE, 1):
        before = len(adverts)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(dropped.wait(), timeout=wait)
        if dropped.is_set():
            return
        seen = len(adverts) - before
        results = []
        for r in PROBES:
            status, value = await probe(client, asm, got, r, session, n)
            results.append(f"{r.key}={status}{':' + value if value else ''}")
        log(f"after {wait:3d}s idle: {'  '.join(results)}  adverts while connected: {seen}")


async def main(prefix: str) -> None:
    adverts: list[float] = []
    scanner, device = await scan_for(prefix, adverts)
    log(f"found {device.address}; connecting")
    if NO_SCAN:
        await scanner.stop()

    dropped = asyncio.Event()
    asm, got = FrameAssembler(), asyncio.Queue()

    def on_notify(_char, data: bytearray) -> None:
        if VERBOSE:
            log(f"  rx {bytes(data).hex(' ')}")
        try:
            frame = asm.feed(bytes(data))
        except ProtocolError:
            asm.reset()
            return
        if frame:
            got.put_nowait(frame)

    client = BleakClient(device, timeout=20, disconnected_callback=lambda _c: dropped.set())
    await client.connect()
    connected_at = time.monotonic()
    log("connected")
    await client.start_notify(NOTIFY_UUID, on_notify)
    try:
        await poll(client, asm, got, dropped, adverts)
    except OSError as err:  # includes TimeoutError
        log(f"poll failed: {err!r}")
    finally:
        held = time.monotonic() - connected_at
        if dropped.is_set():
            log(f"DISCONNECTED by inverter/stack after {held:.0f}s connected")
        else:
            log(f"schedule done, still connected after {held:.0f}s; disconnecting")
            await client.disconnect()
        if not NO_SCAN:
            await scanner.stop()


if __name__ == "__main__":
    names = [a for a in sys.argv[1:] if not a.startswith("-")]
    asyncio.run(main(names[0] if names else "M4-TL-US"))
