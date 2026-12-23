"""Whether it is peak time now."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.util import dt as dt_util

from .coordinator import OrangeConfigEntry
from .entity import OrangeEntity
from .pace import is_peak_time, next_peak_change

PARALLEL_UPDATES = 0

PEAK_TIME = BinarySensorEntityDescription(key="peak_time", translation_key="peak_time")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OrangeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the peak time of one account."""
    async_add_entities([OrangePeakTime(entry.runtime_data, PEAK_TIME)])


class OrangePeakTime(OrangeEntity, BinarySensorEntity):
    """On while data counts towards the peak limit."""

    _cancel: CALLBACK_TYPE | None = None

    @property
    def available(self) -> bool:
        """Return True, because the clock does not depend on Orange."""
        return True

    @property
    def is_on(self) -> bool:
        """Return whether it is peak time."""
        return is_peak_time(dt_util.utcnow())

    async def async_added_to_hass(self) -> None:
        """Follow the clock."""
        await super().async_added_to_hass()
        self._schedule()

    async def async_will_remove_from_hass(self) -> None:
        """Stop following the clock."""
        if self._cancel:
            self._cancel()
            self._cancel = None

    @callback
    def _schedule(self) -> None:
        self._cancel = async_track_point_in_utc_time(
            self.hass, self._changed, next_peak_change(dt_util.utcnow())
        )

    @callback
    def _changed(self, _now: datetime) -> None:
        self._schedule()
        self.async_write_ha_state()
