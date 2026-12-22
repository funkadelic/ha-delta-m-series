"""Sensors for one Delta M-series inverter."""

from abc import abstractmethod
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, override

from homeassistant.components.sensor import RestoreSensor, SensorEntity, SensorEntityDescription, SensorExtraStoredData
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import CONF_MODEL, MODEL_KEYS
from .coordinator import DeltaConfigEntry, DeltaCoordinator
from .descriptions import DESCRIPTIONS, FIRMWARE_VERSION, LAST_EVENT, ZIGBEE_DESCRIPTIONS, ReadingDescription, ZigbeeDescription
from .entity import DeltaEntity
from .gaps import Gap

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: DeltaConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add the inverter's sensors."""
    keys = MODEL_KEYS[entry.data[CONF_MODEL]]
    async_add_entities(
        ENERGY_SENSORS.get(description.key, ReadingSensor)(entry.runtime_data, description)
        for description in DESCRIPTIONS
        if description.key in keys
    )
    async_add_entities([LastEventSensor(entry.runtime_data, LAST_EVENT), FirmwareSensor(entry.runtime_data, FIRMWARE_VERSION)])
    async_add_entities(ZigbeeSensor(entry.runtime_data, description) for description in ZIGBEE_DESCRIPTIONS)


class DeltaSensor(DeltaEntity, SensorEntity):
    """A sensor that is unavailable while it has no value."""

    def __init__(self, coordinator: DeltaCoordinator, description: SensorEntityDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    @override
    def available(self) -> bool:
        return super().available and self.native_value is not None


class ReadingSensor(DeltaSensor):
    """A reading from the coordinator's latest poll."""

    entity_description: ReadingDescription

    @property
    @override
    def native_value(self) -> int | float | None:
        data = self.coordinator.data_or_none
        return None if data is None else self.entity_description.value(data)


class EnergySensor(ReadingSensor, RestoreSensor):
    """An energy counter, which continues from its stored value after a restart."""

    _lowest = 0  # the smallest stored value that can be real
    _restored: int | None = None

    @abstractmethod
    def _seed(self, value: int) -> None:
        """Continue this counter's guard from the stored value."""

    @override
    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # Once this reading has landed, an older stored value must not replace it.
        if self.native_value is not None:
            return
        last = await self.async_get_last_sensor_data()
        if last is not None and type(last.native_value) is int and last.native_value >= self._lowest:
            self._restored = last.native_value
            self._seed(last.native_value)

    @property
    @override
    def native_value(self) -> int | float | None:
        return self._restored if self.coordinator.data_or_none is None else super().native_value

    @property
    @override
    def available(self) -> bool:
        # Counters are cumulative: keep the last good value through failed polls.
        return self.coordinator.last_update_success or self.native_value is not None


class TodaySensor(EnergySensor):
    """Today's energy, a real 0 from midnight until dawn."""

    @override
    def _seed(self, value: int) -> None:
        self.coordinator.seed_today(value)


@dataclass
class ReadingStoredData(SensorExtraStoredData):
    """The value to restore, plus the last accepted reading and its time, and the outages not filled yet."""

    reading: tuple[datetime, int] | None
    gaps: tuple[Gap, ...]

    @override
    def as_dict(self) -> dict[str, Any]:
        at, value = self.reading or (None, None)
        gaps = [asdict(gap) | {"start": gap.start.isoformat(), "end": gap.end.isoformat()} for gap in self.gaps]
        return super().as_dict() | {"read_at": at and at.isoformat(), "read_value": value, "gaps": gaps}


class LifetimeSensor(EnergySensor):
    """Lifetime energy, which also remembers when it was read: a state's own time moves with every restart."""

    _lowest = 1  # a stored 0 means the counter was never read

    @override
    def _seed(self, value: int) -> None:
        self.coordinator.seed_lifetime(value)

    @override
    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        stored = await self.async_get_last_extra_data()
        if stored is None or self.coordinator.gaps.last is not None:
            return
        data = stored.as_dict()
        try:
            stored_gaps = data.get("gaps", [])
            gaps = [Gap(**gap | {key: datetime.fromisoformat(gap[key]) for key in ("start", "end")}) for gap in stored_gaps]
        except KeyError, TypeError, ValueError:
            gaps = []  # stored by another version: the outages are lost, the sensor is not
        self.coordinator.gaps.restore(gaps)
        if (at := dt_util.parse_datetime(data.get("read_at") or "")) is not None:
            self.coordinator.gaps.note(data["read_value"], at)

    @property
    @override
    def extra_restore_state_data(self) -> ReadingStoredData:
        return ReadingStoredData(
            self.native_value, self.native_unit_of_measurement, self.coordinator.gaps.last, self.coordinator.gaps.pending
        )


ENERGY_SENSORS: dict[str, type[EnergySensor]] = {"lifetime_energy": LifetimeSensor, "today_energy": TodaySensor}


class LastEventSensor(DeltaSensor):
    """When the newest event log entry happened, with the whole log as an attribute."""

    _unrecorded_attributes = frozenset({"events"})

    @property
    @override
    def native_value(self) -> datetime | None:
        newest = next((event["time"] for event in self.coordinator.optional.events or [] if event["time"]), None)
        if newest is None:
            return None
        # The inverter's clock has no time zone; assume Home Assistant's.
        return datetime.fromisoformat(newest).replace(tzinfo=dt_util.get_default_time_zone())

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"events": self.coordinator.optional.events or []}

    @property
    @override
    def available(self) -> bool:
        return self.coordinator.optional.events is not None  # the last log read stays true through failed polls


class FirmwareSensor(DeltaSensor):
    """The installed system firmware version."""

    @property
    @override
    def native_value(self) -> str | None:
        return self.coordinator.optional.installed_firmware

    @property
    @override
    def available(self) -> bool:
        return self.native_value is not None  # stays true through failed polls and pauses


class ZigbeeSensor(DeltaSensor):
    """One value of the inverter's ZigBee link to its gateway."""

    entity_description: ZigbeeDescription

    @property
    @override
    def native_value(self) -> int | str | None:
        return self.coordinator.optional.zigbee.value(self.entity_description.read)
