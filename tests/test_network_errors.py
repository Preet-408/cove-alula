"""A network failure (DNS, refused connection, socket timeout) must surface as
CoveAlulaError, never as a raw aiohttp/OS error (HA would give up on setup) and never as
CoveAlulaAuthError (HA would ask Preet to re-enter his login). Dec 10, 2026: a DNS timeout
at boot left the Cove entry in setup_error for three days."""

import asyncio
import importlib.util
import sys
import types
from pathlib import Path

import pytest

aiohttp = pytest.importorskip("aiohttp")

_DIR = Path(__file__).parents[1] / "custom_components/cove_alula"
_pkg = types.ModuleType("cove_alula_stub")
_pkg.__path__ = [str(_DIR)]
sys.modules.setdefault("cove_alula_stub", _pkg)
_spec = importlib.util.spec_from_file_location("cove_alula_stub.covealula", _DIR / "covealula.py")
cv = importlib.util.module_from_spec(_spec)
sys.modules["cove_alula_stub.covealula"] = cv
_spec.loader.exec_module(cv)


class _Boom:
    """Stands in for aiohttp's request context manager / ws_connect and raises on entry."""

    def __init__(self, exc):
        self.exc = exc

    async def __aenter__(self):
        raise self.exc

    async def __aexit__(self, *a):
        return False

    def __await__(self):
        raise self.exc
        yield  # pragma: no cover


class _Session:
    def __init__(self, exc):
        self.exc = exc

    def post(self, *a, **k):
        return _Boom(self.exc)

    def request(self, *a, **k):
        return _Boom(self.exc)

    async def ws_connect(self, *a, **k):
        raise self.exc


def _dns_error():
    key = types.SimpleNamespace(host="api.alula.net", port=443, is_ssl=True, ssl=True,
                                proxy=None, proxy_auth=None, proxy_headers_hash=None)
    return aiohttp.ClientConnectorError(key, OSError(12, "Timeout while contacting DNS servers"))


ERRORS = [_dns_error(), aiohttp.ServerDisconnectedError(), ConnectionResetError(), asyncio.TimeoutError()]


def _client(exc):
    c = cv.CoveAlulaClient.__new__(cv.CoveAlulaClient)

    async def session():
        return _Session(exc)

    async def token():
        return "t"

    c._ensure_session = session
    c._valid_access_token = token
    c._connected = asyncio.Event()
    return c


@pytest.mark.parametrize("exc", ERRORS, ids=lambda e: type(e).__name__)
@pytest.mark.parametrize("call", ["rest", "token", "ws"])
def test_network_errors_become_cove_errors(exc, call):
    c = _client(exc)
    coro = {"rest": lambda: c._rest("GET", "/rest/v1/devices"),
            "token": lambda: c._token_request({"grant_type": "refresh_token"}),
            "ws": lambda: c._open_ws()}[call]()
    with pytest.raises(cv.CoveAlulaError) as info:
        asyncio.run(coro)
    assert not isinstance(info.value, cv.CoveAlulaAuthError)
    assert info.value.__cause__ is exc
