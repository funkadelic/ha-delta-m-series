"""The switch that frees one inverter for another app."""

from typing import Any, override

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import DeltaConfigEntry, DeltaCoordinator

PARALLEL_UPDATES = 1  # on and off run one after the other


async def async_setup_entry(
    hass: HomeAssistant, entry: DeltaConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add the inverter's pause switch."""
    async_add_entities([DeltaPauseSwitch(entry.runtime_data)])


class DeltaPauseSwitch(CoordinatorEntity[DeltaCoordinator], SwitchEntity):
    """On while the inverter is left alone; stays on until it is turned off."""

    _attr_has_entity_name = True
    _attr_translation_key = "pause"
    _attr_entity_category = EntityCategory.CONFIG  # keeps it out of service calls aimed at an area or device

    def __init__(self, coordinator: DeltaCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.client.serial}_pause"
        self._attr_device_info = coordinator.device_info

    @property
    @override
    def available(self) -> bool:
        return True  # the switch must work while the inverter cannot be reached

    @property
    @override
    def is_on(self) -> bool:
        return self.coordinator.client.paused

    @override
    async def async_update(self) -> None:
        """Nothing to read; a poll started here would hold back turning the switch on."""

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_paused(True)

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_paused(False)
