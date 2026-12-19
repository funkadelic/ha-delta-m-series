"""Delta M-series BLE protocol: frame building, CRCs, reassembly and decoding.

No Home Assistant imports, so it can be tested and reused on its own.
Only the requests in READS and CURVE_READS are ever built; there is no generic sender.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import cast

WRITE_UUID = "ee6d7171-88c6-11e8-b444-060400ef5315"
NOTIFY_UUID = "ee6d7172-88c6-11e8-b444-060400ef5315"

_STX, _ETX, _REQ, _ACK, _NAK, _ADDR = 0x02, 0x03, 0x05, 0x06, 0x15, 0x01
_MB_ADDR, _MB_READ = 0x01, 0x65


class ProtocolError(Exception):
    """A reply was malformed, failed its CRC, or did not match the request."""


class ValueNotAvailable(Exception):
    """The inverter answered NAK, or an ACK with no data: the value is not available now."""


def _crc16(data: bytes, init: int) -> int:
    crc = init
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def crc16_arc(data: bytes) -> int:
    """CRC-16/ARC, used by the Delta serial frames."""
    return _crc16(data, 0x0000)


def crc16_modbus(data: bytes) -> int:
    """CRC-16/MODBUS, used by the function 0x65 frames."""
    return _crc16(data, 0xFFFF)


def _serial_request(cmd: int, sub: int, data: bytes = b"") -> bytes:
    """Build a Delta serial request; only the power curve window carries data."""
    body = bytes((_REQ, _ADDR, 2 + len(data), cmd, sub)) + data
    return bytes((_STX,)) + body + crc16_arc(body).to_bytes(2, "little") + bytes((_ETX,))


def _modbus_request(register: int, count: int = 1) -> bytes:
    """Build a function 0x65 register read request."""
    frame = bytes((_MB_ADDR, _MB_READ)) + register.to_bytes(2, "big") + count.to_bytes(2, "big")
    return frame + crc16_modbus(frame).to_bytes(2, "little")


def expected_length(buf: bytes) -> int | None:
    """Total length of the frame starting at buf[0], or None if not known yet."""
    if not buf:
        return None
    if buf[0] == _STX:
        return buf[3] + 7 if len(buf) >= 4 else None
    if buf[0] == _MB_ADDR:
        if len(buf) < 2:
            return None
        if buf[1] & 0x80:
            return 5
        return 7 + buf[6] + 2 if len(buf) >= 7 else None
    raise ProtocolError(f"unexpected start byte {buf[0]:#04x}")


class FrameAssembler:
    """Collect notification fragments until one whole reply frame is in."""

    def __init__(self) -> None:
        self._buf = bytearray()

    def reset(self) -> None:
        self._buf.clear()

    def feed(self, fragment: bytes) -> bytes | None:
        """Add a fragment; return the complete frame once it has arrived."""
        self._buf.extend(fragment)
        try:
            total = expected_length(bytes(self._buf))
        except ProtocolError:
            self._buf.clear()  # drop the junk so the next reply can still assemble
            raise
        if total is None or len(self._buf) < total:
            return None
        frame = bytes(self._buf[:total])
        del self._buf[:total]  # keep the start of any following frame
        return frame


def parse_reply(request: bytes, frame: bytes) -> bytes:
    """Validate a reply against its request and return the data bytes."""
    if request[0] == _STX:
        return _parse_serial(request, frame)
    return _parse_modbus(request, frame)


# Users post these errors and a damaged frame can hold the serial number, so they give its length, not its bytes.
def _parse_serial(request: bytes, frame: bytes) -> bytes:
    if len(frame) < 9 or frame[0] != _STX or frame[1] not in (_ACK, _NAK) or frame[2] != _ADDR or frame[-1] != _ETX:
        raise ProtocolError(f"bad serial reply: {len(frame)} bytes, asked {request[4:6].hex()}")
    if len(frame) != frame[3] + 7:
        raise ProtocolError(f"serial reply length mismatch: {len(frame)} bytes, asked {request[4:6].hex()}")
    if crc16_arc(frame[1:-3]).to_bytes(2, "little") != frame[-3:-1]:
        raise ProtocolError(f"serial reply CRC mismatch: {len(frame)} bytes, asked {request[4:6].hex()}")
    if frame[4:6] != request[4:6]:
        raise ProtocolError(f"reply is for {frame[4:6].hex()}, asked {request[4:6].hex()}")
    if frame[1] == _NAK:
        raise ValueNotAvailable(request[4:6].hex())
    return frame[6:-3]


def _parse_modbus(request: bytes, frame: bytes) -> bytes:
    if len(frame) < 5:
        raise ProtocolError(f"short modbus reply: {len(frame)} bytes, asked {request[2:4].hex()}")
    if crc16_modbus(frame[:-2]).to_bytes(2, "little") != frame[-2:]:
        raise ProtocolError(f"modbus reply CRC mismatch: {len(frame)} bytes, asked {request[2:4].hex()}")
    if frame[1] == request[1] | 0x80:  # the inverter refuses a register it does not have
        raise ValueNotAvailable(f"modbus exception {frame[2]:#04x} for {request[2:4].hex()}")
    if frame[:6] != request[:6] or len(frame) != 7 + frame[6] + 2:
        raise ProtocolError(f"modbus reply does not match request: {len(frame)} bytes, asked {request[2:4].hex()}")
    return frame[7:-2]


def _uint(data: bytes) -> int:
    if not data:
        raise ValueNotAvailable("reply carried no data")  # int.from_bytes(b"") would read as 0
    return int.from_bytes(data, "big")


def _watts(data: bytes) -> int:
    _uint(data)  # rejects an empty reply
    return max(int.from_bytes(data, "big", signed=True), 0)  # signed: the M8 answers ff ff (-1 W) at dusk


def _tenths(data: bytes) -> float:
    return _uint(data) / 10


def _hundredths(data: bytes) -> float:
    return _uint(data) / 100


def _version(data: bytes) -> str:
    return ".".join(str(b) for b in data)


def _text(data: bytes) -> str:
    return data.decode("ascii", errors="replace").strip("\x00 \t\r\n")


def _zigbee_status(data: bytes) -> str:
    value = _uint(data)
    return "connected" if value == 0x10 else f"0x{value:02x}"  # no other status seen yet


@dataclass(frozen=True)
class Read[T]:
    """One allowlisted read: its key, request frame and value decoder."""

    key: str
    request: bytes
    decode: Callable[[bytes], T]


class Answers(dict[str, object]):
    """Decoded replies by key; None means the inverter had no value."""

    def value[T](self, read: Read[T]) -> T | None:
        """The answer to a read, typed by its decoder; None too when it was not asked."""
        return cast("T | None", self.get(read.key))  # the client stores only what this read decoded


# Scaling confirmed against M Professional screenshots on 2026-12-09.
SERIAL_NUMBER = Read("serial_number", _serial_request(0x00, 0x09), _text)
FIRMWARE_SYSTEM = Read("firmware_system", _serial_request(0x78, 0x05), _version)
FIRMWARE_POWER = Read("firmware_power", _serial_request(0x79, 0x05), _version)
FIRMWARE_SAFETY = Read("firmware_safety", _serial_request(0x7B, 0x05), _version)
LIFETIME_ENERGY = Read("lifetime_energy", _serial_request(0x19, 0x01), _uint)  # Wh
TODAY_ENERGY = Read("today_energy", _serial_request(0x15, 0x2D), _uint)  # Wh
AC_POWER = Read("ac_power", _serial_request(0x33, 0x04), _watts)  # W
AC_VOLTAGE = Read("ac_voltage", _serial_request(0x33, 0x01), _uint)  # V
AC_CURRENT = Read("ac_current", _serial_request(0x33, 0x03), _tenths)  # A
AC_FREQUENCY = Read("ac_frequency", _serial_request(0x33, 0x02), _hundredths)  # Hz
PV1_VOLTAGE = Read("pv1_voltage", _serial_request(0x1C, 0x01), _uint)  # V
PV1_CURRENT = Read("pv1_current", _serial_request(0x1C, 0x02), _tenths)  # A
PV2_VOLTAGE = Read("pv2_voltage", _serial_request(0x24, 0x01), _uint)
PV2_CURRENT = Read("pv2_current", _serial_request(0x24, 0x02), _tenths)
PV3_VOLTAGE = Read("pv3_voltage", _serial_request(0x2C, 0x01), _uint)
PV3_CURRENT = Read("pv3_current", _serial_request(0x2C, 0x02), _tenths)
PV_POWER = Read("pv_power", _modbus_request(0xB3B0), _uint)  # W
STATUS_CODE = Read("status_code", _serial_request(0x01, 0x14), _uint)  # raw, meaning unknown
ERROR_CODE = Read("error_code", _serial_request(0x0E, 0x28), _uint)  # raw, meaning unknown
EVENT_LOG_1 = Read("event_log_1", _modbus_request(0xC659, 90), bytes)  # entries 1 to 10, newest first
EVENT_LOG_2 = Read("event_log_2", _modbus_request(0xC6B3, 90), bytes)  # entries 11 to 20
ZIGBEE_STATUS = Read("zigbee_status", _serial_request(0x00, 0x65), _zigbee_status)
ZIGBEE_SIGNAL = Read("zigbee_signal", _serial_request(0x00, 0x68), lambda data: -_uint(data))  # dBm; the app drops the minus sign
ZIGBEE_PAN_ID = Read("zigbee_pan_id", _serial_request(0x00, 0x69), lambda data: f"{_uint(data):X}")

FIRMWARE_READS = (FIRMWARE_SYSTEM, FIRMWARE_POWER, FIRMWARE_SAFETY)
EVENT_LOG_READS = (EVENT_LOG_1, EVENT_LOG_2)

READS: tuple[Read[object], ...] = (
    SERIAL_NUMBER,
    *FIRMWARE_READS,
    LIFETIME_ENERGY,
    TODAY_ENERGY,
    AC_POWER,
    AC_VOLTAGE,
    AC_CURRENT,
    AC_FREQUENCY,
    PV1_VOLTAGE,
    PV1_CURRENT,
    PV2_VOLTAGE,
    PV2_CURRENT,
    PV3_VOLTAGE,
    PV3_CURRENT,
    PV_POWER,
    STATUS_CODE,
    ERROR_CODE,
    *EVENT_LOG_READS,
    ZIGBEE_STATUS,
    ZIGBEE_SIGNAL,
    ZIGBEE_PAN_ID,
    # Polled by the app all the time, meaning unknown; keyed on the request.
    *(Read(f"raw_{c:02x}{s:02x}", _serial_request(c, s), bytes) for c, s in ((0x01, 0x33), (0x73, 0x2E), (0x78, 0x02))),
    *(Read(f"raw_{c:02x}{s:02x}", _serial_request(c, s), bytes) for c, s in ((0x79, 0x02), (0x79, 0x03), (0x7B, 0x01))),
    *(Read(f"raw_{register:04x}", _modbus_request(register), bytes) for register in (0xC557, 0xC559)),
)


def _window(key: str, sub: int, value: int) -> Read[int]:
    """A request that selects which samples to read; the inverter must echo it."""
    data = value.to_bytes(2, "big")

    def echoed(reply: bytes) -> int:
        if reply != data:
            raise ProtocolError(f"{key} answered {reply.hex(' ')}, sent {data.hex(' ')}")
        return value

    return Read(key, _serial_request(0x78, sub, data), echoed)


# The stored power curve: select the newest 193 samples (16 h), then read them, at most 63 per reply.
# Fixed frames from the app, sent in this order; a trial on both models changed no setting.
CURVE_PART_READS = tuple(Read(f"curve_{part}", _serial_request(0x78, 0x67), bytes) for part in range(1, 5))
CURVE_READS: tuple[Read[object], ...] = (
    _window("curve_count", 0xE4, 193),
    _window("curve_zero", 0xE5, 0),  # always 0 from the app, meaning unknown
    _window("curve_offset", 0xE6, 0),  # samples back from now
    *CURVE_PART_READS,  # each continues the last
)
