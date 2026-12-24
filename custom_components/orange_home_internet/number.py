"""The settings that the user can change: peak limit and update interval."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import EntityCategory, UnitOfInformation, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import (
    CONF_LOGIN_INTERVAL,
    CONF_PEAK_LIMIT,
    MAX_LOGIN_INTERVAL,
    MIN_LOGIN_INTERVAL,
)
from .coordinator import OrangeConfigEntry, OrangeCoordinator
from .entity import OrangeEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class OrangeNumberDescription(NumberEntityDescription):
    """A setting, and where it is stored."""

    option: str
    value: Callable[[OrangeCoordinator], float]


PEAK_LIMIT = OrangeNumberDescription(
    key="peak_limit",
    translation_key="peak_limit",
    device_class=NumberDeviceClass.DATA_SIZE,
    native_unit_of_measurement=UnitOfInformation.GIGABYTES,
    native_min_value=1,
    native_max_value=100000,
    native_step=1,
    mode=NumberMode.BOX,
    option=CONF_PEAK_LIMIT,
    value=lambda coordinator: coordinator.peak_limit,
)
LOGIN_INTERVAL = OrangeNumberDescription(
    key="login_interval",
    translation_key="login_interval",
    device_class=NumberDeviceClass.DURATION,
    entity_category=EntityCategory.CONFIG,
    native_unit_of_measurement=UnitOfTime.HOURS,
    native_min_value=MIN_LOGIN_INTERVAL,
    native_max_value=MAX_LOGIN_INTERVAL,
    native_step=1,
    mode=NumberMode.BOX,
    option=CONF_LOGIN_INTERVAL,
    value=lambda coordinator: coordinator.login_interval,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OrangeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the settings of one account."""
    async_add_entities(
        OrangeNumber(entry.runtime_data, description)
        for description in (PEAK_LIMIT, LOGIN_INTERVAL)
    )


class OrangeNumber(OrangeEntity, NumberEntity):
    """A setting that is stored with the account."""

    entity_description: OrangeNumberDescription

    @property
    def available(self) -> bool:
        """Return True, because a setting does not come from Orange."""
        return True

    @property
    def native_value(self) -> float:
        """Return the setting."""
        return self.entity_description.value(self.coordinator)

    async def async_set_native_value(self, value: float) -> None:
        """Store the setting with the account, so it survives a restart."""
        entry = self.coordinator.config_entry
        self.hass.config_entries.async_update_entry(
            entry, options={**entry.options, self.entity_description.option: value}
        )
