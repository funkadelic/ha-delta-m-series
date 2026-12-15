"""Decode the event log stored in the inverter."""

from datetime import datetime
from typing import Any, Final

ENTRY_BYTES: Final = 18
CHANGES: Final = {3: "off->on", 5: "on->off"}
# Names as M Professional shows them, for the event bits seen so far; what single bits mean is mostly unknown.
EVENTS: Final = {
    "04000000000000000000": "Inverter Over Current(HW)",
    "00010000000000000000": "PV Under Voltage",
    "00000040000000000000": "Synchronous Voltage Build Fail",
    "01000000000000808466": "Safety Relative Function Fault, Arc Fault Warning",
}


def decode_log(data: bytes) -> list[dict[str, Any]]:
    """Decode the entries of one reply, in the inverter's order."""
    return [_decode_entry(data[start : start + ENTRY_BYTES]) for start in range(0, len(data), ENTRY_BYTES)]


def _decode_entry(entry: bytes) -> dict[str, Any]:
    """Decode one entry; whatever cannot be read is None, and the raw bytes are always kept."""
    raw = entry.hex(" ")
    if len(entry) != ENTRY_BYTES or (sum(entry) - entry[16]) & 0xFF != entry[16]:
        return {"time": None, "change": None, "event": None, "raw": raw}
    month, day, hour, year, second, minute = entry[:6]
    try:
        time = datetime(2000 + year, month, day, hour, minute, second).isoformat()  # inverter clock, no time zone
    except ValueError:
        time = None
    return {"time": time, "change": CHANGES.get(entry[17]), "event": EVENTS.get(entry[6:16].hex()), "raw": raw}
