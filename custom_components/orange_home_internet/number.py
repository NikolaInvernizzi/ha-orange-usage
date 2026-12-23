"""The peak limit, which the user can change."""

from __future__ import annotations

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import UnitOfInformation
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_PEAK_LIMIT
from .coordinator import OrangeConfigEntry
from .entity import OrangeEntity

PARALLEL_UPDATES = 0

PEAK_LIMIT = NumberEntityDescription(
    key="peak_limit",
    translation_key="peak_limit",
    device_class=NumberDeviceClass.DATA_SIZE,
    native_unit_of_measurement=UnitOfInformation.GIGABYTES,
    native_min_value=1,
    native_max_value=100000,
    native_step=1,
    mode=NumberMode.BOX,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OrangeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the limit of one account."""
    async_add_entities([OrangePeakLimit(entry.runtime_data, PEAK_LIMIT)])


class OrangePeakLimit(OrangeEntity, NumberEntity):
    """How much data can be used in peak hours per period."""

    @property
    def available(self) -> bool:
        """Return True, because the limit does not come from Orange."""
        return True

    @property
    def native_value(self) -> float:
        """Return the limit."""
        return self.coordinator.peak_limit

    async def async_set_native_value(self, value: float) -> None:
        """Store the limit with the account, so it survives a restart."""
        entry = self.coordinator.config_entry
        self.hass.config_entries.async_update_entry(
            entry, options={**entry.options, CONF_PEAK_LIMIT: value}
        )
