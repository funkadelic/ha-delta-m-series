"""Read-only Bluetooth LE survey of Delta M-series inverters.

Usage (Windows, Python 3.10+):
    pip install bleak
    python delta_ble_scan.py            # scan only, list nearby devices
    python delta_ble_scan.py M4-TL-US   # wait for a device by name prefix, dump layout
    python delta_ble_scan.py AA:BB:...  # same, by address
    python delta_ble_scan.py watch      # log inverters going up/down to delta_watch.log

Never sends a request to the inverter. It only scans, reads readable values,
and subscribes to notifications for a short time.
"""

import asyncio
import contextlib
import sys
from datetime import datetime
from typing import TextIO

from bleak import BleakClient, BleakScanner

SCAN_SECONDS = 15
LISTEN_SECONDS = 30
FIND_SECONDS = 300  # M4 was seen advertising ~1 min on, 1-4 min off


def fmt(data: bytes) -> str:
    text = "".join(chr(b) if 32 <= b < 127 else "." for b in data)
    return f"{data.hex(' ')}  |{text}|"


async def scan() -> None:
    print(f"Scanning for {SCAN_SECONDS}s...\n")
    found = await BleakScanner.discover(timeout=SCAN_SECONDS, return_adv=True)
    rows = sorted(found.values(), key=lambda x: x[1].rssi, reverse=True)
    for device, adv in rows:
        name = adv.local_name or device.name or "(no name)"
        print(f"{device.address}  rssi={adv.rssi:>4}  {name}")
        if adv.manufacturer_data:
            for cid, data in adv.manufacturer_data.items():
                print(f"    mfr 0x{cid:04x}: {fmt(data)}")
        if adv.service_uuids:
            print(f"    services: {', '.join(adv.service_uuids)}")
    print("\nLook for names containing Delta, M8, M4, or the inverter serial.")
    print("Then rerun with that address to dump its layout.")


async def find(target: str):
    """Find a device by address or by name prefix (e.g. M4-TL-US)."""
    want = target.upper()

    def match(device, adv) -> bool:
        name = (adv.local_name or device.name or "").upper()
        return device.address.upper() == want or name.startswith(want)

    print(f"Waiting up to {FIND_SECONDS}s for '{target}' to advertise...")
    return await BleakScanner.find_device_by_filter(match, timeout=FIND_SECONDS)


async def dump(target: str) -> None:
    device = await find(target)
    if device is None:
        print("Not found. Close M Professional on the iPhone and try again.")
        return
    print(f"Found {device.name} at {device.address}. Connecting...")
    async with BleakClient(device, timeout=20) as client:
        print(f"Connected. MTU={client.mtu_size}\n")
        notify_chars = await print_layout(client)
        if not notify_chars:
            print("\nNo notify characteristics found.")
            return
        await listen(client, notify_chars)


async def print_layout(client: BleakClient) -> list:
    """Print every service and characteristic, reading the readable ones; return the notify ones."""
    notify_chars = []
    for service in client.services:
        print(f"[service] {service.uuid}  {service.description}")
        for char in service.characteristics:
            props = ",".join(char.properties)
            print(f"  [char] {char.uuid}  handle={char.handle}  ({props})")
            if "read" in char.properties:
                await print_value(client, char)
            if "notify" in char.properties or "indicate" in char.properties:
                notify_chars.append(char)
    return notify_chars


async def print_value(client: BleakClient, char) -> None:
    try:
        value = await client.read_gatt_char(char)
        print(f"         read: {fmt(value)}")
    except Exception as err:
        print(f"         read failed: {err}")


async def listen(client: BleakClient, notify_chars: list) -> None:
    def on_data(char, data: bytearray) -> None:
        stamp = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        print(f"{stamp}  {char.uuid}  {fmt(bytes(data))}")

    print(f"\nListening on {len(notify_chars)} characteristic(s) for {LISTEN_SECONDS}s...")
    for char in notify_chars:
        try:
            await client.start_notify(char, on_data)
        except Exception as err:
            print(f"  subscribe failed on {char.uuid}: {err}")
    await asyncio.sleep(LISTEN_SECONDS)
    print("Done.")


async def watch(log: TextIO) -> None:
    """Log when any M-series inverter starts or stops advertising."""
    gone_after = 60  # seconds of silence before calling it gone
    last_seen: dict[str, float] = {}
    names: dict[str, str] = {}
    loop = asyncio.get_running_loop()

    def emit(msg: str) -> None:
        line = f"{datetime.now():%Y-%m-%d %H:%M:%S}  {msg}"
        print(line)
        log.write(line + "\n")
        log.flush()

    def on_adv(device, adv) -> None:
        name = adv.local_name or device.name or ""
        if not name.upper().startswith("M") or "-TL-US" not in name.upper():
            return
        key = name.partition("SN:")[2].strip() or device.address
        if key not in last_seen:
            emit(f"UP    {name} ({device.address}) rssi={adv.rssi}")
        last_seen[key] = loop.time()
        names[key] = name

    emit("Watching for M-series inverters. Ctrl+C to stop.")
    async with BleakScanner(on_adv):
        while True:
            await asyncio.sleep(10)
            now = loop.time()
            for key in [k for k, t in last_seen.items() if now - t > gone_after]:
                emit(f"DOWN  {names[key]} (silent {gone_after}s)")
                del last_seen[key]


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "watch":
        with open("delta_watch.log", "a", encoding="utf-8") as log, contextlib.suppress(KeyboardInterrupt):
            asyncio.run(watch(log))
    elif len(sys.argv) > 1:
        asyncio.run(dump(sys.argv[1]))
    else:
        asyncio.run(scan())
