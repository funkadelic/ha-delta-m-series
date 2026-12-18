"""The firmware line shown on the device page."""

from .const import FIRMWARE_PLACEHOLDER


def firmware_line(system: str | None, power: str | None, safety: str | None) -> str | None:
    """All three versions, or the system version alone; never a line with only one of power and safety."""
    if system and power and safety:
        return f"{system} (power {power}, safety {safety})"
    return system or None


def replaces(new: str | None, stored: str | None) -> bool:
    """Whether `new` should replace the stored line: a partial line never replaces a complete one."""
    if new is None or new == stored:
        return False
    if stored and stored.endswith(")") and FIRMWARE_PLACEHOLDER in new and FIRMWARE_PLACEHOLDER not in stored:
        return False  # a slow wake-up must not replace real versions with the stand-in
    return not stored or new.endswith(")") or not stored.endswith(")")
