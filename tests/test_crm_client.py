import pytest
import requests

from bellhaven_sync.crm_client import CrmResponseError, ReadOnlyCrmClient
from bellhaven_sync.safety import WriteNotApproved
from bellhaven_sync.settings import Settings


class FakeSession:
    def __init__(self, pages):
        self.headers = {}
        self.pages = pages
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params, timeout))
        if url.endswith("/me"):
            payload = {"candidate": "Example Analyst", "message": "Token OK."}
        else:
            page = (params or {}).get("page", 1)
            payload = self.pages[page]
        return FakeResponse(payload)


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload
        self.status_code = 200

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def _settings(**overrides):
    values = {
        "website_url": "https://example.test",
        "api_base_url": "https://example.test/api/v1",
        "api_token": "secret-token",
        "allow_writes": False,
    }
    values.update(overrides)
    return Settings(**values)


def test_token_is_hidden_from_settings_repr():
    settings = _settings()
    assert "secret-token" not in repr(settings)


def test_identity_and_paginated_accounts_match_the_reported_total():
    pages = {
        1: {"data": [{"account_id": "a"}, {"account_id": "b"}], "page": 1, "page_size": 2, "total": 3},
        2: {"data": [{"account_id": "c"}], "page": 2, "page_size": 2, "total": 3},
    }
    session = FakeSession(pages)
    client = ReadOnlyCrmClient(_settings(), session)
    identity = client.get_me()
    accounts = client.list_accounts(page_size=2)
    assert identity["candidate"] == "Example Analyst"
    assert accounts.fetched_count == 3
    assert accounts.unique_id_count == 3
    assert accounts.total_reported == 3
    assert accounts.pages_fetched == 2
    assert accounts.count_matches_total
    assert "secret-token" not in str(accounts)


def test_post_is_refused_even_when_the_write_switch_is_on():
    client = ReadOnlyCrmClient(_settings(allow_writes=True), FakeSession({}))
    with pytest.raises(WriteNotApproved):
        client._request("POST", "accounts")
    assert client._session.calls == []


def test_repeated_account_id_is_rejected():
    pages = {
        1: {"data": [{"account_id": "a"}], "page": 1, "page_size": 1, "total": 2},
        2: {"data": [{"account_id": "a"}], "page": 2, "page_size": 1, "total": 2},
    }
    client = ReadOnlyCrmClient(_settings(), FakeSession(pages))
    with pytest.raises(CrmResponseError):
        client.list_accounts(page_size=1)


def test_requests_http_error_is_not_swallowed(monkeypatch):
    class BrokenSession(FakeSession):
        def get(self, url, params=None, timeout=None):
            raise requests.HTTPError("upstream failed")

    client = ReadOnlyCrmClient(_settings(), BrokenSession({}))
    with pytest.raises(requests.HTTPError):
        client.get_me()
