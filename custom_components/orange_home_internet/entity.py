"""What all entities share."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import OrangeCoordinator


class OrangeEntity(CoordinatorEntity[OrangeCoordinator]):
    """An entity of one internet connection."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: OrangeCoordinator, description: EntityDescription
    ) -> None:
        """Create the entity."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self.entity_description = description
        self._attr_unique_id = f"{entry.unique_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.unique_id or entry.entry_id)},
            name="Orange home internet",
            manufacturer="Orange Belgium",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url="https://e-services.orange.be/nl/overview",
        )

    @property
    def available(self) -> bool:
        """Return True, because the last values stay after a failed update."""
        return True
