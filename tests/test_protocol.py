"""Protocol tests built from frames captured between M Professional and real inverters."""

import pytest

from custom_components.delta_m_series.protocol import (
    READS,
    FrameAssembler,
    ProtocolError,
    crc16_arc,
    expected_length,
    parse_reply,
)

BY_KEY = {r.key: r for r in READS}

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
}

# M8 replies from the capture and their decoded values.
M8_REPLIES = [
    ("lifetime_energy", "02 06 01 0a 19 01 00 00 00 00 03 88 c4 30 db 4d 03", 59_294_768),
    ("today_energy", "02 06 01 06 15 2d 00 00 34 76 b5 89 03", 13_430),
    ("ac_power", "02 06 01 04 33 04 06 24 db 2f 03", 1_572),
    ("ac_current", "02 06 01 04 33 03 00 43 28 a4 03", 6.7),
    ("ac_frequency", "02 06 01 04 33 02 17 70 36 81 03", 60.0),
    ("pv1_voltage", "02 06 01 04 1c 01 01 a2 40 68 03", 418),
    ("firmware_system", "02 06 01 05 78 05 03 02 03 81 18 03", "3.2.3"),
    ("pv_power", "01 65 b3 b0 00 01 02 05 62 7b 09", 1_378),
]

# The serial number reply arrives as two notifications at MTU 23.
# The serial bytes are synthetic and the CRC was recomputed for them.
SERIAL_FRAGMENTS = [
    "02 06 01 14 00 09 20 20 20 20 20 4f 41 47 31 32 33 34 35 36",
    "37 38 39 30 da ad 03",
]


def h(text: str) -> bytes:
    return bytes.fromhex(text)


def test_allowlist_matches_app_requests_exactly():
    assert {r.key: r.request.hex(" ") for r in READS} == CAPTURED_REQUESTS


def test_allowlist_never_contains_clock_or_unknown_commands():
    for read in READS:
        if read.request[0] == 0x02:
            assert read.request[3] == 2, "serial reads carry no data bytes"
            assert read.request[4:6] not in (h("00 a0"), h("00 a1"), h("64 fd"))
        else:
            assert read.request[1] == 0x65


@pytest.mark.parametrize(("key", "reply", "value"), M8_REPLIES)
def test_decodes_captured_replies(key, reply, value):
    read = BY_KEY[key]
    assert read.decode(parse_reply(read.request, h(reply))) == value


def test_reassembles_multi_notification_reply():
    asm = FrameAssembler()
    assert asm.feed(h(SERIAL_FRAGMENTS[0])) is None
    frame = asm.feed(h(SERIAL_FRAGMENTS[1]))
    assert frame is not None
    read = BY_KEY["serial_number"]
    assert read.decode(parse_reply(read.request, frame)) == "OAG1234567890"


def test_assembler_ignores_etx_byte_inside_data():
    # 0x03 as a data byte must not end the frame early.
    asm = FrameAssembler()
    assert asm.feed(h("02 06 01 05 78 05 03")) is None
    assert asm.feed(h("02 03 81 18 03")) == h("02 06 01 05 78 05 03 02 03 81 18 03")


def test_assembler_handles_one_byte_fragments():
    asm = FrameAssembler()
    frame = h("01 65 b3 b0 00 01 02 05 62 7b 09")
    results = [asm.feed(bytes([b])) for b in frame]
    assert results[:-1] == [None] * (len(frame) - 1)
    assert results[-1] == frame


def test_assembler_rejects_garbage_start_byte():
    asm, junk = FrameAssembler(), h("ff 00")
    with pytest.raises(ProtocolError):
        asm.feed(junk)


def test_modbus_exception_reply_is_an_error():
    asm = FrameAssembler()
    frame = asm.feed(h("01 e5 02 eb 51"))
    assert frame is not None
    with pytest.raises(ProtocolError, match="exception 0x02"):
        parse_reply(BY_KEY["pv_power"].request, frame)


@pytest.mark.parametrize(
    ("key", "reply"),
    [
        ("ac_power", "02 06 01 04 33 04 06 24 db 2e 03"),  # CRC flipped
        ("ac_voltage", "02 06 01 04 33 04 06 24 db 2f 03"),  # reply for a different read
        ("ac_power", "02 06 01 05 33 04 06 24 db 2f 03"),  # length byte wrong
        ("ac_power", "02 15 01 04 33 04 06 24 db 2f 03"),  # NAK instead of ACK
        ("ac_power", "02 06 02 04 33 04 06 24 db 2f 03"),  # wrong address
        ("ac_power", "02 06 01 04 33 04 06 24 db 2f 00"),  # no ETX
        ("pv_power", "ff ff"),  # too short; CRC of the empty payload matches
        ("pv_power", "01 65 b3 b0 00 01 02 05 62 7b 08"),  # CRC flipped
        ("pv_power", "01 65 b3 b1 00 01 02 05 62 7a d8"),  # wrong register, valid CRC
    ],
)
def test_rejects_corrupt_or_mismatched_replies(key, reply):
    request, frame = BY_KEY[key].request, h(reply)
    with pytest.raises(ProtocolError):
        parse_reply(request, frame)


def test_expected_length_of_empty_buffer_is_unknown():
    assert expected_length(b"") is None


def test_assembler_reset_discards_a_partial_frame():
    asm = FrameAssembler()
    assert asm.feed(h(SERIAL_FRAGMENTS[0])) is None
    asm.reset()
    frame = h("01 65 b3 b0 00 01 02 05 62 7b 09")
    assert asm.feed(frame) == frame


def test_short_serial_reply_is_an_error():
    request, frame = BY_KEY["serial_number"].request, h("02 06 01")
    with pytest.raises(ProtocolError, match="bad serial reply"):
        parse_reply(request, frame)


def test_assembler_recovers_after_garbage():
    asm, junk = FrameAssembler(), h("ff 00")
    with pytest.raises(ProtocolError):
        asm.feed(junk)
    assert asm.feed(h("01 e5 02 eb 51")) == h("01 e5 02 eb 51")


def test_assembler_keeps_bytes_after_a_complete_frame():
    asm = FrameAssembler()
    assert asm.feed(h("01 e5 02 eb 51 01 e5")) == h("01 e5 02 eb 51")
    assert asm.feed(h("02 eb 51")) == h("01 e5 02 eb 51")


def test_serial_number_drops_nul_padding():
    data = b"OAG1234567890\x00\x00"
    body = bytes((0x06, 0x01, len(data) + 2, 0x00, 0x09)) + data
    frame = b"\x02" + body + crc16_arc(body).to_bytes(2, "little") + b"\x03"
    read = BY_KEY["serial_number"]
    assert read.decode(parse_reply(read.request, frame)) == "OAG1234567890"
