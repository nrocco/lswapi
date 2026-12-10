import json
import time

import pytest

from lswapi.requests import get_leaseweb_api
from lswapi.requests.session import LeasewebSession

TOKEN_URL = "https://auth.leaseweb.com/token"
API_URL = "https://api.leaseweb.com/test"


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    """Make sure LSW_* variables from the developer's shell do not leak into the tests."""
    for name in ["LSW_API_KEY", "LSW_CLIENT_ID", "LSW_CLIENT_SECRET", "LSW_BASE_URL", "LSW_AUTH_URL", "LSW_AUTH_TOKEN_STORE"]:
        monkeypatch.delenv(name, raising=False)


def test_get_with_nothing():
    with pytest.raises(RuntimeError):
        get_leaseweb_api()


def test_get_with_api_key():
    assert get_leaseweb_api(api_key="xxx")


def test_get_with_oauth():
    assert get_leaseweb_api(client_id="xxx", client_secret="yyy")


def test_get_with_api_key_from_environment(monkeypatch):
    monkeypatch.setenv("LSW_API_KEY", "from-env")
    monkeypatch.setenv("LSW_BASE_URL", "https://example.com")

    api = get_leaseweb_api()
    assert api.auth.lsw_auth_key == "from-env"
    assert api.base_url == "https://example.com"


def test_get_with_oauth_from_environment(monkeypatch):
    monkeypatch.setenv("LSW_CLIENT_ID", "xxx")
    monkeypatch.setenv("LSW_CLIENT_SECRET", "yyy")
    monkeypatch.setenv("LSW_AUTH_URL", "https://auth.example.com/token")
    monkeypatch.setenv("LSW_AUTH_TOKEN_STORE", "/tmp/token.json")

    api = get_leaseweb_api()
    assert api.client_id == "xxx"
    assert api.client_secret == "yyy"
    assert api.token_url == "https://auth.example.com/token"
    assert api.token_store == "/tmp/token.json"


def test_api_key_header_is_sent(requests_mock):
    requests_mock.get(API_URL, status_code=200)
    api = get_leaseweb_api(api_key="xxx")

    api.get("/test")
    assert requests_mock.last_request.headers["X-Lsw-Auth"] == "xxx"
    assert "Authorization" not in requests_mock.last_request.headers


def test_relative_url_is_prefixed_with_base_url(requests_mock):
    requests_mock.get("https://example.com/some/path", status_code=200)
    api = get_leaseweb_api(api_key="xxx", base_url="https://example.com")

    api.get("/some/path")
    assert requests_mock.last_request.url == "https://example.com/some/path"


def test_absolute_url_is_used_as_is(requests_mock):
    requests_mock.get("https://other.example.com/path", status_code=200)
    api = get_leaseweb_api(api_key="xxx")

    api.get("https://other.example.com/path")
    assert requests_mock.last_request.url == "https://other.example.com/path"


def test_session_without_credentials_sends_no_authorization(requests_mock):
    requests_mock.get(API_URL, status_code=401)
    api = LeasewebSession()

    response = api.get("/test")
    assert response.status_code == 401
    assert "Authorization" not in requests_mock.last_request.headers


def test_oauth_token_is_reused_until_it_expires(requests_mock):
    token_endpoint = requests_mock.post(TOKEN_URL, json={"access_token": "abc", "token_type": "Bearer", "expires_in": 3600})
    requests_mock.get(API_URL, status_code=200)
    api = get_leaseweb_api(client_id="xxx", client_secret="yyy")

    api.get("/test")
    api.get("/test")
    assert token_endpoint.call_count == 1
    assert requests_mock.last_request.headers["Authorization"] == "Bearer abc"


def test_oauth_token_is_loaded_from_token_store(requests_mock, tmp_path):
    token_store = tmp_path / "token.json"
    token_store.write_text(json.dumps({"access_token": "stored", "token_type": "Bearer", "expires_at": time.time() + 3600}))
    token_endpoint = requests_mock.post(TOKEN_URL, json={"access_token": "new", "token_type": "Bearer", "expires_in": 3600})
    requests_mock.get(API_URL, status_code=200)
    api = get_leaseweb_api(client_id="xxx", client_secret="yyy", token_store=str(token_store))

    api.get("/test")
    assert token_endpoint.call_count == 0
    assert requests_mock.last_request.headers["Authorization"] == "Bearer stored"


def test_oauth_token_endpoint_error_raises(requests_mock):
    requests_mock.post(TOKEN_URL, status_code=401)
    api = get_leaseweb_api(client_id="xxx", client_secret="yyy")

    with pytest.raises(RuntimeError):
        api.get("/test")


def test_oauth_token_cleared_on_401(requests_mock, tmp_path):
    token_store = tmp_path / "token.json"
    requests_mock.post(
        TOKEN_URL,
        [
            {"json": {"access_token": "revoked", "token_type": "Bearer", "expires_in": 3600}},
            {"json": {"access_token": "fresh", "token_type": "Bearer", "expires_in": 3600}},
        ],
    )
    requests_mock.get(API_URL, [{"status_code": 401}, {"status_code": 200}])
    api = get_leaseweb_api(client_id="xxx", client_secret="yyy", token_store=str(token_store))

    response = api.get("/test")
    assert response.status_code == 401
    assert api.access_token is None
    assert not token_store.exists()

    response = api.get("/test")
    assert response.status_code == 200
    assert requests_mock.last_request.headers["Authorization"] == "Bearer fresh"


def test_oauth_token_store_is_private(requests_mock, tmp_path):
    token_store = tmp_path / "token.json"
    requests_mock.post(TOKEN_URL, json={"access_token": "abc", "token_type": "Bearer", "expires_in": 3600})
    requests_mock.get(API_URL, status_code=200)
    api = get_leaseweb_api(client_id="xxx", client_secret="yyy", token_store=str(token_store))

    api.get("/test")
    assert token_store.stat().st_mode & 0o777 == 0o600


def test_oauth_token_without_expires_at_is_refreshed(requests_mock, tmp_path):
    token_store = tmp_path / "token.json"
    token_store.write_text(json.dumps({"access_token": "old", "token_type": "Bearer"}))
    requests_mock.post(TOKEN_URL, json={"access_token": "new", "token_type": "Bearer", "expires_in": 3600})
    requests_mock.get(API_URL, status_code=200)
    api = get_leaseweb_api(client_id="xxx", client_secret="yyy", token_store=str(token_store))

    api.get("/test")
    assert requests_mock.last_request.headers["Authorization"] == "Bearer new"
