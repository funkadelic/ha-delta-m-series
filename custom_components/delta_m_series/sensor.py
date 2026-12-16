"""Sensors for one Delta M-series inverter."""

from datetime import datetime
from typing import Any, override

from homeassistant.components.sensor import RestoreSensor, SensorDeviceClass, SensorEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import CONF_MODEL, DOMAIN, MODEL_KEYS
from .coordinator import DeltaConfigEntry, DeltaCoordinator
from .descriptions import DESCRIPTIONS, LAST_EVENT, ZIGBEE_DESCRIPTIONS

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: DeltaConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add the inverter's sensors."""
    keys = MODEL_KEYS[entry.data[CONF_MODEL]]
    async_add_entities(DeltaSensor(entry.runtime_data, description) for description in DESCRIPTIONS if description.key in keys)
    async_add_entities([LastEventSensor(entry.runtime_data, LAST_EVENT)])
    async_add_entities(ZigbeeSensor(entry.runtime_data, description) for description in ZIGBEE_DESCRIPTIONS)


class DeltaSensor(CoordinatorEntity[DeltaCoordinator], RestoreSensor):
    """A reading from the coordinator's latest poll."""

    _attr_has_entity_name = True
    _restored: int | None = None

    def __init__(self, coordinator: DeltaCoordinator, description: SensorEntityDescription) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        serial = coordinator.client.serial
        self._attr_unique_id = f"{serial}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, serial)},
            manufacturer="Delta Electronics",
            model=coordinator.config_entry.data[CONF_MODEL],
            name=coordinator.config_entry.title,
            serial_number=serial,
        )

    @override
    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # Once this reading has landed, an older stored value must not replace it.
        if self.entity_description.device_class is not SensorDeviceClass.ENERGY or self.native_value is not None:
            return
        last = await self.async_get_last_sensor_data()
        lowest = 1 if self.entity_description.key == "lifetime_energy" else 0  # today's energy is 0 until dawn
        if last is not None and type(last.native_value) is int and last.native_value >= lowest:
            self._restored = last.native_value
            self.coordinator.seed(self.entity_description.key, last.native_value)

    @property
    @override
    def native_value(self) -> Any:
        if (data := self.coordinator.data_or_none) is None:
            return self._restored
        # Description keys are InverterData field names.
        return getattr(data, self.entity_description.key)

    @property
    @override
    def available(self) -> bool:
        if self.entity_description.device_class is SensorDeviceClass.ENERGY:
            # Counters are cumulative: keep the last good value through failed polls.
            return super().available or self.native_value is not None
        return super().available and self.native_value is not None


class LastEventSensor(DeltaSensor):
    """When the newest event log entry happened, with the whole log as an attribute."""

    _unrecorded_attributes = frozenset({"events"})

    @property
    @override
    def native_value(self) -> datetime | None:
        newest = next((event["time"] for event in self.coordinator.events or [] if event["time"]), None)
        if newest is None:
            return None
        # The inverter's clock has no time zone; assume Home Assistant's.
        return datetime.fromisoformat(newest).replace(tzinfo=dt_util.get_default_time_zone())

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"events": self.coordinator.events or []}

    @property
    @override
    def available(self) -> bool:
        return self.coordinator.events is not None  # the last log read stays true through failed polls


class ZigbeeSensor(DeltaSensor):
    """One value of the inverter's ZigBee link to its gateway."""

    @property
    @override
    def native_value(self) -> Any:
        return self.coordinator.zigbee.get(self.entity_description.key)
