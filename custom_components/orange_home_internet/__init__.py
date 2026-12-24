"""Orange Belgium Home Internet."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import LastData, LoginLimiter, OrangeConfigEntry, OrangeCoordinator

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SENSOR,
]


async def async_setup_entry(hass: HomeAssistant, entry: OrangeConfigEntry) -> bool:
    """Set up one Orange account."""
    coordinator = OrangeCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_options_changed))
    return True


async def _async_options_changed(hass: HomeAssistant, entry: OrangeConfigEntry) -> None:
    """Show a new limit at once. A reload would cost a login."""
    entry.runtime_data.async_update_listeners()


async def async_unload_entry(hass: HomeAssistant, entry: OrangeConfigEntry) -> bool:
    """Unload one Orange account."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: OrangeConfigEntry) -> None:
    """Delete the login count and the last data together with the account."""
    await LastData(hass, entry.entry_id).async_remove()
    await LoginLimiter(hass, entry.entry_id).async_reset()
