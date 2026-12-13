"""Guard the BLE hold script: it must stay read-only and classify replies correctly.

The inverter has no authentication, so any byte the script writes is acted on. The static
checks fail if the script ever writes something other than an entry of protocol.READS.
"""

import ast
import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).parent.parent
SCRIPT = REPO_ROOT / "scripts" / "delta_ble_hold.py"

ALLOWED_PROTOCOL_NAMES = {"NOTIFY_UUID", "READS", "WRITE_UUID", "FrameAssembler", "ProtocolError", "parse_reply"}
FRAME_BUILDING_TOKENS = ("fromhex", "serial_request", "modbus_request", "bytes((", "bytes([")

# M8 lifetime energy reply from the capture.
LIFETIME_REPLY = "02 06 01 0a 19 01 00 00 00 00 03 88 c4 30 db 4d 03"


def load(monkeypatch: pytest.MonkeyPatch, *flags: str) -> ModuleType:
    """Import the script as a module, with `flags` as its command-line arguments."""
    monkeypatch.setattr("sys.argv", ["delta_ble_hold.py", *flags])
    spec = importlib.util.spec_from_file_location("delta_ble_hold_under_test", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_for(module: ModuleType, key: str) -> object:
    return next(r for r in module.READS if r.key == key)


def test_missing_reply_is_a_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """A silent inverter must be recorded as TIMEOUT, not crash or be logged as a value."""
    hold = load(monkeypatch)
    assert hold.classify(read_for(hold, "ac_power"), None) == ("TIMEOUT", "")


def test_good_reply_is_acked_with_its_decoded_value(monkeypatch: pytest.MonkeyPatch) -> None:
    """A captured reply must decode, so the CSV value column matches the app."""
    hold = load(monkeypatch)
    frame = bytes.fromhex(LIFETIME_REPLY)
    assert hold.classify(read_for(hold, "lifetime_energy"), frame) == ("ACK", "59294768")


def test_corrupt_reply_is_bad_not_a_value(monkeypatch: pytest.MonkeyPatch) -> None:
    """A CRC failure must never be recorded as a reading."""
    hold = load(monkeypatch)
    frame = bytes.fromhex(LIFETIME_REPLY.replace("db 4d", "db 4e"))
    status, value = hold.classify(read_for(hold, "lifetime_energy"), frame)
    assert status == "BAD"
    assert "CRC mismatch" in value


def test_nak_frame_is_classified_by_its_first_two_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Night NAKs are data; they must not be mistaken for bad frames."""
    hold = load(monkeypatch)
    frame = bytes.fromhex("02 15 01 02 33 04 00 00 03")
    assert hold.classify(read_for(hold, "ac_power"), frame) == ("NAK", "")


def test_modbus_exception_frame_is_classified_exc(monkeypatch: pytest.MonkeyPatch) -> None:
    """The PV power read answers with an exception frame when unavailable."""
    hold = load(monkeypatch)
    frame = bytes.fromhex("01 e5 02 00 00")
    assert hold.classify(read_for(hold, "pv_power"), frame) == ("EXC", "")


def test_all_flag_probes_every_read_after_the_serial(monkeypatch: pytest.MonkeyPatch) -> None:
    """--all must cover the 16 non-serial reads; the serial read is sent separately first."""
    hold = load(monkeypatch, "--all")
    assert list(hold.READS[1:]) == hold.PROBES
    assert len(hold.PROBES) == 16


def test_default_probes_are_the_three_headline_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without --all the poll stays small enough for a long hold."""
    hold = load(monkeypatch)
    assert [r.key for r in hold.PROBES] == ["lifetime_energy", "today_energy", "ac_power"]


def test_script_has_one_write_and_it_sends_an_allowlisted_request() -> None:
    """Any second write, or a payload other than read.request, could change inverter settings."""
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    writes = [
        ast.unparse(node)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "write_gatt_char"
    ]
    assert writes == ["client.write_gatt_char(WRITE_UUID, read.request, response=False)"]


def test_script_imports_only_allowlist_names_from_protocol() -> None:
    """Importing a frame builder would open a path to bytes outside READS."""
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    imports = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module == "protocol"]
    imported = {alias.name for node in imports for alias in node.names}
    assert imported
    assert imported <= ALLOWED_PROTOCOL_NAMES, f"unexpected protocol imports: {imported - ALLOWED_PROTOCOL_NAMES}"


def test_script_builds_no_frames_itself() -> None:
    """Hand-built bytes would bypass the allowlist that tests/test_protocol.py checks against the app."""
    text = SCRIPT.read_text(encoding="utf-8")
    found = [token for token in FRAME_BUILDING_TOKENS if token in text]
    assert not found, f"script builds frames with: {found}"
