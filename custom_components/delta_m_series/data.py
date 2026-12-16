"""One poll's readings and the inverter's device page."""

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceInfo

from .const import CONF_MODEL, DOMAIN


@dataclass(frozen=True)
class InverterData:
    """One poll's readings; field names equal the keys in MODEL_KEYS."""

    lifetime_energy: int | None
    today_energy: int | None
    ac_power: int | None
    ac_voltage: int | None
    ac_current: float | None
    ac_frequency: float | None
    pv1_voltage: int | None
    pv1_current: float | None
    pv2_voltage: int | None
    pv2_current: float | None
    pv_power: int | None
    status_code: int | None
    error_code: int | None
    pv3_voltage: int | None = None  # M8 only: the M4 is never asked
    pv3_current: float | None = None


def device_info(entry: ConfigEntry, serial: str) -> DeviceInfo:
    """The device page of the inverter an entry stands for."""
    return DeviceInfo(
        identifiers={(DOMAIN, serial)},
        manufacturer="Delta Electronics",
        model=entry.data[CONF_MODEL],
        name=entry.title,
        serial_number=serial,
    )
