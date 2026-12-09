"""Send one approved proposal to the CRM.

Lifetime revenue and outstanding AR are never patched. A new successor account
starts at zero so the original account keeps its financial history. Ambiguous
and needs-review rows are refused before any request is built.
"""

from __future__ import annotations

import requests

from bellhaven_sync.match import ReviewItem
from bellhaven_sync.safety import WriteNotApproved, assert_write_allowed
from bellhaven_sync.settings import Settings

NEW_ACCOUNT_PLACEHOLDER = "(new account id after an approved create)"
FINANCIAL_FIELDS = ("lifetime_revenue", "outstanding_ar")
PATCH_FIELDS = (
    "name",
    "parent_id",
    "status",
    "billing_street",
    "billing_city",
    "billing_state",
    "billing_zip",
    "care_type",
    "chow_current_account",
    "duplicate_of_account",
    "note",
)
CREATE_FIELDS = (
    "name",
    "parent_id",
    "billing_street",
    "billing_city",
    "billing_state",
    "billing_zip",
    "status",
    "care_type",
)
SENDABLE_ACTIONS = frozenset(
    {"chow_create", "reparent", "update_fields", "link_chow", "mark_duplicate", "propose_create"}
)
BLOCKED_CATEGORIES = frozenset(
    {"ambiguous", "needs_review", "stale_bellhaven", "confident_match"}
)


class UnsupportedCrmWrite(RuntimeError):
    """This row must not be sent, even if someone marked it approved."""


class CrmWriter:
    def __init__(self, settings: Settings, session: requests.Session | None = None) -> None:
        if not settings.has_token:
            raise WriteNotApproved("Refusing to write. No candidate token is loaded.")
        self._settings = settings
        self._base = settings.api_base_url.rstrip("/")
        self._session = session or requests.Session()
        self._session.headers["Authorization"] = f"Bearer {settings.api_token}"
        self._session.headers["Accept"] = "application/json"
        self._session.headers["Content-Type"] = "application/json"

    def apply(
        self,
        item: ReviewItem,
        approved: bool,
        existing_successor_id: str = "",
        on_created=None,
    ) -> dict:
        operations = plan_operations(item, existing_successor_id)
        assert_write_allowed(self._settings.allow_writes, approved, item.action)
        created_id = existing_successor_id
        for operation in operations:
            body = dict(operation["body"])
            if body.get("chow_current_account") == NEW_ACCOUNT_PLACEHOLDER:
                if not created_id:
                    raise UnsupportedCrmWrite("The new account id is missing, so chow_current_account was not set.")
                body["chow_current_account"] = created_id
            if operation["method"] == "POST":
                created = self._send("POST", "accounts", body)
                created_id = str(created.get("account_id") or "")
                if not created_id:
                    raise UnsupportedCrmWrite("The CRM create response did not include an account id.")
                if on_created is not None:
                    on_created(created_id)
            else:
                self._send("PATCH", f"accounts/{operation['account_id']}", body)
        return {"created_account_id": created_id}

    def _send(self, method: str, path: str, body: dict) -> dict:
        if method == "POST":
            response = self._session.post(f"{self._base}/{path}", json=body, timeout=45)
        elif method == "PATCH":
            response = self._session.patch(f"{self._base}/{path}", json=body, timeout=45)
        else:
            raise UnsupportedCrmWrite(f"Refusing HTTP {method}.")
        response.raise_for_status()
        payload = response.json()
        if isinstance(payload, dict) and isinstance(payload.get("data"), dict):
            return payload["data"]
        if isinstance(payload, dict):
            return payload
        raise UnsupportedCrmWrite("The CRM response was not an object.")


def is_sendable(item: ReviewItem) -> bool:
    if item.action == "record_note":
        return item.category in {"stale_bellhaven", "needs_review"} and _is_note_only(item.proposed)
    return item.category not in BLOCKED_CATEGORIES and item.action in SENDABLE_ACTIONS


def plan_operations(item: ReviewItem, existing_successor_id: str = "") -> list[dict]:
    """Build the requests for one row. Raises before a blocked row can be sent."""
    if not is_sendable(item):
        raise UnsupportedCrmWrite(
            f"Refusing to send a {item.category} row ({item.action}). No CRM request was prepared."
        )
    if item.action == "record_note":
        return [{"method": "PATCH", "account_id": _account_id(item), "body": {"note": item.proposed["note"]}}]
    if item.action == "chow_create":
        if existing_successor_id:
            if existing_successor_id == NEW_ACCOUNT_PLACEHOLDER:
                raise UnsupportedCrmWrite("Refusing to link chow without the successor id from the earlier create.")
            return [
                {
                    "method": "PATCH",
                    "account_id": _account_id(item),
                    "body": {"chow_current_account": existing_successor_id},
                }
            ]
        return [
            {"method": "POST", "body": _create_body(item.new_account)},
            {
                "method": "PATCH",
                "account_id": _account_id(item),
                "body": {"chow_current_account": NEW_ACCOUNT_PLACEHOLDER},
            },
        ]
    if item.action == "propose_create":
        return [{"method": "POST", "body": _create_body(item.new_account)}]
    if item.action == "mark_duplicate":
        return [{"method": "PATCH", "account_id": _account_id(item), "body": _duplicate_body(item.proposed)}]
    if item.action == "link_chow":
        successor = str(item.proposed.get("chow_current_account") or "")
        if not successor or successor == NEW_ACCOUNT_PLACEHOLDER:
            raise UnsupportedCrmWrite("Refusing to link chow without an existing successor id.")
        return [{"method": "PATCH", "account_id": _account_id(item), "body": {"chow_current_account": successor}}]
    if item.action in {"reparent", "update_fields"}:
        return [{"method": "PATCH", "account_id": _account_id(item), "body": _patch_body(item.proposed)}]
    raise UnsupportedCrmWrite(f"Refusing unsupported action {item.action}.")


def _account_id(item: ReviewItem) -> str:
    if not item.account_id:
        raise UnsupportedCrmWrite("Refusing to update a row with no CRM account id.")
    return item.account_id


def _create_body(payload: dict | None) -> dict:
    if not payload:
        raise UnsupportedCrmWrite("Refusing to create an account with no proposed fields.")
    body = {key: payload[key] for key in CREATE_FIELDS if key in payload and payload[key] not in (None, "")}
    if "name" not in body or "parent_id" not in body:
        raise UnsupportedCrmWrite("A new account needs a name and a parent id.")
    body["status"] = body.get("status") or "Active"
    body["lifetime_revenue"] = 0
    body["outstanding_ar"] = 0
    return body


def _patch_body(proposed: dict) -> dict:
    body = {key: proposed[key] for key in PATCH_FIELDS if key in proposed}
    for field_name in FINANCIAL_FIELDS:
        body.pop(field_name, None)
    if not body:
        raise UnsupportedCrmWrite("Refusing an empty CRM update.")
    return body


def _is_note_only(proposed: dict) -> bool:
    return set(proposed) == {"note"} and bool(str(proposed.get("note") or "").strip())


def _duplicate_body(proposed: dict) -> dict:
    survivor = str(proposed.get("duplicate_of_account") or "")
    if not survivor:
        raise UnsupportedCrmWrite("Refusing a duplicate update with no survivor id.")
    return {"duplicate_of_account": survivor, "status": "Inactive"}
