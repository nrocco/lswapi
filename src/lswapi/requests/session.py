from json import load
from os import path, remove
from time import time

from requests import Session
from requests.auth import AuthBase

from lswapi import __api_base_url__, __auth_token_url__
from lswapi.requests.oauth import fetch_access_token
from lswapi.token_file import write_token_file


class LeasewebApiKeyAuth(AuthBase):
    def __init__(self, lsw_auth_key):
        self.lsw_auth_key = lsw_auth_key

    def __call__(self, r):
        r.headers["X-Lsw-Auth"] = self.lsw_auth_key
        return r


class LeasewebSession(Session):
    access_token = None

    def __init__(self, client_id=None, client_secret=None, base_url=None, token_url=None, token_store=None):
        self.base_url = base_url or __api_base_url__
        self.token_url = token_url or __auth_token_url__
        self.token_store = token_store
        self.client_id = client_id
        self.client_secret = client_secret
        super().__init__()

    def _fetch_access_token(self):
        if not self.access_token and self.token_store and path.exists(self.token_store):
            with open(self.token_store, "r") as file:
                self.access_token = load(file)
        # A cached token without expires_at is treated as expired
        if self.access_token and self.access_token.get("expires_at", 0) > time():
            return self.access_token
        self.access_token = fetch_access_token(self.token_url, self.client_id, self.client_secret)
        if self.token_store:
            write_token_file(self.token_store, self.access_token)
        return self.access_token

    def request(self, method, url, *args, **kwargs):
        if kwargs.get("headers") is None:
            kwargs["headers"] = {}
        uses_oauth = self.client_id and self.client_secret
        if uses_oauth:
            kwargs["headers"]["Authorization"] = "{token_type} {access_token}".format(**self._fetch_access_token())
        if not url.startswith("http"):
            url = "{}/{}".format(self.base_url, url.lstrip("/"))
        response = super().request(method, url, *args, **kwargs)
        # A 401 means the token was revoked or is otherwise invalid. Forget it so the
        # next request fetches a new one. Retrying is left to the caller.
        if uses_oauth and response.status_code == 401:
            self.access_token = None
            if self.token_store and path.exists(self.token_store):
                remove(self.token_store)
        return response
