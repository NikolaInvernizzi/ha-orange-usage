"""A button to update without waiting for the next planned login."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import OrangeConfigEntry
from .entity import OrangeEntity

# One press at a time, so quick presses share one login.
PARALLEL_UPDATES = 1

UPDATE_NOW = ButtonEntityDescription(key="update_now", translation_key="update_now")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OrangeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the button of one account."""
    async_add_entities([OrangeUpdateNow(entry.runtime_data, UPDATE_NOW)])


class OrangeUpdateNow(OrangeEntity, ButtonEntity):
    """Read the usage from Orange now."""

    @property
    def available(self) -> bool:
        """Return True, because the button is most useful after a failed update."""
        return True

    async def async_press(self) -> None:
        """Update, or show why that is not possible."""
        await self.coordinator.async_update_now()
