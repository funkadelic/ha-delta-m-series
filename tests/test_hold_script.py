"""Guard the BLE hold script: it must stay read-only and classify replies correctly.

The inverter has no authentication, so any byte the script writes is acted on. The static
checks fail if the script ever writes something other than an entry of protocol.READS.
"""

import ast
import asyncio
import dataclasses
import importlib.util
import inspect
from collections import deque
from pathlib import Path
from types import ModuleType

import pytest

from custom_components.delta_m_series.protocol import FrameAssembler, crc16_modbus

from .captured import M4_NIGHT_REPLIES

REPO_ROOT = Path(__file__).parent.parent
SCRIPT = REPO_ROOT / "scripts" / "delta_ble_hold.py"

ALLOWED_PROTOCOL_NAMES = {
    "NOTIFY_UUID",
    "READS",
    "WRITE_UUID",
    "FrameAssembler",
    "ProtocolError",
    "ValueNotAvailable",
    "parse_reply",
}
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
    frame = bytes.fromhex(M4_NIGHT_REPLIES["ac_power"])
    assert hold.classify(read_for(hold, "ac_power"), frame) == ("NAK", "")


def test_corrupt_nak_or_exception_is_bad(monkeypatch: pytest.MonkeyPatch) -> None:
    """A frame that only looks like a NAK or an exception must not be logged as one."""
    hold = load(monkeypatch)
    assert hold.classify(read_for(hold, "ac_power"), bytes.fromhex("02 15 01 02 33 04 00 00 03"))[0] == "BAD"
    assert hold.classify(read_for(hold, "pv_power"), bytes.fromhex("01 e5 02 00 00"))[0] == "BAD"


def test_modbus_exception_frame_is_classified_exc(monkeypatch: pytest.MonkeyPatch) -> None:
    """The PV power read answers with an exception frame when unavailable."""
    hold = load(monkeypatch)
    body = bytes.fromhex("01 e5 02")
    frame = body + crc16_modbus(body).to_bytes(2, "little")
    assert hold.classify(read_for(hold, "pv_power"), frame) == ("EXC", "")


def test_all_flag_probes_every_read_after_the_serial(monkeypatch: pytest.MonkeyPatch) -> None:
    """--all must cover the 31 non-serial reads; the serial read is sent separately first."""
    hold = load(monkeypatch, "--all")
    assert list(hold.READS[1:]) == hold.PROBES
    assert len(hold.PROBES) == 31


def test_default_probes_are_the_three_headline_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without --all the poll stays small enough for a long hold."""
    hold = load(monkeypatch)
    assert [r.key for r in hold.PROBES] == ["lifetime_energy", "today_energy", "ac_power"]


def test_scripts_have_one_write_and_it_sends_an_allowlisted_request() -> None:
    """Any second write in any PC script, or a payload other than read.request, could change inverter settings."""
    writes = [
        (path.name, ast.unparse(node))
        for path in sorted((REPO_ROOT / "scripts").glob("*.py"))
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "write_gatt_char"
    ]
    assert writes == [(SCRIPT.name, "client.write_gatt_char(WRITE_UUID, read.request, response=False)")]


def test_script_imports_only_allowlist_names_from_protocol() -> None:
    """Importing a frame builder would open a path to bytes outside READS."""
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    imports = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module == "protocol"]
    imported = {alias.name for node in imports for alias in node.names}
    # A plain module import exposes every frame builder.
    imported |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names if a.name == "protocol"}
    assert imported
    assert imported <= ALLOWED_PROTOCOL_NAMES, f"unexpected protocol imports: {imported - ALLOWED_PROTOCOL_NAMES}"


def test_script_sends_the_serial_read_before_any_probe() -> None:
    """The inverter drops a link whose first request is not the serial read."""
    text = SCRIPT.read_text(encoding="utf-8")
    serial = text.index("await request(client, asm, got, READS[0], session, 0)")
    assert serial < text.index("for r in PROBES:")


def test_every_request_call_passes_an_allowlisted_read() -> None:
    """The write sends read.request, so the read itself must come from READS[0] or PROBES."""
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    reads: list[str] = []

    def visit(node: ast.AST, probe_names: frozenset[str]) -> None:
        if isinstance(node, ast.For) and ast.unparse(node.iter) == "PROBES":
            probe_names |= {ast.unparse(node.target)}
        if isinstance(node, ast.Call) and ast.unparse(node.func) == "request":
            read = ast.unparse(node.args[3])
            reads.append("a probe" if read in probe_names else read)
        for child in ast.iter_child_nodes(node):
            visit(child, probe_names)

    visit(tree, frozenset())
    uses = [n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == "request"]
    assert sorted(reads) == ["READS[0]", "a probe"]
    assert len(uses) == len(reads), "request is used other than by a direct call"


def test_script_builds_no_frames_itself() -> None:
    """Hand-built bytes would bypass the allowlist that tests/test_protocol.py checks against the app."""
    text = SCRIPT.read_text(encoding="utf-8")
    found = [token for token in FRAME_BUILDING_TOKENS if token in text]
    assert not found, f"script builds frames with: {found}"


@pytest.mark.parametrize(("status", "result", "gaps_left"), [("TIMEOUT", "DEAD", 1), ("ACK", "", 0)])
async def test_a_round_of_timeouts_ends_the_session(
    monkeypatch: pytest.MonkeyPatch, status: str, result: str, gaps_left: int
) -> None:
    """A link where every probe times out is dead and must not poll later gaps; one answer keeps it polling."""
    hold = load(monkeypatch)
    sent: list[str] = []

    async def fake_request(_client, _asm, _got, read, _session, _poll_no):
        sent.append(read.key)
        return ("ACK", "1") if read.key == "serial_number" else (status, "")

    monkeypatch.setattr(hold, "request", fake_request)
    monkeypatch.setattr(hold, "emit", lambda *_args, **_kwargs: None)
    gaps = deque([(1, 0), (2, 0)])
    assert await hold.poll(None, None, None, asyncio.Event(), gaps, 1) == result
    assert sent[0] == "serial_number"
    assert len(gaps) == gaps_left


class FakeClient:
    """Queue the given frames when a request is written, as notifications would."""

    def __init__(self, got: asyncio.Queue, *frames: bytes) -> None:
        self._got = got
        self._frames = frames

    async def write_gatt_char(self, *_args: object, **_kwargs: object) -> None:
        for frame in self._frames:
            self._got.put_nowait(frame)


async def ask(hold: ModuleType, key: str, *frames: bytes) -> tuple[str, str]:
    """Send one read whose answer is `frames`, in order."""
    got: asyncio.Queue = asyncio.Queue()
    return await hold.request(FakeClient(got, *frames), FrameAssembler(), got, read_for(hold, key), 1, 1)


async def test_late_reply_to_another_read_is_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    """A reply that arrives after its own read timed out must not cost the next read its answer."""
    hold = load(monkeypatch)
    late_nak = bytes.fromhex(M4_NIGHT_REPLIES["ac_power"])
    rows: list[tuple[str, bytes]] = []
    monkeypatch.setattr(hold, "emit", lambda _s, _p, _key, status, _ms="", raw=b"", value="": rows.append((status, raw)))
    assert await ask(hold, "lifetime_energy", late_nak, bytes.fromhex(LIFETIME_REPLY)) == ("ACK", "59294768")
    assert rows == [("LATE", late_nak), ("ACK", bytes.fromhex(LIFETIME_REPLY))]


async def test_damaged_reply_is_still_logged_as_bad(monkeypatch: pytest.MonkeyPatch) -> None:
    """Skipping late replies must not hide frames that fail their CRC."""
    hold = load(monkeypatch)
    damaged = bytes.fromhex(LIFETIME_REPLY.replace("db 4d", "db 4e"))
    assert (await ask(hold, "lifetime_energy", damaged))[0] == "BAD"


async def test_modbus_exception_answers_its_own_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """A refused register must be logged as EXC, not skipped as a late reply."""
    hold = load(monkeypatch)
    body = bytes.fromhex("01 e5 02")
    assert await ask(hold, "pv_power", body + crc16_modbus(body).to_bytes(2, "little")) == ("EXC", "")


async def test_read_outside_the_allowlist_is_never_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    """The static checks cannot see a read built at run time, so request() has to refuse it."""
    hold = load(monkeypatch)
    forged = dataclasses.replace(hold.READS[1], request=b"\x00")
    got: asyncio.Queue = asyncio.Queue()
    client, asm = FakeClient(got, b"sent"), FrameAssembler()
    with pytest.raises(ValueError, match="allowlisted"):
        await hold.request(client, asm, got, forged, 1, 1)
    assert got.empty()


@pytest.mark.parametrize("trouble", ["none", "stop hangs", "start fails", "start hangs"])
async def test_stalled_scan_restarts(monkeypatch: pytest.MonkeyPatch, trouble: str) -> None:
    """A deaf scanner must be replaced, whether the adapter is wedged or Bluetooth is still off."""
    hold = load(monkeypatch)
    scanners: list[FakeScanner] = []

    class FakeScanner:
        """Behave like bleak's Windows scanner, with the trouble on the first stop or restart."""

        def __init__(self, _callback: object) -> None:
            scanners.append(self)
            self.number = len(scanners)
            self.running = False

        async def start(self) -> None:
            if self.running:
                raise hold.BleakError("Scanner already started")
            if self.number == 2 and trouble == "start fails":
                raise hold.BleakError("Bluetooth radio is not powered on")
            if self.number == 2 and trouble == "start hangs":
                await asyncio.Event().wait()
            self.running = True
            if self.number > 1:
                hold.FOUND.set()

        async def stop(self) -> None:
            assert self.running
            if self.number == 1 and trouble == "stop hangs":
                await asyncio.Event().wait()
            self.running = False

    monkeypatch.setattr(hold, "BleakScanner", FakeScanner)
    wait_for = asyncio.wait_for
    monkeypatch.setattr(hold.asyncio, "wait_for", lambda aw, timeout: wait_for(aw, min(timeout, 0.01)))
    scan = hold.Scan()
    await scan.start()
    monkeypatch.setitem(hold.SEEN, "any", hold.time.monotonic() - 121)
    await wait_for(hold.next_advert(scan, 1), 5)
    assert len(scanners) == (3 if trouble.startswith("start") else 2)
    assert scanners[-1].running
    assert scanners[0].running == (trouble == "stop hangs")


async def test_working_scan_is_not_restarted(monkeypatch: pytest.MonkeyPatch) -> None:
    """Waiting for the inverter while other devices are heard is normal, and a restart would miss adverts."""
    hold = load(monkeypatch)
    restarts: list[int] = []
    waits: list[int] = []

    class FakeScan:
        async def restart(self) -> None:
            restarts.append(1)

    async def fake_wait_for(aw, **_kwargs: object) -> None:
        aw.close()
        waits.append(1)
        if len(waits) == 2:
            hold.FOUND.set()
        raise TimeoutError

    monkeypatch.setattr(hold.asyncio, "wait_for", fake_wait_for)
    monkeypatch.setitem(hold.SEEN, "any", hold.time.monotonic())
    await hold.next_advert(FakeScan(), 1)
    assert len(waits) == 2
    assert not restarts


def test_loaded_protocol_and_requests_are_logged(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """A stale protocol.py beside the script on Windows must be visible in the log."""
    hold = load(monkeypatch)
    hold.log_requests()
    out = capsys.readouterr().out
    assert f"protocol: {inspect.getfile(hold.parse_reply)}\n" in out
    for read in (hold.READS[0], *hold.PROBES):
        assert f"{read.key}: {read.request.hex(' ')}" in out
