"""Orange Belgium Home Internet."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import LoginLimiter, OrangeConfigEntry, OrangeCoordinator

PLATFORMS = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: OrangeConfigEntry) -> bool:
    """Set up one Orange account."""
    coordinator = OrangeCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: OrangeConfigEntry) -> bool:
    """Unload one Orange account."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: OrangeConfigEntry) -> None:
    """Delete the login count together with the account."""
    await LoginLimiter(hass, entry.entry_id).async_reset()
