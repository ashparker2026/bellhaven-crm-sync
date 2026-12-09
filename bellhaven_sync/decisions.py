"""Store review choices on this computer. Saving a choice does not call the CRM."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from bellhaven_sync.records import PRIVATE


def decisions_path(folder: Path | None = None) -> Path:
    return (folder or PRIVATE) / "review_decisions.json"


def load_decisions(folder: Path | None = None) -> dict:
    path = decisions_path(folder)
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def evidence_fingerprint(item) -> str:
    """Hash the proposal substance so an unchanged decision can be recognized later."""
    payload = {
        "category": item.category,
        "action": item.action,
        "account_id": item.account_id,
        "source_url": item.source_url,
        "evidence": list(item.evidence),
        "proposed": item.proposed,
        "new_account": item.new_account,
    }
    encoded = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha1(encoded.encode()).hexdigest()


def save_decision(
    item_id: str,
    choice: str,
    folder: Path | None = None,
    evidence_fingerprint: str = "",
) -> dict:
    if choice not in {"approved_locally", "approved_for_write", "rejected_locally"}:
        raise ValueError("choice is not a recognized review decision")
    path = decisions_path(folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    current = load_decisions(folder)
    row = current.get(item_id, {})
    row["choice"] = choice
    if evidence_fingerprint:
        row["evidence_fingerprint"] = evidence_fingerprint
    current[item_id] = row
    path.write_text(json.dumps(current, indent=2), encoding="utf-8")
    return current


def rejection_still_current(item, decisions: dict) -> bool:
    """True when this row was rejected and the proposal evidence is unchanged."""
    decision = decisions.get(item.item_id, {})
    if decision.get("choice") != "rejected_locally":
        return False
    stored = decision.get("evidence_fingerprint")
    return bool(stored) and stored == evidence_fingerprint(item)


def remember_created_account(item_id: str, created_account_id: str, folder: Path | None = None) -> dict:
    """Store a successor id before the follow-up link, without marking the row applied."""
    if not created_account_id:
        raise ValueError("created account id is required")
    path = decisions_path(folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    current = load_decisions(folder)
    row = current.get(item_id, {})
    row["created_account_id"] = created_account_id
    if row.get("applied") is not True:
        row["applied"] = False
    current[item_id] = row
    path.write_text(json.dumps(current, indent=2), encoding="utf-8")
    return current


def mark_applied(item_id: str, created_account_id: str = "", folder: Path | None = None) -> dict:
    """Remember that a send finished so a later run does not send it again."""
    path = decisions_path(folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    current = load_decisions(folder)
    row = current.get(item_id, {})
    row["applied"] = True
    if created_account_id:
        row["created_account_id"] = created_account_id
    current[item_id] = row
    path.write_text(json.dumps(current, indent=2), encoding="utf-8")
    return current
