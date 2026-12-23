"""Sensors for Orange Belgium Home Internet."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfDataRate, UnitOfInformation
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import OrangeData
from .const import DOMAIN, OFFERS
from .coordinator import OrangeConfigEntry, OrangeCoordinator

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class OrangeSensorDescription(SensorEntityDescription):
    """A sensor and where its value comes from."""

    value: Callable[[OrangeData], str | int | float | datetime | None]
    resets_each_period: bool = False


def _offer(data: OrangeData, position: int) -> str | int | None:
    offer = OFFERS.get(data.offer_id or "")
    return offer[position] if offer else None


def _usage(
    key: str, value: Callable[[OrangeData], float | None]
) -> OrangeSensorDescription:
    return OrangeSensorDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.GIGABYTES,
        state_class=SensorStateClass.TOTAL,
        suggested_display_precision=2,
        value=value,
        resets_each_period=True,
    )


def _time(
    key: str, value: Callable[[OrangeData], datetime | None]
) -> OrangeSensorDescription:
    return OrangeSensorDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.TIMESTAMP,
        value=value,
    )


def _speed(key: str, position: int) -> OrangeSensorDescription:
    return OrangeSensorDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.DATA_RATE,
        native_unit_of_measurement=UnitOfDataRate.MEGABITS_PER_SECOND,
        suggested_display_precision=0,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda data: _offer(data, position),
    )


def _info(
    key: str,
    value: Callable[[OrangeData], str | None],
    options: list[str] | None = None,
    enabled: bool = True,
) -> OrangeSensorDescription:
    return OrangeSensorDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.ENUM if options else None,
        options=options,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=enabled,
        value=value,
    )


SENSORS = (
    _usage("data_used", lambda data: data.used),
    _usage("data_used_peak", lambda data: data.used_peak),
    _usage("data_used_off_peak", lambda data: data.used_off_peak),
    _time("period_start", lambda data: data.period_start),
    _time("period_end", lambda data: data.period_end),
    _time("orange_updated", lambda data: data.orange_updated),
    OrangeSensorDescription(
        key="price",
        translation_key="price",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="EUR",
        suggested_display_precision=2,
        value=lambda data: data.price,
    ),
    _info("plan", lambda data: data.plan),
    _speed("max_download", 0),
    _speed("max_upload", 1),
    _info("region", lambda data: _offer(data, 2), options=["north", "south"]),
    _info("connection", lambda data: _offer(data, 3), options=["cable", "fiber"]),
    _info("modem", lambda data: data.modem),
    # These identify the account, so they are off until the user turns them on.
    _info("customer_number", lambda data: data.customer_number, enabled=False),
    _info("easy_switch_id", lambda data: data.easy_switch_id, enabled=False),
    _info("fcl_id", lambda data: data.fcl_id, enabled=False),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OrangeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors of one account."""
    async_add_entities(
        OrangeSensor(entry.runtime_data, description) for description in SENSORS
    )


class OrangeSensor(CoordinatorEntity[OrangeCoordinator], SensorEntity):
    """One value from the Orange customer zone."""

    _attr_has_entity_name = True
    entity_description: OrangeSensorDescription

    def __init__(
        self, coordinator: OrangeCoordinator, description: OrangeSensorDescription
    ) -> None:
        """Create the sensor."""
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
    def native_value(self) -> str | int | float | datetime | None:
        """Return the value."""
        return self.entity_description.value(self.coordinator.data)

    @property
    def last_reset(self) -> datetime | None:
        """Return the start of the period for the usage sensors."""
        if self.entity_description.resets_each_period:
            return self.coordinator.data.period_start
        return None
