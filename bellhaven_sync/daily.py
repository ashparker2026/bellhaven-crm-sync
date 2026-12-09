"""Refresh source data, rebuild proposals, and apply already approved writes.

The job never approves a row. With BELLHAVEN_ALLOW_WRITES=no it sends nothing.
A decision is suppressed when its stored evidence fingerprint still matches.
A row that already has applied=true is skipped, so a second daily run does not
create another successor. If a CHOW create succeeded and the link failed, the
saved successor id is reused and only the link is retried.
"""

from __future__ import annotations

import requests

from bellhaven_sync.crm_client import ReadOnlyCrmClient
from bellhaven_sync.decisions import evidence_fingerprint, load_decisions, mark_applied, remember_created_account
from bellhaven_sync.match import build_review_items
from bellhaven_sync.records import PRIVATE, save_records
from bellhaven_sync.settings import Settings, load_settings
from bellhaven_sync.website import scrape_facilities
from bellhaven_sync.writeback import CrmWriter, UnsupportedCrmWrite, is_sendable

DECIDED = {"approved_for_write", "rejected_locally", "approved_locally"}


def refresh_records(settings: Settings, folder=None, scrape=None, list_accounts=None):
    """Read the website and the CRM, then replace the local extracts."""
    scrape = scrape or scrape_facilities
    if list_accounts is None:
        client = ReadOnlyCrmClient(settings)

        def list_accounts():
            return list(client.list_accounts().accounts)

    facilities = tuple(scrape(settings.website_url))
    accounts = list(list_accounts())
    save_records(facilities, accounts, folder or PRIVATE)
    return facilities, accounts


def classify_proposals(items, decisions: dict) -> tuple[list, list]:
    """Split rows into new work and decisions whose evidence is unchanged."""
    fresh = []
    suppressed = []
    for item in items:
        decision = decisions.get(item.item_id, {})
        stored = decision.get("evidence_fingerprint")
        if decision.get("choice") in DECIDED and stored and stored == evidence_fingerprint(item):
            suppressed.append(item)
        else:
            fresh.append(item)
    return fresh, suppressed


def prepare_daily(settings: Settings, folder=None, scrape=None, list_accounts=None):
    facilities, accounts = refresh_records(settings, folder, scrape, list_accounts)
    items = build_review_items(facilities, accounts)
    decisions = load_decisions(folder)
    fresh, suppressed = classify_proposals(items, decisions)
    return fresh, suppressed, items


def run_daily(settings: Settings, items, decisions: dict, writer: CrmWriter | None = None, folder=None) -> list[dict]:
    report = []
    for item in items:
        decision = decisions.get(item.item_id, {})
        if decision.get("choice") != "approved_for_write":
            continue
        if decision.get("applied") is True:
            report.append({"item_id": item.item_id, "status": "already_applied"})
            continue
        stored = decision.get("evidence_fingerprint")
        if stored and stored != evidence_fingerprint(item):
            report.append({"item_id": item.item_id, "status": "evidence_changed"})
            continue
        if not is_sendable(item):
            report.append({"item_id": item.item_id, "status": "refused"})
            continue
        if settings.allow_writes is not True or writer is None:
            report.append({"item_id": item.item_id, "status": "writes_disabled"})
            continue

        def remember(created_id: str, item_id=item.item_id, row=decision) -> None:
            remember_created_account(item_id, created_id, folder)
            row["created_account_id"] = created_id
            row["applied"] = False

        try:
            result = writer.apply(
                item,
                approved=True,
                existing_successor_id=str(decision.get("created_account_id") or ""),
                on_created=remember,
            )
        except UnsupportedCrmWrite:
            report.append({"item_id": item.item_id, "status": "refused"})
            continue
        except requests.HTTPError:
            status = "link_pending" if decision.get("created_account_id") else "failed"
            report.append({"item_id": item.item_id, "status": status})
            continue
        mark_applied(item.item_id, result.get("created_account_id", ""), folder)
        decision["applied"] = True
        if result.get("created_account_id"):
            decision["created_account_id"] = result["created_account_id"]
        report.append({"item_id": item.item_id, "status": "sent"})
    return report


def main() -> None:
    settings = load_settings()
    try:
        fresh, suppressed, items = prepare_daily(settings)
    except Exception:
        print("Refresh failed. No CRM writes were attempted.")
        return
    print(f"New proposals: {len(fresh)}")
    print(f"Suppressed unchanged decisions: {len(suppressed)}")
    decisions = load_decisions()
    writer = CrmWriter(settings) if settings.allow_writes and settings.has_token else None
    report = run_daily(settings, items, decisions, writer)
    counts: dict[str, int] = {}
    for row in report:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    if not counts:
        print("No rows are approved for CRM write-back.")
        return
    for status in sorted(counts):
        print(f"{status}: {counts[status]}")


if __name__ == "__main__":
    main()
