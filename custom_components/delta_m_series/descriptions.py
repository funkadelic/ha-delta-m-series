"""What each sensor is: its key, name, unit and class."""

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.sensor import SensorDeviceClass, SensorEntityDescription, SensorStateClass
from homeassistant.const import (
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfPower,
)

from .data import InverterData
from .protocol import ZIGBEE_PAN_ID, ZIGBEE_SIGNAL, ZIGBEE_STATUS, Read

type Value = Callable[[InverterData], int | float | None]


@dataclass(frozen=True, kw_only=True)
class ReadingDescription(SensorEntityDescription):
    """A sensor for one of the poll's readings."""

    value: Value


@dataclass(frozen=True, kw_only=True)
class ZigbeeDescription(SensorEntityDescription):
    """A sensor for one ZigBee read."""

    read: Read[int | str]


_PV_VOLTAGES: dict[str, Value] = {
    "pv1_voltage": lambda data: data.pv1_voltage,
    "pv2_voltage": lambda data: data.pv2_voltage,
    "pv3_voltage": lambda data: data.pv3_voltage,
}
_PV_CURRENTS: dict[str, Value] = {
    "pv1_current": lambda data: data.pv1_current,
    "pv2_current": lambda data: data.pv2_current,
    "pv3_current": lambda data: data.pv3_current,
}
_CODES: dict[str, Value] = {
    "status_code": lambda data: data.status_code,
    "error_code": lambda data: data.error_code,
}

DESCRIPTIONS = (
    ReadingDescription(
        key="lifetime_energy",
        value=lambda data: data.lifetime_energy,
        translation_key="lifetime_energy",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
        suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    ),
    ReadingDescription(
        key="today_energy",
        value=lambda data: data.today_energy,
        translation_key="today_energy",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
        suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    ),
    ReadingDescription(
        key="ac_power",
        value=lambda data: data.ac_power,
        translation_key="ac_power",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    ReadingDescription(
        key="ac_voltage",
        value=lambda data: data.ac_voltage,
        translation_key="ac_voltage",
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
    ),
    ReadingDescription(
        key="ac_current",
        value=lambda data: data.ac_current,
        translation_key="ac_current",
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        suggested_display_precision=1,
    ),
    ReadingDescription(
        key="ac_frequency",
        value=lambda data: data.ac_frequency,
        translation_key="ac_frequency",
        device_class=SensorDeviceClass.FREQUENCY,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        suggested_display_precision=2,
    ),
    ReadingDescription(
        key="pv_power",
        value=lambda data: data.pv_power,
        translation_key="pv_power",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    *(
        ReadingDescription(
            key=key,
            value=value,
            translation_key=key,
            device_class=SensorDeviceClass.VOLTAGE,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        )
        for key, value in _PV_VOLTAGES.items()
    ),
    *(
        ReadingDescription(
            key=key,
            value=value,
            translation_key=key,
            device_class=SensorDeviceClass.CURRENT,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
            suggested_display_precision=1,
        )
        for key, value in _PV_CURRENTS.items()
    ),
    # We don't know yet what the numbers mean, so they show raw.
    *(
        ReadingDescription(key=key, value=value, translation_key=key, entity_category=EntityCategory.DIAGNOSTIC)
        for key, value in _CODES.items()
    ),
)

LAST_EVENT = SensorEntityDescription(
    key="last_event",
    translation_key="last_event",
    device_class=SensorDeviceClass.TIMESTAMP,
    entity_category=EntityCategory.DIAGNOSTIC,
)

FIRMWARE_VERSION = SensorEntityDescription(
    key="firmware_version", translation_key="firmware_version", entity_category=EntityCategory.DIAGNOSTIC
)

ZIGBEE_DESCRIPTIONS = (
    ZigbeeDescription(
        key="zigbee_status", read=ZIGBEE_STATUS, translation_key="zigbee_status", entity_category=EntityCategory.DIAGNOSTIC
    ),
    ZigbeeDescription(
        key="zigbee_signal",
        read=ZIGBEE_SIGNAL,
        translation_key="zigbee_signal",
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    ZigbeeDescription(
        key="zigbee_pan_id", read=ZIGBEE_PAN_ID, translation_key="zigbee_pan_id", entity_category=EntityCategory.DIAGNOSTIC
    ),
)
