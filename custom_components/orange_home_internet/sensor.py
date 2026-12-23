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
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfDataRate,
    UnitOfInformation,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_time_change
from homeassistant.util import dt as dt_util

from .api import OrangeData
from .const import OFFERS
from .coordinator import OrangeConfigEntry
from .entity import OrangeEntity
from .pace import Pace, calculate_pace

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class OrangeSensorDescription(SensorEntityDescription):
    """A sensor and where its value comes from."""

    value: Callable[[OrangeData], str | int | float | datetime | None]
    resets_each_period: bool = False


@dataclass(frozen=True, kw_only=True)
class OrangePaceDescription(SensorEntityDescription):
    """A sensor that compares the peak usage with the limit."""

    value: Callable[[Pace], str | int | float | None]


def _offer(data: OrangeData, position: int) -> str | int | None:
    codes = (*data.product_codes, data.offer_id)
    offer = next((OFFERS[code] for code in codes if code in OFFERS), None)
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


def _percentage(
    key: str, value: Callable[[Pace], float | None]
) -> OrangePaceDescription:
    return OrangePaceDescription(
        key=key,
        translation_key=key,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value=value,
    )


def _amount(key: str, value: Callable[[Pace], float | None]) -> OrangePaceDescription:
    return OrangePaceDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.GIGABYTES,
        suggested_display_precision=2,
        value=value,
    )


PACE_SENSORS = (
    _percentage("peak_used_percentage", lambda pace: pace.used_percentage),
    _amount("peak_remaining", lambda pace: pace.remaining),
    _percentage("period_progress", lambda pace: pace.period_progress),
    OrangePaceDescription(
        key="days_left",
        translation_key="days_left",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.DAYS,
        suggested_display_precision=0,
        value=lambda pace: pace.days_left,
    ),
    _amount("peak_allowance", lambda pace: pace.allowance),
    _amount("peak_difference", lambda pace: pace.difference),
    OrangePaceDescription(
        key="peak_status",
        translation_key="peak_status",
        device_class=SensorDeviceClass.ENUM,
        options=["ahead", "within"],
        value=lambda pace: pace.status,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OrangeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors of one account."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            *(OrangeSensor(coordinator, description) for description in SENSORS),
            *(OrangePaceSensor(coordinator, item) for item in PACE_SENSORS),
        ]
    )


class OrangePaceSensor(OrangeEntity, SensorEntity):
    """One value that follows from the limit and the time."""

    entity_description: OrangePaceDescription

    async def async_added_to_hass(self) -> None:
        """Follow the clock too, because the values change every hour."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_track_time_change(self.hass, self._hour_changed, minute=0, second=0)
        )

    @callback
    def _hour_changed(self, _now: datetime) -> None:
        self.async_write_ha_state()

    @property
    def native_value(self) -> str | int | float | None:
        """Return the value for this hour."""
        return self.entity_description.value(
            calculate_pace(
                self.coordinator.data, self.coordinator.peak_limit, dt_util.utcnow()
            )
        )


class OrangeSensor(OrangeEntity, SensorEntity):
    """One value from the Orange customer zone."""

    entity_description: OrangeSensorDescription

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
