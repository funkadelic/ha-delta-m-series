"""One poll's readings and the inverter's device page."""

from dataclasses import dataclass, replace
from typing import Self

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceInfo

from .const import CONF_MODEL, DOMAIN
from .protocol import (
    AC_CURRENT,
    AC_FREQUENCY,
    AC_POWER,
    AC_VOLTAGE,
    ERROR_CODE,
    LIFETIME_ENERGY,
    PV1_CURRENT,
    PV1_VOLTAGE,
    PV2_CURRENT,
    PV2_VOLTAGE,
    PV3_CURRENT,
    PV3_VOLTAGE,
    PV_POWER,
    STATUS_CODE,
    TODAY_ENERGY,
    Answers,
)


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

    @classmethod
    def from_answers(cls, answers: Answers) -> Self:
        return cls(
            lifetime_energy=answers.value(LIFETIME_ENERGY),
            today_energy=answers.value(TODAY_ENERGY),
            ac_power=answers.value(AC_POWER),
            ac_voltage=answers.value(AC_VOLTAGE),
            ac_current=answers.value(AC_CURRENT),
            ac_frequency=answers.value(AC_FREQUENCY),
            pv1_voltage=answers.value(PV1_VOLTAGE),
            pv1_current=answers.value(PV1_CURRENT),
            pv2_voltage=answers.value(PV2_VOLTAGE),
            pv2_current=answers.value(PV2_CURRENT),
            pv_power=answers.value(PV_POWER),
            status_code=answers.value(STATUS_CODE),
            error_code=answers.value(ERROR_CODE),
            pv3_voltage=answers.value(PV3_VOLTAGE),
            pv3_current=answers.value(PV3_CURRENT),
        )

    def with_live_from(self, last: Self) -> Self:
        """These readings with the AC and string values of the last poll; the rest keep answering at night."""
        return replace(
            last,
            lifetime_energy=self.lifetime_energy,
            today_energy=self.today_energy,
            pv_power=self.pv_power,
            status_code=self.status_code,
            error_code=self.error_code,
        )


def device_info(entry: ConfigEntry, serial: str) -> DeviceInfo:
    """The device page of the inverter an entry stands for."""
    return DeviceInfo(
        identifiers={(DOMAIN, serial)},
        manufacturer="Delta Electronics",
        model=entry.data[CONF_MODEL],
        name=entry.title,
        serial_number=serial,
    )
