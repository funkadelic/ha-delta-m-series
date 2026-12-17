"""The app capture, a synthetic serial and real M4 replies (midday and night) for tests; none carries a real serial."""

from custom_components.delta_m_series.protocol import CURVE_READS, READS, crc16_arc, crc16_modbus

_REQUESTS = {read.key: read.request for read in (*READS, *CURVE_READS)}

# Requests the app sent, byte for byte. Every allowlisted read must match one.
CAPTURED_REQUESTS = {
    "serial_number": "02 05 01 02 00 09 ac 3a 03",
    "firmware_system": "02 05 01 02 78 05 8e 3f 03",
    "firmware_power": "02 05 01 02 79 05 8f af 03",
    "firmware_safety": "02 05 01 02 7b 05 8e cf 03",
    "lifetime_energy": "02 05 01 02 19 01 a6 6c 03",
    "today_energy": "02 05 01 02 15 2d a2 b1 03",
    "ac_power": "02 05 01 02 33 04 79 0f 03",
    "ac_voltage": "02 05 01 02 33 01 b9 0c 03",
    "ac_current": "02 05 01 02 33 03 38 cd 03",
    "ac_frequency": "02 05 01 02 33 02 f9 0d 03",
    "pv1_voltage": "02 05 01 02 1c 01 a5 3c 03",
    "pv1_current": "02 05 01 02 1c 02 e5 3d 03",
    "pv2_voltage": "02 05 01 02 24 01 b6 fc 03",
    "pv2_current": "02 05 01 02 24 02 f6 fd 03",
    "pv3_voltage": "02 05 01 02 2c 01 b1 3c 03",
    "pv3_current": "02 05 01 02 2c 02 f1 3d 03",
    "pv_power": "01 65 b3 b0 00 01 ab 61",
    "status_code": "02 05 01 02 01 14 6d a3 03",
    "error_code": "02 05 01 02 0e 28 68 42 03",
    "event_log_1": "01 65 c6 59 00 5a 21 62",
    "event_log_2": "01 65 c6 b3 00 5a 00 96",
    "zigbee_status": "02 05 01 02 00 65 ac 17 03",
    "zigbee_signal": "02 05 01 02 00 68 6d d2 03",
    "zigbee_pan_id": "02 05 01 02 00 69 ac 12 03",
    "raw_0133": "02 05 01 02 01 33 2d b9 03",
    "raw_732e": "02 05 01 02 73 2e c9 10 03",
    "raw_7802": "02 05 01 02 78 02 cf fd 03",
    "raw_7902": "02 05 01 02 79 02 ce 6d 03",
    "raw_7903": "02 05 01 02 79 03 0f ad 03",
    "raw_7b01": "02 05 01 02 7b 01 8f 0c 03",
    "raw_c557": "01 65 c5 57 00 01 01 1e",
    "raw_c559": "01 65 c5 59 00 01 60 dd",
}
# The only requests with data bytes, also from the app.
CAPTURED_CURVE_REQUESTS = {
    "curve_count": "02 05 01 04 78 e4 00 c1 3c 16 03",
    "curve_zero": "02 05 01 04 78 e5 00 00 ac 46 03",
    "curve_offset": "02 05 01 04 78 e6 00 00 5c 46 03",
    **{f"curve_{part}": "02 05 01 02 78 67 0f d6 03" for part in range(1, 5)},
}
CURVE_ECHOES = {  # as captured
    "curve_count": "02 06 01 04 78 e4 00 c1 0f 16 03",
    "curve_zero": "02 06 01 04 78 e5 00 00 9f 46 03",
    "curve_offset": "02 06 01 04 78 e6 00 00 6f 46 03",
}

# The serial number reply arrives as two notifications at MTU 23.
# The serial bytes are synthetic and the CRC was recomputed for them.
SERIAL_FRAGMENTS = [
    "02 06 01 14 00 09 20 20 20 20 20 4f 41 47 31 32 33 34 35 36",
    "37 38 39 30 da ad 03",
]


def _frame(key: str, status: int, data: bytes) -> str:
    request = _REQUESTS[key]
    body = bytes((status, 0x01, len(data) + 2, request[4], request[5])) + data
    return (b"\x02" + body + crc16_arc(body).to_bytes(2, "little") + b"\x03").hex(" ")


def ack_frame(key: str, data: bytes) -> str:
    """A valid ACK reply for the read named key, carrying data."""
    request = _REQUESTS[key]
    if request[0] == 0x01:  # a register read: its own frame, with a MODBUS CRC
        body = request[:6] + bytes((len(data),)) + data
        return (body + crc16_modbus(body).to_bytes(2, "little")).hex(" ")
    return _frame(key, 0x06, data)


def number_frame(key: str, value: int) -> str:
    """A valid ACK reply carrying a two-byte number."""
    return ack_frame(key, value.to_bytes(2, "big"))


def nak_frame(key: str) -> str:
    """A valid NAK reply for the read named key, as the inverter sends at night."""
    return _frame(key, 0x15, b"")


# System version 3.2.3 as captured; power 1.6.3 and safety 1.6.1.
FIRMWARE_REPLIES = {
    "firmware_system": "02 06 01 05 78 05 03 02 03 81 18 03",
    "firmware_power": ack_frame("firmware_power", bytes((1, 6, 3))),
    "firmware_safety": ack_frame("firmware_safety", bytes((1, 6, 1))),
}

SERIAL = "OAG1234567890"
SERIAL_REPLY = ack_frame("serial_number", b"     " + SERIAL.encode())

M4_DAY_REPLIES = {
    "lifetime_energy": "02 06 01 0a 19 01 00 00 00 00 01 91 4b 90 6f 7a 03",
    "today_energy": "02 06 01 06 15 2d 00 00 05 13 60 32 03",
    "ac_power": "02 06 01 04 33 04 03 eb 98 2b 03",
    "ac_voltage": "02 06 01 04 33 01 00 f4 c9 12 03",
    "ac_current": "02 06 01 04 33 03 00 2c 68 88 03",
    "ac_frequency": "02 06 01 04 33 02 17 74 37 42 03",
}
M4_DAY_VALUES = {
    "lifetime_energy": 26299280,
    "today_energy": 1299,
    "ac_power": 1003,
    "ac_voltage": 244,
    "ac_current": 4.4,
    "ac_frequency": 60.04,
}

# The two code replies the app received, one data byte 00 each.
CODE_REPLIES = {
    "status_code": "02 06 01 03 01 14 00 63 22 03",
    "error_code": "02 06 01 03 0e 28 00 42 21 03",
}

# Midday M4 string readings, currents in tenths.
M4_PV_REPLIES = {
    "pv1_voltage": number_frame("pv1_voltage", 269),
    "pv1_current": number_frame("pv1_current", 28),
    "pv2_voltage": number_frame("pv2_voltage", 348),
    "pv2_current": number_frame("pv2_current", 6),
    "pv_power": number_frame("pv_power", 932),
}
M4_PV_STATES = {"pv1_voltage": "269", "pv1_current": "2.8", "pv2_voltage": "348", "pv2_current": "0.6", "pv_power": "932"}
# At night the strings NAK while PV power still answers a real 0 W.
M4_PV_NIGHT_REPLIES = {
    **{key: nak_frame(key) for key in M4_PV_REPLIES if key != "pv_power"},
    "pv_power": number_frame("pv_power", 0),
}
# The inverter's refusal of a register it does not have.
REGISTER_REFUSED = "01 e5 02 eb 51"

M4_NIGHT_REPLIES = {
    "lifetime_energy": "02 06 01 0a 19 01 00 00 00 00 01 91 46 7d ab a7 03",  # 26297981
    "today_energy": "02 06 01 06 15 2d 00 00 1a 04 28 0c 03",  # 6660
    "ac_power": "02 15 01 02 33 04 b8 cc 03",
    "ac_voltage": "02 15 01 02 33 01 78 cf 03",
    "ac_current": "02 15 01 02 33 03 f9 0e 03",
    "ac_frequency": "02 15 01 02 33 02 38 ce 03",
}

# A synthetic M8 with the same last four serial digits as the M4, and its midday replies.
M8_SERIAL = "O831234567890"
M8_REPLIES = {
    "serial_number": ack_frame("serial_number", b"     " + M8_SERIAL.encode()),
    "lifetime_energy": ack_frame("lifetime_energy", (59315789).to_bytes(8, "big")),
    "today_energy": ack_frame("today_energy", (4538).to_bytes(4, "big")),
    "ac_power": number_frame("ac_power", 2767),
    "ac_voltage": number_frame("ac_voltage", 245),
    "ac_current": number_frame("ac_current", 113),
    "ac_frequency": number_frame("ac_frequency", 6004),
    "pv1_voltage": number_frame("pv1_voltage", 373),
    "pv1_current": number_frame("pv1_current", 29),
    "pv2_voltage": number_frame("pv2_voltage", 188),
    "pv2_current": number_frame("pv2_current", 62),
    "pv3_voltage": number_frame("pv3_voltage", 335),
    "pv3_current": number_frame("pv3_current", 13),
    "pv_power": number_frame("pv_power", 2662),
    **CODE_REPLIES,
}
M8_STATES = {
    "lifetime_energy": "59315789",
    "today_energy": "4538",
    "ac_power": "2767",
    "ac_voltage": "245",
    "ac_current": "11.3",
    "ac_frequency": "60.04",
    "pv1_voltage": "373",
    "pv1_current": "2.9",
    "pv2_voltage": "188",
    "pv2_current": "6.2",
    "pv3_voltage": "335",
    "pv3_current": "1.3",
    "pv_power": "2662",
    "status_code": "0",
    "error_code": "0",
}


def event_entry(when: str, event: str, change: int) -> bytes:
    """One event log entry in the captured layout; when is month, day, hour, year, second, minute in hex."""
    body = bytes.fromhex(when) + bytes.fromhex(event)
    return body + bytes(((sum(body) + change) & 0xFF, change))


# Captured event bits with synthetic times, newest first.
_LOG_ENTRIES = [
    event_entry("0c 01 08 1a 1f 30", "01 00 00 00 00 00 00 80 84 66", 5),
    event_entry("0b 02 10 1a 2f 27", "00 00 00 40 00 00 00 00 00 00", 3),
    event_entry("0b 01 08 1a 29 13", "04 00 00 00 00 00 00 00 00 00", 3),
    *[event_entry(f"08 {day:02x} 0a 1a 25 0b", "00 01 00 00 00 00 00 00 00 00", 5) for day in range(17, 0, -1)],
]
EVENT_LOG_REPLIES = {
    "event_log_1": ack_frame("event_log_1", b"".join(_LOG_ENTRIES[:10])),
    "event_log_2": ack_frame("event_log_2", b"".join(_LOG_ENTRIES[10:])),
}

# Captured data bytes, with a synthetic ZigBee PAN ID.
EXTRA_REPLIES = {
    "zigbee_status": "02 06 01 06 00 65 00 00 00 10 c1 a8 03",
    "zigbee_signal": "02 06 01 03 00 68 33 52 37 03",
    "zigbee_pan_id": ack_frame("zigbee_pan_id", bytes(6) + b"\x12\x34"),
    **{key: ack_frame(key, bytes(4)) for key in ("raw_0133", "raw_732e", "raw_7802", "raw_7902", "raw_7903")},
    **{key: ack_frame(key, bytes(2)) for key in ("raw_c557", "raw_c559")},
    "raw_7b01": ack_frame("raw_7b01", b"\x00\x00\x03\xff"),
}
