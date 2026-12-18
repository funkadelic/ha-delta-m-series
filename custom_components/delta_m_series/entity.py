"""What every entity of one inverter shares: its name style, unique ID and device."""

from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import DeltaCoordinator


class DeltaEntity(CoordinatorEntity[DeltaCoordinator]):
    """An entity on the inverter's device page."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: DeltaCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.client.serial}_{key}"
        self._attr_device_info = coordinator.device_info
