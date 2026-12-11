"""Read live data from a Delta M-series inverter over Bluetooth LE (read-only).

Sends only the read requests captured from the M Professional app, byte for
byte. Never sends the app's clock-setting or other write commands.

Usage (Windows):  py delta_ble_read.py M4-TL-US
                  py delta_ble_read.py M8-TL-US
"""

import asyncio
import sys

from bleak import BleakClient, BleakScanner

WRITE_UUID = "ee6d7171-88c6-11e8-b444-060400ef5315"
NOTIFY_UUID = "ee6d7172-88c6-11e8-b444-060400ef5315"
FIND_SECONDS = 300  # inverter advertises ~1 min on, 1-4 min off


def _int(d):
    return int.from_bytes(d, "big")


def _ver(d):
    return ".".join(str(b) for b in d)


# (request frame captured from the app, label, decoder). Scaling confirmed
# against M Professional screenshots on 2026-12-09.
READS = [
    ("02050102 0009ac3a03", "Serial number", lambda d: d.decode(errors="replace").strip("\x00 \t\r\n")),
    ("02050102 78058e3f03", "Firmware: system", _ver),
    ("02050102 79058faf03", "Firmware: power", _ver),
    ("02050102 7b058ecf03", "Firmware: safety", _ver),
    ("02050102 1901a66c03", "Lifetime energy (kWh)", lambda d: round(_int(d) / 1000, 1)),
    ("02050102 152da2b103", "Today's energy (kWh)", lambda d: round(_int(d) / 1000, 2)),
    ("02050102 3304790f03", "AC power (W)", _int),
    ("0165 b3b0 0001 ab61", "PV power (W)", _int),
    ("02050102 3301b90c03", "AC voltage (V)", _int),
    ("02050102 330338cd03", "AC current (A)", lambda d: _int(d) / 10),
    ("02050102 3302f90d03", "AC frequency (Hz)", lambda d: _int(d) / 100),
    ("02050102 1c01a53c03", "PV1 voltage (V)", _int),
    ("02050102 1c02e53d03", "PV1 current (A)", lambda d: _int(d) / 10),
    ("02050102 2401b6fc03", "PV2 voltage (V)", _int),
    ("02050102 2402f6fd03", "PV2 current (A)", lambda d: _int(d) / 10),
    ("02050102 2c01b13c03", "PV3 voltage (V)", _int),
    ("02050102 2c02f13d03", "PV3 current (A)", lambda d: _int(d) / 10),
]


def crc16_arc(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def crc16_modbus(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def parse_modbus_reply(frame: bytes, request: bytes):
    """Reply to '01 65 <reg> 00 01': 01 65 <reg> 00 01 <n> <data> <crc>."""
    if len(frame) < 10 or frame[:6] != request[:6]:
        return None
    if crc16_modbus(frame[:-2]).to_bytes(2, "little") != frame[-2:]:
        return None
    return frame[7 : 7 + frame[6]]


def reply_complete(buf: bytes) -> bool:
    if len(buf) >= 4 and buf[0] == 0x02:
        return len(buf) >= buf[3] + 7
    if len(buf) >= 3 and buf[0] == 0x01:
        if buf[1] & 0x80:
            return len(buf) >= 5
        return len(buf) >= 7 and len(buf) >= 7 + buf[6] + 2
    return False


def parse_reply(frame: bytes):
    """Return (cmd, sub, data) for a valid 02 06 ... 03 reply, else None."""
    if len(frame) < 9 or frame[:3] != b"\x02\x06\x01" or len(frame) != frame[3] + 7 or frame[-1] != 0x03:
        return None
    body, crc = frame[1:-3], frame[-3:-1]
    if crc16_arc(body).to_bytes(2, "little") != crc:
        return None
    return frame[4], frame[5], frame[6:-3]


async def find(prefix: str):
    want = prefix.upper()

    def match(device, adv) -> bool:
        return (adv.local_name or device.name or "").upper().startswith(want)

    print(f"Waiting up to {FIND_SECONDS}s for '{prefix}' to advertise...")
    return await BleakScanner.find_device_by_filter(match, timeout=FIND_SECONDS)


async def main(prefix: str) -> None:
    device = await find(prefix)
    if device is None:
        print("Not found. Make sure M Professional is closed on the iPhone.")
        return
    print(f"Found {device.name} at {device.address}. Connecting...")

    buffer = bytearray()
    got = asyncio.Event()

    def on_notify(_char, data: bytearray) -> None:
        buffer.extend(data)
        if reply_complete(bytes(buffer)):
            got.set()

    async with BleakClient(device, timeout=20) as client:
        await client.start_notify(NOTIFY_UUID, on_notify)
        for frame_hex, label, decode in READS:
            frame = bytes.fromhex(frame_hex.replace(" ", ""))
            buffer.clear()
            got.clear()
            await client.write_gatt_char(WRITE_UUID, frame, response=False)
            try:
                await asyncio.wait_for(got.wait(), timeout=2)
            except TimeoutError:
                print(f"{label:30} no reply")
                continue
            if frame[0] == 0x02:
                reply = parse_reply(bytes(buffer))
                ok = reply is not None and (reply[0], reply[1]) == (frame[4], frame[5])
                data = reply[2] if ok else None
            else:
                data = parse_modbus_reply(bytes(buffer), frame)
            if data is None:
                print(f"{label:30} bad reply: {bytes(buffer).hex(' ')}")
                continue
            print(f"{label:30} {decode(data)!s:>12}   raw {data.hex(' ')}")
        await client.stop_notify(NOTIFY_UUID)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "M4-TL-US"))
