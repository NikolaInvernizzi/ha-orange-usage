"""Tests for the Orange client."""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.orange_home_internet.api import (
    OrangeAuthError,
    OrangeBlockedError,
    OrangeClient,
    OrangeConnectionError,
    OrangeNoInternetError,
    OrangeResponseError,
    _refusal_facts,
    monthly_price,
)

from .fake_orange import (
    CUSTOMER_ID,
    KEY,
    LINE_ID,
    MSISDN,
    PASSWORD,
    USERNAME,
)

LOGIN = "POST sso.orange.be/auth/sm/login.fcc"
OVERVIEW = "GET e-services.orange.be/nl/overview"
USAGE = "api.orange.be/api/obe/customer-usage/v1/usage"
MODEM = "api.orange.be/api/bff/b2c-selfcare/v1/getModemVersion"


@pytest.fixture
async def client(new_session) -> OrangeClient:
    """Return a client for the fake site."""
    return OrangeClient(new_session(), USERNAME, PASSWORD)


async def test_reads_everything(client, fake) -> None:
    """The exact number arrives, together with the rest."""
    data = await client.async_get_data()
    assert (data.used, data.used_peak, data.used_off_peak) == (551.25, 273.09, 278.15)
    assert data.period_start.isoformat() == "2026-11-25T00:00:00+01:00"
    assert data.period_end.isoformat() == "2026-12-24T23:59:59+01:00"
    assert data.orange_updated.isoformat() == "2026-12-23T17:30:52+01:00"
    assert (data.plan, data.offer_id, data.price) == ("Livebox Up", "CO000501", 62)
    assert data.product_codes == {
        "CO000501": "offerId",
        "AO005006": "bOffer[].priceAlterationData[].id",
    }
    assert (data.modem, data.line_id) == ("Modem 3", LINE_ID)
    assert (data.customer_number, data.fcl_id) == (CUSTOMER_ID, MSISDN)
    assert fake.last_form == {
        "target": "https://sso.orange.be/nl/overview",
        "smauthreason": "/",
        "smretries": "0",
        "lang": "nl",
        "USER": USERNAME,
        "PASSWORD": PASSWORD,
    }


async def test_does_not_pretend_to_be_a_browser(client, fake) -> None:
    """Bot protection must be able to see what this is."""
    await client.async_get_data()
    assert not any("Mozilla" in agent for agent in fake.user_agents)


async def test_reuses_the_token(client, fake) -> None:
    """A second update needs no login and no new token."""
    await client.async_get_data()
    await client.async_get_data()
    assert (fake.calls[LOGIN], fake.calls[OVERVIEW]) == (1, 1)


async def test_renews_an_expired_token_without_password(client, fake) -> None:
    """The running login gives a new token."""
    await client.async_get_data()
    client._token_expires = client._token_expires.replace(year=2020)
    await client.async_get_data()
    assert (fake.calls[LOGIN], fake.calls[OVERVIEW]) == (1, 2)


async def test_renews_a_token_that_orange_refuses(client, fake) -> None:
    """A token can stop working before its expiry."""
    await client.async_get_data()
    fake.tokens.clear()
    await client.async_get_data()
    assert (fake.calls[LOGIN], fake.calls[OVERVIEW]) == (1, 2)


async def test_logs_in_again_when_the_login_expired(client, fake, caplog) -> None:
    """The log says how long the login lasted."""
    caplog.set_level(logging.INFO)
    await client.async_get_data()
    fake.tokens.clear()
    fake.session_valid = False
    await client.async_get_data()
    assert fake.calls[LOGIN] == 2
    assert "The Orange login has expired, 0 minutes after logging in" in caplog.text


async def test_stops_when_orange_keeps_refusing(client, fake) -> None:
    """There is one extra login at most per update."""
    await client.async_get_data()
    fake.reject_tokens = True
    with pytest.raises(OrangeResponseError):
        await client.async_get_data()
    assert fake.calls[LOGIN] == 2


async def test_wrong_password(client, fake) -> None:
    """A refused password is tried once."""
    fake.password = "changed"
    with pytest.raises(OrangeAuthError):
        await client.async_get_data()
    assert fake.calls[LOGIN] == 1


@pytest.mark.parametrize("where", ["e-services/login", "login.fcc", "customer-usage"])
async def test_bot_protection(client, fake, where) -> None:
    """A block is recognised at every step and is not a wrong password."""
    fake.block = where
    with pytest.raises(OrangeBlockedError):
        await client.async_get_data()
    assert fake.calls[LOGIN] <= 1


async def test_refusal_says_what_orange_returned(client, fake) -> None:
    """The log shows whether the page really came from the bot protection."""
    fake.block = "login.fcc"
    with pytest.raises(OrangeBlockedError, match="bot protection: yes"):
        await client.async_get_data()
    fake.block = None
    fake.status["sso.orange.be/auth/sm/login.fcc"] = 403
    with pytest.raises(OrangeBlockedError, match="HTTP 403.*not recognised"):
        await client.async_get_data()


async def test_refusal_title_has_no_identifiers() -> None:
    """Numbers and addresses in a title stay out of the log."""
    response = Mock(content_type="text/html")
    page = "<title>Denied 203.0.113.7 for\n me@example.com</title>"
    facts = _refusal_facts(response, page, False)
    assert "title: Denied <id> for <id>," in facts


async def test_server_error(client, fake) -> None:
    """A server error is a temporary problem."""
    fake.status[USAGE] = 503
    with pytest.raises(OrangeConnectionError, match="HTTP 503"):
        await client.async_get_data()


async def test_modem_problem_does_not_hide_usage(client, fake) -> None:
    """Usage works without the extra information."""
    fake.status[MODEM] = 500
    data = await client.async_get_data()
    assert (data.used, data.modem) == (551.25, None)


async def test_unexpected_answers(client, fake) -> None:
    """Missing usage is an error, not zero."""
    fake.usage["Usage"] = None
    with pytest.raises(OrangeResponseError):
        await client.async_get_data()
    fake.usage["Result"] = "NOK"
    with pytest.raises(OrangeResponseError):
        await client.async_get_data()


async def test_no_internet(client, fake) -> None:
    """An account with only a mobile subscription is recognised."""
    fake.subscriptions.pop()
    with pytest.raises(OrangeNoInternetError):
        await client.async_get_data()


async def test_guard_runs_around_the_login(new_session, fake) -> None:
    """The guard can stop a login before any request."""
    guard = AsyncMock()
    client = OrangeClient(new_session(), USERNAME, PASSWORD, guard)
    fake.status["www.orange.be/nl/e-services/login"] = 503
    with pytest.raises(OrangeConnectionError):
        await client.async_get_data()
    guard.async_count.assert_not_called()
    fake.status.clear()
    fake.calls.clear()
    guard.async_check.side_effect = OrangeResponseError("limit")
    with pytest.raises(OrangeResponseError, match="limit"):
        await client.async_get_data()
    assert not fake.calls


async def test_log_has_no_private_data(client, fake, caplog) -> None:
    """Even the most detailed log contains no login or identifier."""
    caplog.set_level(logging.DEBUG, "custom_components")
    await client.async_get_data()
    fake.tokens.clear()
    fake.session_valid = False
    await client.async_get_data()
    messages = [
        record.getMessage()
        for record in caplog.records
        if record.name.startswith("custom_components.orange")
    ]
    text = "\n".join(messages)
    assert "Logged in to Orange" in text
    private = (USERNAME, PASSWORD, KEY, MSISDN, LINE_ID, CUSTOMER_ID, "a+b/c==")
    for secret in (*private, *fake.tokens):
        assert secret not in text


async def test_rejected_request_says_why(client, fake, caplog) -> None:
    """A rejected request is not a connection problem, and the log explains it."""
    fake.service_error = {
        "error": {"code": "E12", "message": f"Header x missing for {MSISDN}"}
    }
    with pytest.raises(OrangeResponseError) as err:
        await client.async_get_data()
    assert "HTTP 400): code=E12, message=Header x missing for <removed>" in str(
        err.value
    )
    assert "x-customer-id" in caplog.text
    for private in (MSISDN, CUSTOMER_ID, USERNAME, PASSWORD):
        assert private not in caplog.text + str(err.value)


def test_price_without_alterations() -> None:
    """The plain price is used when there are no parts."""
    assert monthly_price({"price": {"amount": "62.5"}}) == 62.5
    assert monthly_price({}) is None
