"""Repair issues for an unreachable inverter and an unfilled outage."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN, UNREACHABLE_SECONDS
from .gaps import Gap


def _unreachable_id(entry: ConfigEntry) -> str:
    return f"unreachable_{entry.entry_id}"


@callback
def raise_unreachable(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Say that the inverter has not been read for too long."""
    ir.async_create_issue(
        hass,
        DOMAIN,
        _unreachable_id(entry),
        config_entry_id=entry.entry_id,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="unreachable",
        translation_placeholders={"name": entry.title, "hours": str(UNREACHABLE_SECONDS // 3600)},
    )


@callback
def clear_unreachable(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Take the unreachable issue back, also one the user ignored, so the next outage shows again."""
    ir.async_delete_issue(hass, DOMAIN, _unreachable_id(entry))


@callback
def raise_unfilled(hass: HomeAssistant, entry: ConfigEntry, gap: Gap) -> None:
    """Say that an outage stays unfilled; each outage has its own issue, so ignoring one does not hide the next."""
    ir.async_create_issue(
        hass,
        DOMAIN,
        f"unfilled_outage_{entry.entry_id}_{int(gap.start.timestamp())}",
        config_entry_id=entry.entry_id,
        is_fixable=False,
        is_persistent=True,  # the outage is forgotten by now, so nothing would raise it again after a restart
        severity=ir.IssueSeverity.WARNING,
        translation_key="unfilled_outage",
        translation_placeholders={"name": entry.title, "span": gap.span},
    )
