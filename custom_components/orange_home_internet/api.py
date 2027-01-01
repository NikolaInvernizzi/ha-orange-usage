"""Client for the Orange Belgium customer zone.

Nothing in this module logs a password, cookie, token, customer number or query
string. Log lines contain hosts, paths, status codes and field names only.
"""

from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
import json
import logging
import re
import time
from typing import Any, Protocol
from urllib.parse import parse_qsl

from aiohttp import ClientError, ClientResponse, ClientSession, ClientTimeout
from yarl import URL

_LOGGER = logging.getLogger(__name__)

LOGIN_PAGE_URL = "https://www.orange.be/nl/e-services/login"
LOGIN_URL = "https://sso.orange.be/auth/sm/login.fcc"
LOGIN_TARGET = "https://sso.orange.be/nl/overview"
OVERVIEW_URL = "https://e-services.orange.be/nl/overview"
SUBSCRIPTIONS_URL = "https://myapi.orange.be/customer/customer-subscriptions/v1/"
USAGE_URL = "https://api.orange.be/api/obe/customer-usage/v1/usage"
MODEM_URL = "https://api.orange.be/api/bff/b2c-selfcare/v1/getModemVersion"
CUSTOMER_URL = (
    "https://api.orange.be/api/bff/customer-details/v1/b2c-selfcare/customer-details"
)
CHANNEL_ID = "CH21"

SESSION_COOKIE = "SMSESSION"
TOKEN_COOKIE = "ng-auth"  # noqa: S105 - the name of a cookie, not a secret

TIMEOUT = ClientTimeout(total=30)
# Renew a little early, so a token does not expire between two requests.
TOKEN_MARGIN = timedelta(minutes=1)

# Orange's own site uses the first name of each. The rest are fallbacks.
CUSTOMER_ID_FIELDS = ("bscsid", "customerid", "custid", "custcode")
MSISDN_FIELDS = ("pmsisdn", "msisdn")

_KEY_PATTERN = re.compile(
    r"""["']?(?:apigeeKey|apiKey)["']?\s*[:=]\s*["']([A-Za-z0-9]{16,})["']"""
)
_MSISDN_PATTERN = re.compile(r"""["']?msisdnCustomer["']?\s*[:=]\s*["'](\d{6,})["']""")
_KNOWN_USAGE_FIELDS = {
    "Result",
    "ErrorDescription",
    "FCLIId",
    "BillCycleStartDate",
    "BillCycleStopDate",
    "Usage",
    "PeakUsage",
    "OffPeakUsage",
    "BBUsageUpdateDate",
}


class OrangeError(Exception):
    """Base class for all errors of this client."""


class OrangeConnectionError(OrangeError):
    """Orange could not be reached or answered with a server error."""


class OrangeResponseError(OrangeError):
    """Orange answered with something this client does not understand."""


class OrangeAuthError(OrangeError):
    """Orange refused the username or password."""


class OrangeBlockedError(OrangeError):
    """Bot protection refused the request. This is never worked around."""


class OrangeNoInternetError(OrangeError):
    """The account has no home internet subscription."""


class _Unauthorized(OrangeError):
    """A data service refused the token."""


@dataclass(frozen=True, slots=True)
class OrangeData:
    """Everything read in one update."""

    line_id: str
    used: float | None
    used_peak: float | None
    used_off_peak: float | None
    period_start: datetime | None
    period_end: datetime | None
    orange_updated: datetime | None
    plan: str | None = None
    offer_id: str | None = None
    product_codes: dict[str, str] = field(default_factory=dict)
    price: float | None = None
    modem: str | None = None
    customer_number: str | None = None
    easy_switch_id: str | None = None
    fcl_id: str | None = None


class LoginGuard(Protocol):
    """Decide whether the client may log in with the password."""

    async def async_check(self) -> None:
        """Raise when logging in is not allowed now. Runs before any request."""

    async def async_count(self) -> None:
        """Register a login. Runs right before the password is sent."""


class _LoginForm(HTMLParser):
    """Collect the hidden fields of the form that posts to login.fcc."""

    def __init__(self) -> None:
        super().__init__()
        self._inside = False
        self.fields: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "form":
            self._inside = "login.fcc" in (values.get("action") or "")
        elif self._inside and tag == "input" and values.get("type") == "hidden":
            self.fields[values.get("name") or ""] = values.get("value") or ""
            self.fields.pop("", None)

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self._inside = False


def _where(url: URL) -> str:
    """Return host and path for the log, with identifiers removed."""
    path = re.sub(r"[^/]*\d{4,}[^/]*", "<id>", url.path)
    return f"{url.host}{path}"


def _is_login_page(url: URL) -> bool:
    return url.host == "www.orange.be" and "login" in url.path


def decode_claims(token: str) -> dict[str, Any]:
    """Read the content of a JWT. The signature is Orange's business."""
    try:
        part = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (IndexError, ValueError, binascii.Error) as err:
        raise OrangeResponseError("The login token has an unknown format") from err
    if not isinstance(claims, dict):
        raise OrangeResponseError("The login token has an unknown format")
    return claims


def _token_fields(claims: dict[str, Any]) -> dict[str, str]:
    """Return the token's fields, including the encoded ones under 'params'."""
    fields: dict[str, str] = {}

    def add(value: Any, key: str = "") -> None:
        if isinstance(value, dict):
            for name, item in value.items():
                add(item, str(name))
        elif isinstance(value, list):
            for item in value:
                add(item, key)
        elif isinstance(value, str | int) and not isinstance(value, bool):
            if key.lower() == "params" and isinstance(value, str):
                add(_decode_params(value))
            elif value != "":
                fields.setdefault(key.lower(), str(value))

    add(claims)
    return fields


def _decode_params(value: str) -> dict[str, Any]:
    try:
        text = base64.b64decode(value + "=" * (-len(value) % 4)).decode()
    except ValueError, binascii.Error:
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        return dict(parse_qsl(re.sub(r"[;,|]", "&", text)))
    return data if isinstance(data, dict) else {}


def _first(fields: dict[str, str], names: tuple[str, ...]) -> str | None:
    return next((fields[name] for name in names if name in fields), None)


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except TypeError, ValueError:
        return None


def _timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    # Without an offset the moment is unknown, so do not guess.
    return parsed if parsed.tzinfo else None


def line_id_from_msisdn(msisdn: str) -> str:
    """Convert a subscription number (05...) to the id the usage service wants."""
    return "32" + msisdn[1:]


def product_codes(value: Any, path: str = "") -> dict[str, str]:
    """Return every product code (like AO005006) in an answer and where it is."""
    found: dict[str, str] = {}
    if isinstance(value, dict):
        for name, item in value.items():
            for code, place in product_codes(item, f"{path}.{name}").items():
                found.setdefault(code, place)
    elif isinstance(value, list):
        for item in value:
            for code, place in product_codes(item, f"{path}[]").items():
                found.setdefault(code, place)
    elif isinstance(value, str):
        for code in re.findall(r"(?<![A-Za-z0-9])[A-Z]{2}\d{6}(?!\d)", value):
            found.setdefault(code, path.lstrip("."))
    return found


def field_names(value: Any) -> Any:
    """Return the shape of an answer: names and types, never values."""
    if isinstance(value, dict):
        return {
            re.sub(r"\S*\d{4,}\S*", "<id>", str(name)): field_names(item)
            for name, item in value.items()
        }
    if isinstance(value, list):
        merged: dict[str, Any] = {}
        for item in value:
            shape = field_names(item)
            if not isinstance(shape, dict):
                return [shape]
            merged.update({name: item for name, item in shape.items() if item})
        return [merged] if merged else []
    return type(value).__name__


def monthly_price(subscription: dict[str, Any]) -> float | None:
    """Return the price including surcharges, as the customer zone shows it."""
    parts = [
        amount
        for item in subscription.get("priceAlteration") or []
        if isinstance(item, dict)
        and item.get("priceType") in {"base", "penalty"}
        and (amount := _number(item.get("amount"))) is not None
    ]
    if parts:
        return round(sum(parts), 2)
    return _number((subscription.get("price") or {}).get("amount"))


class OrangeClient:
    """Log in to Orange and read the home internet data."""

    def __init__(
        self,
        session: ClientSession,
        username: str,
        password: str,
        guard: LoginGuard | None = None,
    ) -> None:
        """Create a client. The session needs a cookie jar of its own."""
        self._session = session
        self._username = username
        self._password = password
        self._guard = guard
        self._token: str | None = None
        self._token_expires: datetime | None = None
        self._logged_in_at: datetime | None = None
        self._fields: dict[str, str] = {}
        self._page_msisdn: str | None = None
        self._api_keys: list[str] = []
        self._modem: str | None = None
        self._customer: dict[str, Any] | None = None
        # Names and types in the subscriptions answer, for the diagnostics.
        self.answer_shape: Any = None

    @property
    def login_details(self) -> dict[str, Any]:
        """Return facts about the login that are safe to share."""
        return {
            "logged_in_at": self._logged_in_at and self._logged_in_at.isoformat(),
            "token_expires": self._token_expires and self._token_expires.isoformat(),
            "token_field_names": sorted(self._fields),
            "has_customer_id": _first(self._fields, CUSTOMER_ID_FIELDS) is not None,
            "has_msisdn": self._msisdn is not None,
            "api_keys_found": len(self._api_keys),
        }

    @property
    def _msisdn(self) -> str | None:
        return _first(self._fields, MSISDN_FIELDS) or self._page_msisdn

    async def async_get_data(self) -> OrangeData:
        """Return the current data, logging in only when that is needed."""
        if not self._token_is_valid():
            await self._async_get_token()
        try:
            return await self._async_read()
        except _Unauthorized as err:
            _LOGGER.info("%s, renewing the token", err)
        await self._async_get_token()
        try:
            return await self._async_read()
        except _Unauthorized as err:
            _LOGGER.info("%s, also with a new token", err)
        await self._async_login()
        try:
            return await self._async_read()
        except _Unauthorized as err:
            raise OrangeResponseError(f"{err}, even after a new login") from err

    # Login

    def _token_is_valid(self) -> bool:
        return self._token is not None and (
            self._token_expires is None
            or datetime.now(UTC) < self._token_expires - TOKEN_MARGIN
        )

    async def _async_get_token(self) -> None:
        """Get a token from the running login, or log in again."""
        had_token = self._token is not None
        self._token = None
        if self._logged_in_at is not None:
            if had_token:
                _LOGGER.info("The Orange token is no longer usable")
            url, text = await self._async_page("GET", OVERVIEW_URL)
            if not _is_login_page(url) and self._store_token(text):
                _LOGGER.info("Got a new Orange token without the password")
                return
            age = datetime.now(UTC) - self._logged_in_at
            _LOGGER.info(
                "The Orange login has expired, %d minutes after logging in",
                age.total_seconds() // 60,
            )
            self._logged_in_at = None
        await self._async_login()

    async def _async_login(self) -> None:
        if self._guard:
            await self._guard.async_check()
        self._token = None
        self._logged_in_at = None
        self._session.cookie_jar.clear()
        _LOGGER.info("Logging in to Orange with username and password")
        _, page = await self._async_page("GET", LOGIN_PAGE_URL)
        form = _LoginForm()
        form.feed(page)
        data = {
            "smauthreason": "/",
            "smretries": "0",
            "lang": "nl",
            **form.fields,
            "target": LOGIN_TARGET,
            "USER": self._username,
            "PASSWORD": self._password,
        }
        if self._guard:
            await self._guard.async_count()
        url, text = await self._async_page("POST", LOGIN_URL, data=data)
        if _is_login_page(url) or not self._has_session():
            _LOGGER.warning("Orange refused the login and returned to %s", _where(url))
            raise OrangeAuthError("Orange refused the username or password")
        self._logged_in_at = datetime.now(UTC)
        if url.host != URL(OVERVIEW_URL).host:
            url, text = await self._async_page("GET", OVERVIEW_URL)
        if not self._store_token(text):
            raise OrangeResponseError("Orange accepted the login but gave no token")
        _LOGGER.info("Logged in to Orange")

    def _cookie(self, name: str) -> str | None:
        return next(
            (cookie.value for cookie in self._session.cookie_jar if cookie.key == name),
            None,
        )

    def _has_session(self) -> bool:
        value = self._cookie(SESSION_COOKIE)
        return bool(value) and value.upper() != "LOGGEDOFF"

    def _store_token(self, page: str) -> bool:
        """Take the token from the cookies, and the public keys from the page."""
        token = self._cookie(TOKEN_COOKIE)
        if not token:
            _LOGGER.info("Orange set no %s cookie", TOKEN_COOKIE)
            return False
        claims = decode_claims(token)
        expires = _number(claims.get("exp"))
        self._token_expires = datetime.fromtimestamp(expires, UTC) if expires else None
        self._token = token
        if not self._token_is_valid():
            _LOGGER.info("Orange returned a token that has already expired")
            self._token = None
            return False
        self._fields = _token_fields(claims)
        if keys := list(dict.fromkeys(_KEY_PATTERN.findall(page))):
            self._api_keys = keys
        if match := _MSISDN_PATTERN.search(page):
            self._page_msisdn = match.group(1)
        _LOGGER.debug(
            "Token fields: %s; expires: %s; keys on page: %d",
            sorted(self._fields),
            self._token_expires,
            len(self._api_keys),
        )
        return True

    # Data

    async def _async_read(self) -> OrangeData:
        subscription = await self._async_subscription()
        msisdn = str(subscription["msisdn"]).split("+")[0]
        line_id = line_id_from_msisdn(msisdn)
        usage = await self._async_usage(line_id)
        offer_id = subscription.get("offerId")
        await self._async_read_extras(msisdn, offer_id)
        customer = self._customer or {}
        plan = subscription.get("planName")
        return OrangeData(
            line_id=line_id,
            used=_number(usage.get("Usage")),
            used_peak=_number(usage.get("PeakUsage")),
            used_off_peak=_number(usage.get("OffPeakUsage")),
            period_start=_timestamp(usage.get("BillCycleStartDate")),
            period_end=_timestamp(usage.get("BillCycleStopDate")),
            orange_updated=_timestamp(usage.get("BBUsageUpdateDate")),
            plan=plan.split("+")[0] if isinstance(plan, str) else None,
            offer_id=offer_id,
            product_codes=product_codes(subscription),
            price=monthly_price(subscription),
            modem=self._modem,
            customer_number=customer.get("customerAccountId"),
            easy_switch_id=customer.get("switchId"),
            fcl_id=customer.get("logicalResoureId"),
        )

    async def _async_subscription(self) -> dict[str, Any]:
        headers = self._id_headers()
        try:
            answer = await self._async_json("GET", SUBSCRIPTIONS_URL, headers)
        except OrangeResponseError:
            _LOGGER.warning(
                "The subscriptions request had the headers %s. Fields in the token: %s",
                sorted(headers),
                sorted(self._fields),
            )
            raise
        self.answer_shape = field_names(answer)
        subscriptions = answer.get("subscriptions")
        if not isinstance(subscriptions, list):
            raise OrangeResponseError("Orange returned no list of subscriptions")
        for item in subscriptions:
            if "internet" in str(item.get("category")).lower() and item.get("msisdn"):
                return item
        _LOGGER.warning(
            "No home internet among %d subscriptions, categories: %s",
            len(subscriptions),
            sorted({str(item.get("category")) for item in subscriptions}),
        )
        raise OrangeNoInternetError("This account has no home internet subscription")

    async def _async_usage(self, line_id: str) -> dict[str, Any]:
        answer = await self._async_keyed_json(
            "POST", USAGE_URL, body={"UsageRequest": {"FCLIId": line_id}}
        )
        usage = answer.get("UsageResponse")
        if not isinstance(usage, dict) or usage.get("Result") != "OK":
            raise OrangeResponseError("Orange returned no usage")
        if _number(usage.get("Usage")) is None:
            raise OrangeResponseError("Orange returned usage without a number")
        if extra := sorted(set(usage) - _KNOWN_USAGE_FIELDS):
            _LOGGER.info("Orange returned usage fields not seen before: %s", extra)
        return usage

    async def _async_read_extras(self, msisdn: str, offer_id: str | None) -> None:
        """Read modem and customer numbers once. Usage must not depend on them."""
        params = {"channelId": CHANNEL_ID}
        headers = {**self._id_headers(), "x-req-msisdn": msisdn}
        if self._modem is None and offer_id:
            try:
                answer = await self._async_keyed_json(
                    "POST", MODEM_URL, headers, params, {"co": offer_id}
                )
                self._modem = _modem_name(answer)
            except OrangeBlockedError:
                raise
            except OrangeError as err:
                _LOGGER.info("Could not read the modem: %s", err)
        if self._customer is None:
            try:
                self._customer = await self._async_keyed_json(
                    "GET", CUSTOMER_URL, headers, params
                )
            except OrangeBlockedError:
                raise
            except OrangeError as err:
                _LOGGER.info("Could not read the customer numbers: %s", err)

    def _id_headers(self) -> dict[str, str]:
        headers = {"timestamp": str(int(time.time() * 1000))}
        if msisdn := self._msisdn:
            headers["x-req-msisdn"] = msisdn
        if customer_id := _first(self._fields, CUSTOMER_ID_FIELDS):
            headers["x-customer-id"] = customer_id
        return headers

    async def _async_keyed_json(
        self,
        method: str,
        url: str,
        headers: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Call a service that also wants one of the public keys from the page."""
        if not self._api_keys:
            raise OrangeResponseError("The Orange page contains no service key")
        for position, key in enumerate(self._api_keys):
            try:
                return await self._async_json(
                    method, url, {**(headers or {}), "x-api-key": key}, params, body
                )
            except _Unauthorized:
                if position == len(self._api_keys) - 1:
                    raise
        raise AssertionError("unreachable")

    # HTTP

    async def _async_page(
        self, method: str, url: str, data: dict[str, str] | None = None
    ) -> tuple[URL, str]:
        """Load a page, following redirects, and return its address and text."""
        try:
            async with self._session.request(
                method, url, data=data, timeout=TIMEOUT
            ) as response:
                text = await response.text()
                for step in (*response.history, response):
                    _LOGGER.debug(
                        "%s %s -> %s", step.method, _where(step.url), step.status
                    )
                self._raise_for_status(response, text)
                return response.url, text
        except (ClientError, TimeoutError) as err:
            raise OrangeConnectionError(_reason(err, url)) from err

    async def _async_json(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        params: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {self._token}",
            **headers,
        }
        try:
            async with self._session.request(
                method,
                url,
                headers=headers,
                params=params,
                json=body,
                timeout=TIMEOUT,
                allow_redirects=False,
            ) as response:
                text = await response.text()
                _LOGGER.debug("%s %s -> %s", method, _where(URL(url)), response.status)
                self._raise_for_status(response, text, data_service=True)
        except (ClientError, TimeoutError) as err:
            raise OrangeConnectionError(_reason(err, url)) from err
        try:
            answer = json.loads(text)
        except ValueError as err:
            raise OrangeResponseError(
                f"{_where(URL(url))} did not return JSON"
            ) from err
        if not isinstance(answer, dict):
            raise OrangeResponseError(f"{_where(URL(url))} returned unexpected JSON")
        return answer

    @staticmethod
    def _raise_for_status(
        response: ClientResponse, text: str, *, data_service: bool = False
    ) -> None:
        where = _where(response.url)
        # Normal pages load a script from Imperva too, so its name alone means
        # nothing. A refusal is a tiny page, or one that names an incident.
        incident = "Incapsula incident" in text or (
            "_Incapsula_Resource" in text and len(text) < 5000
        )
        if incident or (response.status in {403, 429} and not data_service):
            raise OrangeBlockedError(
                f"Bot protection refused {where} (HTTP {response.status}; "
                f"{_refusal_facts(response, text, incident)})"
            )
        if response.status == 429:
            raise OrangeConnectionError(f"{where} says there are too many requests")
        if data_service and response.status in {401, 403}:
            raise _Unauthorized(f"{where} refused access (HTTP {response.status})")
        if data_service and 400 <= response.status < 500:
            raise OrangeResponseError(
                f"{where} rejected the request (HTTP {response.status}): "
                f"{_error_text(text)}"
            )
        if response.status != 200:
            raise OrangeConnectionError(f"{where} returned HTTP {response.status}")


def _refusal_facts(response: ClientResponse, text: str, incident: bool) -> str:
    """Describe a refusal, because Orange itself can also answer with HTTP 403."""
    match = re.search(r"<title[^>]*>([^<]*)", text, re.IGNORECASE)
    # Numbers could identify the account or the address.
    title = re.sub(r"\S*\d\S*|\S*@\S*", "<id>", match.group(1)) if match else ""
    title = " ".join(title.split())[:80] or "none"
    return (
        f"page of the bot protection: {'yes' if incident else 'not recognised'}, "
        f"title: {title}, type: {response.content_type}, {len(text)} characters"
    )


def _modem_name(answer: dict[str, Any]) -> str | None:
    for item in answer.get("equipments") or []:
        name = " ".join(str(item[key]) for key in ("name", "version") if item.get(key))
        if name:
            return name
    return None


def _error_text(text: str) -> str:
    """Return Orange's explanation of an error, without anything private."""
    found: list[str] = []

    def collect(value: Any, key: str = "") -> None:
        if isinstance(value, dict):
            for name, item in value.items():
                collect(item, str(name))
        elif isinstance(value, list):
            for item in value:
                collect(item, key)
        elif re.search("code|message|descr|reason|title|fault", key, re.IGNORECASE):
            found.append(f"{key}={value}")

    try:
        collect(json.loads(text))
    except ValueError:
        return "no explanation"
    # Numbers, addresses and long strings can identify someone.
    clean = re.sub(r"\S*@\S*|\S*\d{5,}\S*|\S{40,}", "<removed>", ", ".join(found))
    return clean[:300] or "no explanation"


def _reason(err: Exception, url: str) -> str:
    """Describe a network error without its text, which can hold an address."""
    return f"Could not reach {_where(URL(url))} ({type(err).__name__})"
