"""Shared fixtures."""

from __future__ import annotations

from unittest.mock import patch

from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.orange_home_internet.const import DOMAIN

from .fake_orange import (
    LINE_ID,
    PASSWORD,
    USERNAME,
    FakeOrange,
    local_session,
    start_server,
)


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations):
    """Let Home Assistant load the integration."""


@pytest.fixture
def fake() -> FakeOrange:
    """Return the state of the fake site."""
    return FakeOrange()


@pytest.fixture
async def new_session(socket_enabled, fake, tmp_path):
    """Return a function that opens a session to the fake site."""
    server = await start_server(fake, tmp_path)
    sessions = []

    def create(*args, **kwargs):
        sessions.append(local_session(server))
        return sessions[-1]

    with patch(
        "custom_components.orange_home_internet.coordinator.async_create_clientsession",
        create,
    ):
        yield create
    for session in sessions:
        await session.close()
    await server.close()


@pytest.fixture
def entry(hass, new_session) -> MockConfigEntry:
    """Return an account that has been added to Home Assistant."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=LINE_ID,
        data={CONF_USERNAME: USERNAME, CONF_PASSWORD: PASSWORD},
    )
    entry.add_to_hass(hass)
    return entry
