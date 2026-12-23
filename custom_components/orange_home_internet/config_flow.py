"""Set up Orange Belgium Home Internet in the user interface."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
import voluptuous as vol

from .api import (
    OrangeAuthError,
    OrangeBlockedError,
    OrangeConnectionError,
    OrangeData,
    OrangeError,
    OrangeNoInternetError,
)
from .const import DOMAIN
from .coordinator import LoginLimiter, create_client

_LOGGER = logging.getLogger(__name__)

_USERNAME = TextSelector(TextSelectorConfig(autocomplete="username"))
_PASSWORD = TextSelector(
    TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password")
)


class OrangeConfigFlow(ConfigFlow, domain=DOMAIN):
    """Ask for the login and test it."""

    VERSION = 1

    async def _async_try(
        self, username: str, password: str
    ) -> tuple[OrangeData | None, dict[str, str]]:
        try:
            data = await create_client(self.hass, username, password).async_get_data()
        except OrangeAuthError:
            error = "invalid_auth"
        except OrangeBlockedError as err:
            _LOGGER.warning("%s", err)
            error = "blocked"
        except OrangeConnectionError as err:
            _LOGGER.warning("%s", err)
            error = "cannot_connect"
        except OrangeNoInternetError:
            error = "no_internet"
        except OrangeError as err:
            _LOGGER.error("%s", err)
            error = "unexpected_answer"
        else:
            return data, {}
        return None, {"base": error}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the first setup."""
        errors: dict[str, str] = {}
        if user_input is not None:
            data, errors = await self._async_try(
                user_input[CONF_USERNAME], user_input[CONF_PASSWORD]
            )
            if data:
                await self.async_set_unique_id(data.line_id)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title="Orange home internet", data=user_input
                )
        schema = vol.Schema(
            {
                vol.Required(CONF_USERNAME): _USERNAME,
                vol.Required(CONF_PASSWORD): _PASSWORD,
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                schema, {CONF_USERNAME: (user_input or {}).get(CONF_USERNAME)}
            ),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Orange refused the stored password."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new password."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data, errors = await self._async_try(
                entry.data[CONF_USERNAME], user_input[CONF_PASSWORD]
            )
            if data:
                await self.async_set_unique_id(data.line_id)
                self._abort_if_unique_id_mismatch(reason="wrong_account")
                await LoginLimiter(self.hass, entry.entry_id).async_reset()
                return self.async_update_reload_and_abort(
                    entry, data_updates=user_input
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): _PASSWORD}),
            description_placeholders={"username": entry.data[CONF_USERNAME]},
            errors=errors,
        )
