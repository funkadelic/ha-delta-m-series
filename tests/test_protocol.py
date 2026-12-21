"""Protocol tests built from frames captured between M Professional and real inverters."""

import pytest

from custom_components.delta_m_series.protocol import (
    CURVE_READS,
    READS,
    FrameAssembler,
    ProtocolError,
    ValueNotAvailable,
    crc16_arc,
    expected_length,
    parse_reply,
)

from .captured import (
    CAPTURED_CURVE_REQUESTS,
    CAPTURED_REQUESTS,
    CODE_REPLIES,
    M4_DAY_REPLIES,
    M4_NIGHT_REPLIES,
    SERIAL_FRAGMENTS,
    SERIAL_REPLY,
    ack_frame,
    nak_frame,
)

BY_KEY = {r.key: r for r in READS}

# M8 replies from the capture and their decoded values.
M8_REPLIES = [
    ("lifetime_energy", "02 06 01 0a 19 01 00 00 00 00 03 88 c4 30 db 4d 03", 59_294_768),
    ("today_energy", "02 06 01 06 15 2d 00 00 34 76 b5 89 03", 13_430),
    ("ac_power", "02 06 01 04 33 04 06 24 db 2f 03", 1_572),
    ("ac_power", "02 06 01 04 33 04 ff ff d9 24 03", 0),  # -1 W at dusk
    ("ac_current", "02 06 01 04 33 03 00 43 28 a4 03", 6.7),
    ("ac_frequency", "02 06 01 04 33 02 17 70 36 81 03", 60.0),
    ("pv1_voltage", "02 06 01 04 1c 01 01 a2 40 68 03", 418),
    ("firmware_system", "02 06 01 05 78 05 03 02 03 81 18 03", "3.2.3"),
    ("pv_power", "01 65 b3 b0 00 01 02 05 62 7b 09", 1_378),
    ("status_code", CODE_REPLIES["status_code"], 0),
    ("error_code", CODE_REPLIES["error_code"], 0),
]


def h(text: str) -> bytes:
    return bytes.fromhex(text)


def test_allowlist_matches_app_requests_exactly():
    assert {r.key: r.request.hex(" ") for r in READS} == CAPTURED_REQUESTS


def test_curve_requests_match_app_requests_exactly():
    """The only frames with data bytes: any other window or value has never been tried on an inverter."""
    assert {r.key: r.request.hex(" ") for r in CURVE_READS} == CAPTURED_CURVE_REQUESTS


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


@pytest.mark.parametrize(("data", "watts"), [("01 80 00", 98_304), ("ff ff ff", 0), ("00 00 80 00", 32_768)])
def test_ac_power_sign_follows_the_reply_width(data, watts):
    """Bit 15 is the sign only in a two-byte reply; in a wider one it is part of the number."""
    assert BY_KEY["ac_power"].decode(h(data)) == watts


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


@pytest.mark.parametrize("key", ["status_code", "ac_power", "ac_current", "ac_frequency"])
def test_empty_reply_is_not_a_zero(key):
    read = BY_KEY[key]
    reply = parse_reply(read.request, h(ack_frame(key, b"")))
    with pytest.raises(ValueNotAvailable):
        read.decode(reply)


def test_modbus_exception_reply_means_value_not_available():
    frame = FrameAssembler().feed(h("01 e5 02 eb 51"))
    assert frame is not None
    with pytest.raises(ValueNotAvailable, match="exception 0x02"):
        parse_reply(BY_KEY["pv_power"].request, frame)


@pytest.mark.parametrize(
    ("key", "reply"),
    [
        ("ac_power", "02 06 01 04 33 04 06 24 db 2e 03"),  # CRC flipped
        ("ac_voltage", "02 06 01 04 33 04 06 24 db 2f 03"),  # reply for a different read
        ("ac_power", "02 06 01 05 33 04 06 24 db 2f 03"),  # length byte wrong
        ("ac_power", "02 15 01 04 33 04 06 24 db 2f 03"),  # NAK header on an ACK body, CRC fails
        ("ac_power", "02 06 02 04 33 04 06 24 db 2f 03"),  # wrong address
        ("ac_power", "02 06 01 04 33 04 06 24 db 2f 00"),  # no ETX
        ("serial_number", "02 4f 41 47 31 32 33 34 03"),  # header lost: the serial stands in its place
        ("pv_power", "ff ff"),  # too short; CRC of the empty payload matches
        ("pv_power", "01 65 b3 b0 00 01 02 05 62 7b 08"),  # CRC flipped
        ("pv_power", "01 65 b3 b1 00 01 02 05 62 7a d8"),  # wrong register, valid CRC
        ("pv_power", "01 e5 02 eb 52"),  # exception with the CRC flipped
        ("pv_power", "01 e6 02 eb a1"),  # exception for another function
    ],
)
def test_rejects_corrupt_or_mismatched_replies(key, reply):
    request, frame = BY_KEY[key].request, h(reply)
    with pytest.raises(ProtocolError) as caught:
        parse_reply(request, frame)
    start = reply[:5]
    for quoted in (start, start.replace(" ", ""), "OAG"):  # spaced hex, plain hex, the serial as text
        assert quoted not in str(caught.value)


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


NAK_KEYS = ["ac_power", "ac_voltage", "ac_current", "ac_frequency"]


@pytest.mark.parametrize("key", NAK_KEYS)
def test_captured_night_nak_means_value_not_available(key):
    request, frame = BY_KEY[key].request, h(M4_NIGHT_REPLIES[key])
    with pytest.raises(ValueNotAvailable):
        parse_reply(request, frame)


def test_value_not_available_is_not_a_protocol_error():
    """Corruption must never be swallowed as "night"."""
    assert not issubclass(ValueNotAvailable, ProtocolError)


@pytest.mark.parametrize(
    ("key", "reply"),
    [
        ("ac_power", "02 15 01 02 33 04 b8 cd 03"),  # CRC flipped
        ("ac_voltage", M4_NIGHT_REPLIES["ac_power"]),  # NAK for a different read
        ("ac_power", "02 15 01 03 33 04 b8 cc 03"),  # length byte wrong
    ],
)
def test_corrupt_nak_is_a_protocol_error(key, reply):
    request, frame = BY_KEY[key].request, h(reply)
    with pytest.raises(ProtocolError):
        parse_reply(request, frame)


def test_frame_helpers_rebuild_captured_frames():
    assert ack_frame("lifetime_energy", h("00000000 01914b90")) == M4_DAY_REPLIES["lifetime_energy"]
    assert nak_frame("ac_power") == M4_NIGHT_REPLIES["ac_power"]
    assert " ".join(SERIAL_FRAGMENTS) == SERIAL_REPLY
    assert ack_frame("pv_power", h("05 62")) == "01 65 b3 b0 00 01 02 05 62 7b 09"
