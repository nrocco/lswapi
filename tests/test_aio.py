import asyncio
import base64
import json
import logging
import time

import pytest
from aiohttp import test_utils, web

from lswapi.aio import get_leaseweb_api
from lswapi.aio.client import LeasewebHttpClient
from lswapi.aio.middleware import LoggingMiddleware
from lswapi.aio.oauth import AccessTokenFileStore, AccessTokenInMemoryStore, LeasewebOAuthMiddleware


class FakeResponse:
    def __init__(self, status):
        self.status = status


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    """Make sure LSW_* variables from the developer's shell do not leak into the tests."""
    for name in ["LSW_API_KEY", "LSW_CLIENT_ID", "LSW_CLIENT_SECRET", "LSW_BASE_URL", "LSW_AUTH_URL", "LSW_AUTH_TOKEN_STORE"]:
        monkeypatch.delenv(name, raising=False)


def make_app():
    """
    A local web app that stands in for both the Leaseweb API and the token endpoint.

    /echo returns the request method and Authorization header, e.g. {"method": "GET", "authorization": "Bearer abc"}
    /token returns an access token, but only for client_id "xxx" with client_secret "yyy"
    """

    async def echo(request):
        return web.json_response({"method": request.method, "authorization": request.headers.get("Authorization")})

    async def token(request):
        expected_authorization = "Basic " + base64.b64encode(b"xxx:yyy").decode("ascii")
        if request.headers.get("Authorization") != expected_authorization:
            return web.Response(status=401)
        return web.json_response({"access_token": "abc", "token_type": "Bearer", "expires_in": 3600})

    app = web.Application()
    app.router.add_route("*", "/echo", echo)
    app.router.add_post("/token", token)
    return app


async def return_ok(method, url, **kwargs):
    return FakeResponse(200)


def test_get_with_nothing():
    async def fuubar():
        with pytest.raises(RuntimeError):
            get_leaseweb_api()

    asyncio.run(fuubar())


def test_get_with_api_key():
    async def fuubar():
        assert get_leaseweb_api(api_key="xxx")

    asyncio.run(fuubar())


def test_get_with_oauth():
    async def fuubar():
        assert get_leaseweb_api(client_id="xxx", client_secret="yyy")

    asyncio.run(fuubar())


def test_get_with_api_key_from_environment(monkeypatch):
    monkeypatch.setenv("LSW_API_KEY", "from-env")

    async def fuubar():
        client = get_leaseweb_api()
        assert len(client.middlewares) == 1
        assert isinstance(client.middlewares[0], LoggingMiddleware)

    asyncio.run(fuubar())


def test_get_with_oauth_and_token_store_from_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("LSW_AUTH_TOKEN_STORE", str(tmp_path / "token.json"))
    monkeypatch.setenv("LSW_AUTH_URL", "https://auth.example.com/token")

    async def fuubar():
        client = get_leaseweb_api(client_id="xxx", client_secret="yyy")
        oauth_middleware = client.middlewares[0]
        assert oauth_middleware.token_url == "https://auth.example.com/token"
        assert isinstance(oauth_middleware.store, AccessTokenFileStore)

    asyncio.run(fuubar())


def test_oauth_end_to_end(tmp_path):
    token_store = tmp_path / "token.json"

    async def fuubar():
        async with test_utils.TestServer(make_app()) as server:
            base_url = f"http://{server.host}:{server.port}"
            client = get_leaseweb_api(client_id="xxx", client_secret="yyy", base_url=base_url, token_url=f"{base_url}/token", token_store=str(token_store))
            async with client:
                response = await client.get("/echo")
                body = await response.json()
        assert body["authorization"] == "Bearer abc"

    asyncio.run(fuubar())
    assert json.loads(token_store.read_text())["access_token"] == "abc"


def test_client_http_methods():
    async def fuubar():
        async with test_utils.TestServer(make_app()) as server:
            url = str(server.make_url("/echo"))
            async with LeasewebHttpClient() as client:
                methods = [
                    ("GET", client.get),
                    ("POST", client.post),
                    ("PUT", client.put),
                    ("PATCH", client.patch),
                    ("DELETE", client.delete),
                ]
                for expected_method, send in methods:
                    response = await send(url)
                    body = await response.json()
                    assert body["method"] == expected_method

    asyncio.run(fuubar())


def test_client_runs_middlewares_in_order():
    calls = []

    def make_middleware(name):
        async def middleware(method, url, next_func, **kwargs):
            calls.append(f"{name} before")
            response = await next_func(method, url, **kwargs)
            calls.append(f"{name} after")
            return response

        return middleware

    async def fuubar():
        async with test_utils.TestServer(make_app()) as server, LeasewebHttpClient(middlewares=[make_middleware("first"), make_middleware("second")]) as client:
            await client.get(str(server.make_url("/echo")))

    asyncio.run(fuubar())
    assert calls == ["first before", "second before", "second after", "first after"]


def test_client_close_without_session():
    async def fuubar():
        client = LeasewebHttpClient()
        await client.close()
        assert client.session is None

    asyncio.run(fuubar())


def test_logging_middleware_logs_request(caplog):
    caplog.set_level(logging.INFO, logger="lswapi.aio.middleware")

    async def fuubar():
        async with test_utils.TestServer(make_app()) as server, LeasewebHttpClient(middlewares=[LoggingMiddleware()]) as client:
            await client.get(str(server.make_url("/echo")))

    asyncio.run(fuubar())
    assert "resulted in a 200 OK" in caplog.text
    assert "<<<" not in caplog.text


def test_logging_middleware_logs_headers_in_debug_mode(caplog):
    caplog.set_level(logging.DEBUG, logger="lswapi.aio.middleware")

    async def fuubar():
        async with test_utils.TestServer(make_app()) as server, LeasewebHttpClient(middlewares=[LoggingMiddleware(debug=True)]) as client:
            await client.get(str(server.make_url("/echo")))

    asyncio.run(fuubar())
    assert ">>> " in caplog.text
    assert "<<< HTTP/1.1 200 OK" in caplog.text
    assert "<<< Content-Type: application/json" in caplog.text


def test_oauth_fetches_token_from_token_endpoint():
    async def fuubar():
        async with test_utils.TestServer(make_app()) as server:
            store = AccessTokenInMemoryStore()
            middleware = LeasewebOAuthMiddleware("xxx", "yyy", str(server.make_url("/token")), store=store)

            await middleware("GET", "/test", return_ok)
            token = await store.load()
        assert token["access_token"] == "abc"
        assert token["expires_at"] == token["issued_at"] + 3600 - 10

    asyncio.run(fuubar())


def test_oauth_token_endpoint_error_raises():
    async def fuubar():
        async with test_utils.TestServer(make_app()) as server:
            middleware = LeasewebOAuthMiddleware("xxx", "wrong-secret", str(server.make_url("/token")))
            with pytest.raises(AssertionError):
                await middleware("GET", "/test", return_ok)

    asyncio.run(fuubar())


def test_oauth_token_without_expires_at_is_refreshed():
    async def fuubar():
        async with test_utils.TestServer(make_app()) as server:
            store = AccessTokenInMemoryStore()
            await store.save({"access_token": "old", "token_type": "Bearer"})
            middleware = LeasewebOAuthMiddleware("xxx", "yyy", str(server.make_url("/token")), store=store)

            await middleware("GET", "/test", return_ok)
            token = await store.load()
        assert token["access_token"] == "abc"

    asyncio.run(fuubar())


def test_oauth_unexpired_token_is_reused():
    async def fuubar():
        store = AccessTokenInMemoryStore()
        await store.save({"access_token": "cached", "token_type": "Bearer", "expires_at": time.time() + 3600})
        # The token url is unreachable, so the test fails if the middleware tries to fetch a token
        middleware = LeasewebOAuthMiddleware("xxx", "yyy", "http://127.0.0.1:1/token", store=store)

        async def next_func(method, url, **kwargs):
            assert kwargs["headers"]["Authorization"] == "Bearer cached"
            return FakeResponse(200)

        await middleware("GET", "/test", next_func)

    asyncio.run(fuubar())


def test_oauth_token_removed_on_401(tmp_path):
    token_store = tmp_path / "token.json"

    async def fuubar():
        store = AccessTokenFileStore(str(token_store))
        await store.save({"access_token": "revoked", "token_type": "Bearer", "expires_at": time.time() + 3600})
        middleware = LeasewebOAuthMiddleware("xxx", "yyy", "https://auth.leaseweb.com/token", store=store)

        async def next_func(method, url, **kwargs):
            assert kwargs["headers"]["Authorization"] == "Bearer revoked"
            return FakeResponse(401)

        response = await middleware("GET", "/test", next_func)
        assert response.status == 401
        assert await store.load() is None
        assert not token_store.exists()

    asyncio.run(fuubar())


def test_oauth_token_kept_when_already_replaced():
    async def fuubar():
        store = AccessTokenInMemoryStore()
        await store.save({"access_token": "revoked", "token_type": "Bearer", "expires_at": time.time() + 3600})
        middleware = LeasewebOAuthMiddleware("xxx", "yyy", "https://auth.leaseweb.com/token", store=store)
        fresh_token = {"access_token": "fresh", "token_type": "Bearer", "expires_at": time.time() + 3600}

        async def next_func(method, url, **kwargs):
            # Simulate another request that refreshed the token while this one was in flight
            await store.save(fresh_token)
            return FakeResponse(401)

        await middleware("GET", "/test", next_func)
        assert await store.load() == fresh_token

    asyncio.run(fuubar())


def test_file_store_load_missing_file(tmp_path):
    async def fuubar():
        store = AccessTokenFileStore(str(tmp_path / "missing.json"))
        assert await store.load() is None

    asyncio.run(fuubar())


def test_file_store_load_removes_corrupt_file(tmp_path):
    token_store = tmp_path / "token.json"
    token_store.write_text("this is not json")

    async def fuubar():
        store = AccessTokenFileStore(str(token_store))
        assert await store.load() is None

    asyncio.run(fuubar())
    assert not token_store.exists()


def test_file_store_load_reads_file_once(tmp_path):
    token_store = tmp_path / "token.json"
    token = {"access_token": "abc", "token_type": "Bearer", "expires_at": time.time() + 3600}
    token_store.write_text(json.dumps(token))

    async def fuubar():
        store = AccessTokenFileStore(str(token_store))
        assert await store.load() == token
        # The token is now kept in memory, so the file is no longer needed
        token_store.unlink()
        assert await store.load() == token

    asyncio.run(fuubar())


def test_file_store_remove_without_file(tmp_path):
    async def fuubar():
        store = AccessTokenFileStore(str(tmp_path / "missing.json"))
        await store.remove()
        assert await store.load() is None

    asyncio.run(fuubar())


def test_oauth_token_file_store_is_private(tmp_path):
    token_store = tmp_path / "token.json"

    async def fuubar():
        store = AccessTokenFileStore(str(token_store))
        await store.save({"access_token": "abc", "token_type": "Bearer", "expires_at": time.time() + 3600})

    asyncio.run(fuubar())
    assert token_store.stat().st_mode & 0o777 == 0o600
