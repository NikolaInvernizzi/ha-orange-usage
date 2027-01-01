"""Hourly updates, and the limit on automatic logins."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timedelta
import logging
import math
from typing import Any

from aiohttp import CookieJar
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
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
    CONF_LOGIN_INTERVAL,
    CONF_PEAK_LIMIT,
    DEFAULT_LOGIN_INTERVAL,
    DEFAULT_PEAK_LIMIT,
    DOMAIN,
    LOGIN_TOLERANCE,
    LOGIN_WINDOW,
    MAX_BUTTON_LOGINS,
    UPDATE_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

type OrangeConfigEntry = ConfigEntry[OrangeCoordinator]


class LoginLimitError(OrangeError):
    """No login is allowed at this moment."""

    def __init__(self, message: str, key: str, until: float) -> None:
        """Keep what the button needs to explain this to the user."""
        super().__init__(f"{message} {_local(until)}")
        self.key = key
        self.until = _local(until)


class LoginLimiter:
    """Allow a few logins per day. The count survives a restart."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Create the limiter for one config entry."""
        # Whether to wait between logins. Off while there is nothing to show.
        self.spread = False
        # Whether the user asked for this update with the button.
        self.button = False
        # The time between automatic logins.
        self.interval = timedelta(hours=DEFAULT_LOGIN_INTERVAL)
        self._store: Store[dict[str, Any]] = Store(
            hass, 1, f"{DOMAIN}.{entry_id}.logins", private=True
        )

    async def _async_load(self) -> dict[str, Any]:
        stored = await self._store.async_load() or {}
        now = dt_util.utcnow().timestamp()
        start = now - LOGIN_WINDOW.total_seconds()
        return {
            name: [time for time in stored.get(name, []) if start < time <= now]
            for name in ("logins", "button_logins")
        } | {"blocked_until": stored.get("blocked_until", 0)}

    @property
    def max_logins(self) -> int:
        """Return how many automatic logins the interval needs per day."""
        return math.ceil(LOGIN_WINDOW / self.interval)

    async def async_recent_logins(self) -> tuple[int, int]:
        """Return how many automatic and button logins count towards the limits."""
        stored = await self._async_load()
        return len(stored["logins"]), len(stored["button_logins"])

    async def async_check_block(self) -> None:
        """Raise while waiting after a refusal by bot protection."""
        blocked_until = (await self._async_load())["blocked_until"]
        if blocked_until > dt_util.utcnow().timestamp():
            raise LoginLimitError(
                "Bot protection refused Home Assistant, next try at",
                "blocked",
                blocked_until,
            )

    async def async_check(self) -> None:
        """Raise when logging in is not allowed now."""
        await self.async_check_block()
        stored = await self._async_load()
        if not self.spread and len(stored["logins"]) >= self.max_logins:
            # Without any data there is no button yet, so use one of its logins.
            self.button = True
        if self.button:
            logins, limit, kind = stored["button_logins"], MAX_BUTTON_LOGINS, "button"
        else:
            logins, limit, kind = stored["logins"], self.max_logins, "automatic"
        now = dt_util.utcnow().timestamp() + LOGIN_TOLERANCE.total_seconds()
        if (
            len(logins) >= limit
            and (until := logins[-limit] + LOGIN_WINDOW.total_seconds()) > now
        ):
            raise LoginLimitError(
                f"Already {limit} {kind} logins in 24 hours, next one possible at",
                "login_limit",
                until,
            )
        every = [*stored["logins"], *stored["button_logins"]]
        if self.spread and not self.button and every:
            following = max(every) + self.interval.total_seconds()
            if following > now:
                raise LoginLimitError("Next login planned at", "planned", following)

    async def async_count(self) -> None:
        """Count a login. Saved first, so a restart cannot skip it."""
        stored = await self._async_load()
        name = "button_logins" if self.button else "logins"
        stored[name].append(dt_util.utcnow().timestamp())
        await self._store.async_save(stored)

    async def async_block(self) -> None:
        """Allow no login for a while, because bot protection refused one."""
        until = dt_util.utcnow() + BLOCKED_INTERVAL
        await self._store.async_save(
            await self._async_load() | {"blocked_until": until.timestamp()}
        )

    async def async_reset(self) -> None:
        """Forget everything."""
        await self._store.async_remove()


class LastData:
    """Keep the last data on disk, so a restart does not need a login."""

    _TIMES = ("period_start", "period_end", "orange_updated")

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Create the storage for one config entry."""
        self._store: Store[dict[str, Any]] = Store(
            hass, 1, f"{DOMAIN}.{entry_id}.data", private=True
        )

    async def async_load(self) -> OrangeData | None:
        """Return the last data, if there is any that this version can read."""
        if not (stored := await self._store.async_load()):
            return None
        try:
            times = {
                name: stored[name] and datetime.fromisoformat(stored[name])
                for name in self._TIMES
            }
            return OrangeData(**{**stored, **times})
        except KeyError, TypeError, ValueError:
            _LOGGER.info("The stored data has another format and is not used")
            return None

    async def async_save(self, data: OrangeData) -> None:
        """Store new data."""
        stored = asdict(data)
        for name in self._TIMES:
            stored[name] = stored[name] and stored[name].isoformat()
        await self._store.async_save(stored)

    async def async_remove(self) -> None:
        """Delete the data."""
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
        self._button_pressed = False
        self._not_allowed: LoginLimitError | None = None
        self._limit_logged = False
        self._last_data = LastData(hass, entry.entry_id)
        self.limiter = LoginLimiter(hass, entry.entry_id)
        self.client = create_client(
            hass, entry.data[CONF_USERNAME], entry.data[CONF_PASSWORD], self.limiter
        )

    @property
    def peak_limit(self) -> float:
        """Return the limit that the user chose, or 3 TB."""
        return self.config_entry.options.get(CONF_PEAK_LIMIT, DEFAULT_PEAK_LIMIT)

    @property
    def login_interval(self) -> float:
        """Return the hours between automatic logins that the user chose, or 6."""
        return self.config_entry.options.get(
            CONF_LOGIN_INTERVAL, DEFAULT_LOGIN_INTERVAL
        )

    async def async_start(self) -> None:
        """Start with the data from before the restart, or else wait for Orange."""
        if data := await self._last_data.async_load():
            self.data = data
            # A failure here is logged, and the entities show the stored data.
            await self.async_refresh()
        else:
            await self.async_config_entry_first_refresh()

    async def async_update_now(self) -> None:
        """Update because the user pressed the button, or raise the reason not to."""
        _LOGGER.info("Update requested with the button")
        try:
            # Before anything else, because a working login skips the login check.
            await self.limiter.async_check_block()
            self._button_pressed = True
            await self.async_refresh()
            if self._not_allowed:
                raise self._not_allowed
        except LoginLimitError as err:
            _LOGGER.info("Not updated with the button. %s", err)
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key=err.key,
                translation_placeholders={"time": err.until},
            ) from err
        if not self.last_update_success:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"reason": str(self.last_exception)},
            )

    async def _async_update_data(self) -> OrangeData:
        self.limiter.button, self._button_pressed = self._button_pressed, False
        self._not_allowed = None
        if self._refused:
            # Trying the same password again could lock the account.
            raise ConfigEntryAuthFailed("Waiting for a new password")
        self.limiter.spread = self.data is not None
        self.limiter.interval = timedelta(hours=self.login_interval)
        try:
            data = await self.client.async_get_data()
        except LoginLimitError as err:
            if self.data is None:
                raise UpdateFailed(str(err)) from err
            self._not_allowed = err
            # Waiting for the next planned login is normal, reaching a limit is not.
            unusual = err.key != "planned" and not self._limit_logged
            self._limit_logged = self._limit_logged or unusual
            _LOGGER.log(
                logging.WARNING if unusual else logging.DEBUG,
                "Keeping the last values. %s",
                err,
            )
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
        self._limit_logged = False
        await self._last_data.async_save(data)
        return data
