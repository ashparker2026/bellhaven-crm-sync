"""Read-only client for the Bellhaven CRM sandbox.

Every request uses GET. POST and PATCH are refused here even if the write
switch in the environment is turned on. The token is sent as a bearer header
and is never included in return values.
"""

from __future__ import annotations

from dataclasses import dataclass

import requests

from bellhaven_sync.safety import WriteNotApproved
from bellhaven_sync.settings import Settings


class CrmResponseError(RuntimeError):
    """The CRM answered, but the page of accounts could not be trusted."""


@dataclass(frozen=True)
class AccountList:
    """Every account returned by the list endpoint, plus the check totals."""

    accounts: tuple[dict, ...]
    total_reported: int
    pages_fetched: int
    page_size: int

    @property
    def fetched_count(self) -> int:
        return len(self.accounts)

    @property
    def unique_id_count(self) -> int:
        return len({account["account_id"] for account in self.accounts})

    @property
    def count_matches_total(self) -> bool:
        return self.fetched_count == self.total_reported == self.unique_id_count


class ReadOnlyCrmClient:
    def __init__(self, settings: Settings, session: requests.Session | None = None) -> None:
        if not settings.has_token:
            raise CrmResponseError("No candidate token is loaded. CRM reads are skipped.")
        self._base = settings.api_base_url.rstrip("/")
        self._session = session or requests.Session()
        self._session.headers["Authorization"] = f"Bearer {settings.api_token}"
        self._session.headers["Accept"] = "application/json"

    def get_me(self) -> dict:
        """Call GET /api/v1/me. Returns the JSON body and nothing else."""
        body = self._get("me")
        if not isinstance(body, dict):
            raise CrmResponseError("Identity check did not return an object.")
        return body

    def list_accounts(self, page_size: int = 50) -> AccountList:
        """Follow page numbers until the fetched rows equal the reported total."""
        if page_size < 1:
            raise CrmResponseError("page_size must be at least 1.")

        accounts: list[dict] = []
        seen_ids: set[str] = set()
        reported_total: int | None = None
        page = 1

        while True:
            body = self._get("accounts", params={"page": page, "page_size": page_size})
            if not isinstance(body, dict):
                raise CrmResponseError("Account list was not an object.")
            batch = body.get("data")
            total = body.get("total")
            if not isinstance(batch, list) or not isinstance(total, int):
                raise CrmResponseError("Account list is missing data or total.")
            if reported_total is None:
                reported_total = total
            elif total != reported_total:
                raise CrmResponseError("The CRM changed the account total between pages.")
            if not batch:
                break
            for account in batch:
                account_id = account.get("account_id")
                if not account_id or account_id in seen_ids:
                    raise CrmResponseError("Account page repeated or omitted an account id.")
                seen_ids.add(account_id)
                accounts.append(account)
            if len(accounts) >= reported_total:
                break
            page += 1
            if page > 100:
                raise CrmResponseError("Stopped after 100 pages without reaching the total.")

        result = AccountList(
            accounts=tuple(accounts),
            total_reported=reported_total or 0,
            pages_fetched=page if accounts else 0,
            page_size=page_size,
        )
        if not result.count_matches_total:
            raise CrmResponseError(
                f"Fetched {result.fetched_count} unique accounts, "
                f"but the CRM reported {result.total_reported}."
            )
        return result

    def _get(self, path: str, params: dict | None = None) -> dict:
        return self._request("GET", path, params=params)

    def _request(self, method: str, path: str, params: dict | None = None) -> dict:
        if method.upper() != "GET":
            raise WriteNotApproved(
                f"Refusing to {method.upper()} {path}. CRM records stay unchanged."
            )
        response = self._session.get(
            f"{self._base}/{path.lstrip('/')}",
            params=params,
            timeout=45,
        )
        response.raise_for_status()
        return response.json()
