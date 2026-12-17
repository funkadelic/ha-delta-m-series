"""Read-only guard.

The inverter has no authentication, so these checks fail if the integration could ever write
anything but an allowlisted read captured from the app.
"""

import ast
from pathlib import Path

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.delta_m_series.client import DeltaClient
from custom_components.delta_m_series.diagnostics import async_get_config_entry_diagnostics

from .captured import CAPTURED_REQUESTS, M4_NIGHT_REPLIES
from .conftest import ADDRESS, M8_ADDRESS, M8_MODEL, FakeInverter, inject_advert, poll, setup_entry

PACKAGE = Path(__file__).parent.parent / "custom_components" / "delta_m_series"
MODULES = sorted(PACKAGE.glob("*.py"))
ALLOWED_PROTOCOL_NAMES = {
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


@pytest.mark.parametrize("key", ["not_a_key", "curve_2"])
async def test_unknown_key_writes_nothing(hass: HomeAssistant, fake_inverter: FakeInverter, key: str) -> None:
    """A key outside the allowlist, or a curve part without its window, must fail before anything is written."""
    inject_advert(hass)
    client = DeltaClient(hass, ADDRESS, "", "")
    with pytest.raises(KeyError):
        await client.async_read(["firmware_system", key])
    assert fake_inverter.connections == []
