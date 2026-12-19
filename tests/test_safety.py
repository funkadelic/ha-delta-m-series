"""Read-only guard.

The inverter has no authentication, so these checks fail if the integration could ever write
anything but an allowlisted read captured from the app.
"""

import ast
from pathlib import Path
from unittest.mock import patch

import pytest
from bleak.exc import BleakError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.delta_m_series import protocol
from custom_components.delta_m_series.client import DeltaClient
from custom_components.delta_m_series.const import GAP_MIN_SECONDS, GAP_SETTLE_SECONDS
from custom_components.delta_m_series.diagnostics import async_get_config_entry_diagnostics

from .captured import CAPTURED_CURVE_REQUESTS, CAPTURED_REQUESTS, CURVE_ECHOES, M4_DAY_VALUES, M4_NIGHT_REPLIES, ack_frame
from .conftest import ADDRESS, M8_ADDRESS, M8_MODEL, FakeInverter, inject_advert, poll, setup_entry

PACKAGE = Path(__file__).parent.parent / "custom_components" / "delta_m_series"
MODULES = sorted(PACKAGE.glob("*.py"))
# A named read is safe to import only because it is one of the allowlisted reads.
NAMED_READS = {name for name, value in vars(protocol).items() if isinstance(value, protocol.Read) and value in protocol.READS}
READ_GROUPS = {"CURVE_PART_READS", "EVENT_LOG_READS", "FIRMWARE_READS"}
ALLOWED_PROTOCOL_NAMES = {
    *NAMED_READS,
    *READ_GROUPS,
    "Answers",
    "CURVE_READS",
    "NOTIFY_UUID",
    "READS",
    "WRITE_UUID",
    "FrameAssembler",
    "ProtocolError",
    "Read",
    "ValueNotAvailable",
    "parse_reply",
}
FRAME_BUILDING_TOKENS = ("fromhex", "_serial_request", "_modbus_request", "crc16_arc", "crc16_modbus", "bytes((", "bytes([")


def calls(attr: str) -> list[tuple[str, str]]:
    found = []
    for path in MODULES:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == attr:
                found.append((path.name, ast.unparse(node)))
    return found


def test_one_write_site_sending_an_allowlisted_request() -> None:
    """A second write, or a payload other than read.request, could change inverter settings."""
    assert calls("write_gatt_char") == [("client.py", "client.write_gatt_char(WRITE_UUID, read.request, response=False)")]


def test_no_descriptor_writes() -> None:
    """A descriptor write is a second path to the device outside the allowlist."""
    assert calls("write_gatt_descriptor") == []


def test_modules_import_only_allowlist_names_from_protocol() -> None:
    """Importing a frame builder would open a path to bytes outside READS."""
    imported: set[str] = set()
    for path in MODULES:
        if path.name == "protocol.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.module == "protocol":
                imported |= {alias.name for alias in node.names}
            # The module object itself exposes every frame builder.
            if isinstance(node, ast.Import | ast.ImportFrom) and "protocol" in {alias.name for alias in node.names}:
                imported.add("protocol")
    assert imported
    assert imported <= ALLOWED_PROTOCOL_NAMES, f"unexpected protocol imports: {imported - ALLOWED_PROTOCOL_NAMES}"


def test_read_groups_hold_only_requests_captured_from_the_app() -> None:
    captured = {*CAPTURED_REQUESTS.values(), *CAPTURED_CURVE_REQUESTS.values()}
    for name in READ_GROUPS:
        assert {read.request.hex(" ") for read in getattr(protocol, name)} <= captured, name


def test_no_frames_built_outside_protocol() -> None:
    """Hand-built bytes would bypass the allowlist that is checked against the app capture."""
    for path in MODULES:
        if path.name != "protocol.py":
            text = path.read_text(encoding="utf-8")
            assert not [t for t in FRAME_BUILDING_TOKENS if t in text], f"{path.name} builds frames"


async def test_every_write_was_captured_from_the_app(
    hass: HomeAssistant, fake_inverter: FakeInverter, fake_m8: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """Day polls, a reconnect, a night poll and a diagnostics download must only send bytes the vendor app sent."""
    m4 = await setup_entry(hass)
    await setup_entry(hass, address=M8_ADDRESS, model=M8_MODEL)
    await poll(hass, freezer)
    await poll(hass, freezer)
    fake_inverter.drop()
    await poll(hass, freezer)
    fake_inverter.replies.update(M4_NIGHT_REPLIES)
    await poll(hass, freezer)
    await async_get_config_entry_diagnostics(hass, m4)

    assert (len(fake_inverter.connections), len(fake_m8.connections)) == (2, 1)
    captured = set(CAPTURED_REQUESTS.values())
    for writes in [*fake_inverter.connections, *fake_m8.connections]:
        assert writes[0].hex(" ") == CAPTURED_REQUESTS["serial_number"]
        assert {w.hex(" ") for w in writes} <= captured


async def test_a_gap_fill_sends_only_frames_the_app_sent(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """Filling an outage reads the stored curve, whose window frames must be the app's own too."""
    hass.config.components.add("recorder")  # the statistics write is not under test
    parts = {f"curve_{n}": ack_frame(f"curve_{n}", bytes(126)) for n in (1, 2, 3)}
    fake_inverter.replies |= CURVE_ECHOES | parts | {"curve_4": ack_frame("curve_4", bytes(8))}
    await setup_entry(hass)
    fake_inverter.connect_error = BleakError("out of range")
    fake_inverter.drop()
    await poll(hass, freezer, seconds=GAP_MIN_SECONDS + 1)
    fake_inverter.connect_error = None
    value = M4_DAY_VALUES["lifetime_energy"] + 500
    fake_inverter.replies["lifetime_energy"] = ack_frame("lifetime_energy", value.to_bytes(8, "big"))
    await poll(hass, freezer)
    with patch("custom_components.delta_m_series.backfill.async_fill_gaps", return_value=[]) as fill:
        await poll(hass, freezer, seconds=GAP_SETTLE_SECONDS + 1)

    fill.assert_awaited_once()
    writes = [w.hex(" ") for connection in fake_inverter.connections for w in connection]
    assert CAPTURED_CURVE_REQUESTS["curve_1"] in writes
    assert set(writes) <= {*CAPTURED_REQUESTS.values(), *CAPTURED_CURVE_REQUESTS.values()}


@pytest.mark.parametrize("key", ["not_a_key", "curve_2"])
async def test_unknown_key_writes_nothing(hass: HomeAssistant, fake_inverter: FakeInverter, key: str) -> None:
    """A key outside the allowlist, or a curve part without its window, must fail before anything is written."""
    inject_advert(hass)
    client = DeltaClient(hass, ADDRESS, "", "", "")
    with pytest.raises(KeyError):
        await client.async_read(["firmware_system", key])
    assert fake_inverter.connections == []
