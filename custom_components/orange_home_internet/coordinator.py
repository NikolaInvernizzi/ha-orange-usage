"""Hourly updates, and the limit on automatic logins."""

from __future__ import annotations

import logging
from typing import Any

from aiohttp import CookieJar
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    OrangeAuthError,
    OrangeBlockedError,
    OrangeClient,
    OrangeData,
    OrangeError,
)
from .const import (
    BLOCKED_INTERVAL,
    CONF_PEAK_LIMIT,
    DEFAULT_PEAK_LIMIT,
    DOMAIN,
    LOGIN_SPACING,
    LOGIN_WINDOW,
    MAX_LOGINS,
    UPDATE_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

type OrangeConfigEntry = ConfigEntry[OrangeCoordinator]


class LoginLimitError(OrangeError):
    """No automatic login is allowed at this moment."""


class LoginLimiter:
    """Allow a few logins per day. The count survives a restart."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Create the limiter for one config entry."""
        # Whether to wait between logins. Off while there is nothing to show.
        self.spread = False
        self._store: Store[dict[str, Any]] = Store(
            hass, 1, f"{DOMAIN}.{entry_id}.logins", private=True
        )

    async def _async_load(self) -> tuple[list[float], float]:
        stored = await self._store.async_load() or {}
        now = dt_util.utcnow().timestamp()
        start = now - LOGIN_WINDOW.total_seconds()
        logins = [time for time in stored.get("logins", []) if start < time <= now]
        return logins, stored.get("blocked_until", 0)

    async def async_recent_logins(self) -> int:
        """Return how many logins count towards the limit."""
        return len((await self._async_load())[0])

    async def async_check(self) -> None:
        """Raise when logging in is not allowed now."""
        logins, blocked_until = await self._async_load()
        if blocked_until > dt_util.utcnow().timestamp():
            raise LoginLimitError(
                "Bot protection refused Home Assistant, next try at "
                + _local(blocked_until)
            )
        if len(logins) >= MAX_LOGINS:
            raise LoginLimitError(
                f"Already logged in {MAX_LOGINS} times in 24 hours, next login "
                f"possible at {_local(logins[0] + LOGIN_WINDOW.total_seconds())}"
            )
        if self.spread and logins:
            following = logins[-1] + LOGIN_SPACING.total_seconds()
            if following > dt_util.utcnow().timestamp():
                raise LoginLimitError(f"Next login planned at {_local(following)}")

    async def async_count(self) -> None:
        """Count a login. Saved first, so a restart cannot skip it."""
        logins, blocked_until = await self._async_load()
        await self._store.async_save(
            {
                "logins": [*logins, dt_util.utcnow().timestamp()],
                "blocked_until": blocked_until,
            }
        )

    async def async_block(self) -> None:
        """Allow no login for a while, because bot protection refused one."""
        logins, _ = await self._async_load()
        until = dt_util.utcnow() + BLOCKED_INTERVAL
        await self._store.async_save(
            {"logins": logins, "blocked_until": until.timestamp()}
        )

    async def async_reset(self) -> None:
        """Forget everything."""
        await self._store.async_remove()


def _local(timestamp: float) -> str:
    return f"{dt_util.as_local(dt_util.utc_from_timestamp(timestamp)):%d/%m %H:%M}"


def create_client(
    hass: HomeAssistant,
    username: str,
    password: str,
    limiter: LoginLimiter | None = None,
) -> OrangeClient:
    """Create a client with cookies of its own."""
    # Orange's cookies break when aiohttp adds quotes to their values.
    session = async_create_clientsession(hass, cookie_jar=CookieJar(quote_cookie=False))
    return OrangeClient(session, username, password, limiter)


class OrangeCoordinator(DataUpdateCoordinator[OrangeData]):
    """Read all data every hour while a login works, else keep the last data."""

    config_entry: OrangeConfigEntry

    def __init__(self, hass: HomeAssistant, entry: OrangeConfigEntry) -> None:
        """Create the coordinator for one config entry."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="Orange home internet",
            update_interval=UPDATE_INTERVAL,
        )
        self._refused = False
        self.limiter = LoginLimiter(hass, entry.entry_id)
        self.client = create_client(
            hass, entry.data[CONF_USERNAME], entry.data[CONF_PASSWORD], self.limiter
        )

    @property
    def peak_limit(self) -> float:
        """Return the limit that the user chose, or 3 TB."""
        return self.config_entry.options.get(CONF_PEAK_LIMIT, DEFAULT_PEAK_LIMIT)

    async def _async_update_data(self) -> OrangeData:
        if self._refused:
            # Trying the same password again could lock the account.
            raise ConfigEntryAuthFailed("Waiting for a new password")
        self.limiter.spread = self.data is not None
        try:
            return await self.client.async_get_data()
        except LoginLimitError as err:
            if self.data is None:
                raise UpdateFailed(str(err)) from err
            _LOGGER.debug("Keeping the last values. %s", err)
            return self.data
        except OrangeAuthError as err:
            self._refused = True
            raise ConfigEntryAuthFailed(str(err)) from err
        except OrangeBlockedError as err:
            await self.limiter.async_block()
            raise UpdateFailed(
                f"{err}. Trying again in 12 hours",
                retry_after=BLOCKED_INTERVAL.total_seconds(),
            ) from err
        except OrangeError as err:
            raise UpdateFailed(str(err)) from err
