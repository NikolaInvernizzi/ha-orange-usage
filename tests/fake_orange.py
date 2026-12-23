"""A local server that behaves like the Orange customer zone.

It answers for every orange.be host over TLS, so redirects, cookies and hosts
work as they do on the real site. All account data in it is made up.
"""

from __future__ import annotations

import base64
from collections import Counter
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
import json
import socket
import ssl
import time

from aiohttp import ClientSession, CookieJar, TCPConnector, web
from aiohttp.abc import AbstractResolver
from aiohttp.test_utils import TestServer
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

USERNAME = "person@example.com"
PASSWORD = "correct horse/+&"
MSISDN = "05000001"
LINE_ID = "325000001"
CUSTOMER_ID = "1.99999999"
OTHER_KEY = "OtherKey0123456789abcdef"
KEY = "ServiceKey0123456789abcdef"

LOGIN_PAGE = """
<form action="/search"><input type="hidden" name="q" value="x"></form>
<form method="post" action="https://sso.orange.be/auth/sm/login.fcc">
<input type="hidden" name="target" value="https://sso.orange.be/nl/home">
<input type="hidden" name="smauthreason" value="/">
<input type="hidden" name="smretries" value="0">
<input type="hidden" name="lang" value="nl">
<input name="USER"><input type="password" name="PASSWORD"></form>
"""
BLOCK_PAGE = (
    '<iframe src="/_Incapsula_Resource?x=1">Request unsuccessful. '
    "Incapsula incident ID: 1-2</iframe>"
)


def _part(data: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")


class FakeOrange:
    """State and handlers of the fake site."""

    def __init__(self) -> None:
        """Start with an account that works."""
        self.calls: Counter[str] = Counter()
        self.password = PASSWORD
        self.token_seconds = 3600
        self.session_valid = True
        self.reject_tokens = False
        self.block: str | None = None
        self.service_error: dict | None = None
        self.status: dict[str, int] = {}
        self.tokens: set[str] = set()
        self.last_form: dict[str, str] = {}
        self.user_agents: set[str] = set()
        self.subscriptions = [
            {"msisdn": "0470000000", "category": "mobile", "planName": "Mobile"},
            {
                "msisdn": MSISDN,
                "category": "internet",
                "offerId": "CO000501",
                "bOffer": [
                    {"id": "BO1"},
                    {"priceAlterationData": [{"id": "X1"}, {"id": "AO005006"}]},
                ],
                "planName": "Livebox Up",
                "price": {"amount": 4},
                "priceAlteration": [
                    {"priceType": "penalty", "amount": 4},
                    {"priceType": "base", "amount": 58},
                ],
            },
        ]
        self.usage = {
            "Result": "OK",
            "ErrorDescription": "None",
            "FCLIId": int(LINE_ID),
            "BillCycleStartDate": "2026-11-25T00:00:00.000+01:00",
            "BillCycleStopDate": "2026-12-24T23:59:59.000+01:00",
            "Usage": 551.25,
            "PeakUsage": 273.09,
            "OffPeakUsage": 278.15,
            "BBUsageUpdateDate": "2026-12-23T17:30:52.000+01:00",
        }

    async def handle(self, request: web.Request) -> web.Response:
        """Answer one request."""
        where = f"{request.host}{request.path}"
        self.calls[f"{request.method} {where}"] += 1
        self.user_agents.add(request.headers.get("User-Agent", ""))
        if self.block and self.block in where:
            return web.Response(text=BLOCK_PAGE, content_type="text/html", status=200)
        if where in self.status:
            return web.Response(status=self.status[where], text="error")
        match where:
            case "www.orange.be/nl/e-services/login":
                return web.Response(text=LOGIN_PAGE, content_type="text/html")
            case "sso.orange.be/auth/sm/login.fcc":
                return await self._login(request)
            case "sso.orange.be/nl/overview":
                raise web.HTTPFound("https://e-services.orange.be/nl/overview")
            case "e-services.orange.be/nl/overview":
                return self._overview(request)
        return await self._service(request, where)

    async def _login(self, request: web.Request) -> web.Response:
        self.last_form = dict(await request.post())
        if (self.last_form["USER"], self.last_form["PASSWORD"]) != (
            USERNAME,
            self.password,
        ):
            raise web.HTTPFound("https://www.orange.be/nl/e-services/login?failed=1")
        self.session_valid = True
        response = web.Response(
            status=302, headers={"Location": self.last_form["target"]}
        )
        response.set_cookie("SMSESSION", "a+b/c==", domain="orange.be", secure=True)
        return response

    def _overview(self, request: web.Request) -> web.Response:
        if request.cookies.get("SMSESSION") != "a+b/c==" or not self.session_valid:
            raise web.HTTPFound("https://www.orange.be/nl/e-services/login?TARGET=x")
        params = base64.b64encode(
            json.dumps(
                {
                    "custcode": "1.000",
                    "msisdn": "0470000000",
                    "bscsid": CUSTOMER_ID,
                    "pMsisdn": MSISDN,
                }
            ).encode()
        ).decode()
        now = int(time.time())
        claims = {
            "iat": now,
            "exp": now + self.token_seconds,
            "n": len(self.tokens),
            "params": [params],
        }
        token = f"{_part({'alg': 'x'})}.{_part(claims)}.sig"
        self.tokens.add(token)
        page = f"""<script src="/_Incapsula_Resource?y"></script>{"x" * 6000}
            <script>const a = {{apiKey: '{OTHER_KEY}', "msisdnCustomer": "{MSISDN}"}};
            const b = {{"apigeeKey": "{KEY}"}};</script>"""
        response = web.Response(text=page, content_type="text/html")
        response.set_cookie("ng-auth", token, domain="orange.be", secure=True)
        return response

    async def _service(self, request: web.Request, where: str) -> web.Response:
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if self.reject_tokens or token not in self.tokens:
            return web.json_response({"fault": "token"}, status=401)
        if "api/" in request.path and request.headers.get("x-api-key") != KEY:
            return web.json_response({"fault": "key"}, status=401)
        if self.service_error:
            return web.json_response(self.service_error, status=400)
        match where:
            case "myapi.orange.be/customer/customer-subscriptions/v1/":
                assert request.headers["x-customer-id"] == CUSTOMER_ID
                assert request.headers["x-req-msisdn"] == MSISDN
                if not request.headers.get("timestamp", "").isdigit():
                    return web.json_response({"message": "no timestamp"}, status=400)
                return web.json_response({"subscriptions": self.subscriptions})
            case "api.orange.be/api/obe/customer-usage/v1/usage":
                assert await request.json() == {"UsageRequest": {"FCLIId": LINE_ID}}
                return web.json_response({"UsageResponse": self.usage})
            case "api.orange.be/api/bff/b2c-selfcare/v1/getModemVersion":
                assert await request.json() == {"co": "CO000501"}
                return web.json_response(
                    {"equipments": [{"id": "1", "name": "Modem", "version": "3"}]}
                )
        return web.json_response(
            {
                "customerAccountId": CUSTOMER_ID,
                "switchId": "0500000185",
                "logicalResoureId": MSISDN,
            }
        )


class _LocalResolver(AbstractResolver):
    """Send every host to the fake server."""

    def __init__(self, port: int) -> None:
        self._port = port

    async def resolve(self, host, port=0, family=socket.AF_INET):
        return [
            {
                "hostname": host,
                "host": "127.0.0.1",
                "port": self._port,
                "family": socket.AF_INET,
                "proto": 0,
                "flags": 0,
            }
        ]

    async def close(self) -> None:
        """Nothing to close."""


def _server_tls(folder) -> ssl.SSLContext:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "test")])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ip_address("127.0.0.1"))]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    path = folder / "test.pem"
    path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + certificate.public_bytes(serialization.Encoding.PEM)
    )
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(path)
    return context


async def start_server(fake: FakeOrange, folder) -> TestServer:
    """Start the fake site."""
    app = web.Application()
    app.router.add_route("*", "/{path:.*}", fake.handle)
    server = TestServer(app)
    await server.start_server(ssl=_server_tls(folder))
    return server


def local_session(server: TestServer) -> ClientSession:
    """Create a session that finds every host on the fake site."""
    return ClientSession(
        connector=TCPConnector(resolver=_LocalResolver(server.port), ssl=False),
        cookie_jar=CookieJar(quote_cookie=False),
    )
