"""Diagnostics without personal data."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from .coordinator import OrangeConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: OrangeConfigEntry
) -> dict[str, Any]:
    """Return facts that help to find a problem and are safe to share."""
    coordinator = entry.runtime_data
    data = coordinator.data
    logins, button_logins = await coordinator.limiter.async_recent_logins()
    return {
        "subscriptions_shape": coordinator.client.answer_shape,
        "login": coordinator.client.login_details,
        "logins_last_24_hours": logins,
        "button_logins_last_24_hours": button_logins,
        "last_update_success": coordinator.last_update_success,
        "last_error": str(coordinator.last_exception or "") or None,
        "data": {
            "used": data.used,
            "used_peak": data.used_peak,
            "used_off_peak": data.used_off_peak,
            "period_start": data.period_start and data.period_start.isoformat(),
            "period_end": data.period_end and data.period_end.isoformat(),
            "orange_updated": data.orange_updated and data.orange_updated.isoformat(),
            "plan": data.plan,
            "offer_id": data.offer_id,
            "product_codes": data.product_codes,
            "modem": data.modem,
            "has_price": data.price is not None,
            "has_customer_number": data.customer_number is not None,
        },
    }
