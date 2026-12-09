"""Match website facilities to CRM accounts and propose read-only review actions.

A similar name is never enough. The account must also share a street, or a
PO Box must sit in the same city and state as a strong name. Proposals are
descriptions for a person to approve. This module does not call the CRM.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from bellhaven_sync.checks import (
    is_parent_account,
    is_po_box,
    normalize_city,
    normalize_name,
    normalize_state,
    normalize_street,
    normalize_zip,
)
from bellhaven_sync.website import Facility

NAME_SAME = 85
# Generic "Bellhaven of {town}" pairs land in the low 80s. Cross-city
# rejections start higher, so a shared prefix does not block a missing account.
NAME_REJECT = 88
NAME_AMBIGUOUS = 60

CARE_TO_CRM = {
    "assisted living": "Assisted Living",
    "memory support": "Memory Care",
    "memory care": "Memory Care",
    "short term rehabilitation and nursing": "Skilled Nursing",
    "skilled nursing": "Skilled Nursing",
    "independent living": "Independent Living",
}

WATCHED_FIELDS = (
    "name",
    "parent_name",
    "parent_id",
    "status",
    "billing_street",
    "billing_city",
    "billing_state",
    "billing_zip",
    "care_type",
    "lifetime_revenue",
    "outstanding_ar",
    "chow_current_account",
    "duplicate_of_account",
    "note",
)


@dataclass
class ReviewItem:
    item_id: str
    category: str
    action: str
    confidence: float
    summary: str
    evidence: list[str]
    facility_name: str = ""
    source_url: str = ""
    account_id: str = ""
    account_name: str = ""
    current: dict = field(default_factory=dict)
    proposed: dict = field(default_factory=dict)
    new_account: dict | None = None
    related: list[dict] = field(default_factory=list)


def name_score(left: str, right: str) -> float:
    if not left or not right:
        return 0.0
    return float(fuzz.token_sort_ratio(normalize_name(left), normalize_name(right)))


def parent_change_action(account: dict, successor_exists: bool) -> str:
    """Decide how a parent change is proposed. Nothing is sent to the CRM."""
    if successor_exists:
        return "needs_review"
    revenue = _money(account.get("lifetime_revenue"))
    ar = _money(account.get("outstanding_ar"))
    if revenue > 0 and ar > 0:
        return "chow_create"
    return "reparent"


def build_review_items(facilities: list[Facility] | tuple[Facility, ...], accounts: list[dict]) -> list[ReviewItem]:
    facilities = list(facilities)
    accounts = list(accounts)
    bellhaven_parent = _bellhaven_parent(accounts)
    claimed_primary: set[str] = set()
    claimed_loser: set[str] = set()
    claimed_historical: set[str] = set()
    items: list[ReviewItem] = []

    for facility in facilities:
        cluster = _address_cluster(facility, accounts)
        rejections = _rejections(facility, accounts, cluster)
        if not cluster:
            items.append(_unmatched_facility(facility, accounts, rejections))
            continue
        groups = _duplicate_groups(cluster)
        losers = []
        survivors = []
        for group in groups:
            if len(group) == 1:
                survivors.append(group[0])
                continue
            ordered = _order_survivors(group, facility)
            survivor, rest = ordered[0], ordered[1:]
            survivors.append(survivor)
            for loser in rest:
                losers.append(loser)
                claimed_loser.add(loser["account_id"])
                items.append(_duplicate_item(facility, survivor, loser))
        if _ambiguous_cluster(facility, survivors):
            for account in cluster:
                claimed_historical.add(account["account_id"])
            items.append(_ambiguous_item(facility, survivors, rejections))
            continue
        primary = _pick_primary(facility, survivors)
        claimed_primary.add(primary["account_id"])
        historical = [
            account
            for account in cluster
            if account["account_id"] not in claimed_loser and account["account_id"] != primary["account_id"]
        ]
        items.append(
            _primary_item(facility, primary, historical, bellhaven_parent, accounts)
        )
        for account in historical:
            claimed_historical.add(account["account_id"])
            items.append(_historical_item(facility, primary, account, historical))

    for account in accounts:
        if is_parent_account(account):
            continue
        account_id = account.get("account_id") or ""
        if account_id in claimed_primary or account_id in claimed_loser or account_id in claimed_historical:
            continue
        if not _parent_is_bellhaven(account):
            continue
        items.append(_stale_item(account, accounts))
    return items


def _primary_item(facility, account, historical, bellhaven_parent, accounts) -> ReviewItem:
    field_changes = _field_changes(facility, account)
    parent_differs = _needs_bellhaven_parent(account, bellhaven_parent)
    successors = _successor_candidates(account, accounts, bellhaven_parent)
    evidence = [_relation_evidence(facility, account)]
    if not facility.in_directory:
        evidence.append("This facility is linked from outside the community directory.")
    if historical:
        evidence.append(
            "Other CRM accounts share this building. They are prior names or owners, not duplicates."
        )
    action = "no_change"
    category = "confident_match"
    proposed: dict = {}
    new_account = None
    confidence = 0.96 if name_score(facility.name, account.get("name") or "") >= NAME_SAME else 0.84

    if parent_differs:
        action = parent_change_action(account, bool(successors))
        if action == "needs_review":
            category = "needs_review"
            confidence = 0.58
            evidence.append(
                "A parent change would be required, and another account already looks like the successor. "
                "No additional account is proposed."
            )
            evidence.extend(_successor_evidence(successors))
        elif action == "chow_create":
            category = "ownership_change"
            confidence = 0.8
            proposed = {"chow_current_account": "(new account id after an approved create)"}
            new_account = _new_account(facility, bellhaven_parent)
            evidence.append(
                "Lifetime revenue and outstanding AR are both greater than zero. "
                "The original parent, status, billing fields, lifetime revenue, and outstanding AR stay on this account. "
                "A new account would be created under Bellhaven, and chow_current_account would store its id."
            )
        else:
            category = "ownership_change" if (account.get("parent_name") or "").strip() else "field_correction"
            if not (account.get("parent_name") or "").strip():
                category = "field_correction"
            confidence = 0.86
            proposed.update(_parent_proposal(bellhaven_parent))
            evidence.append(
                "Lifetime revenue and outstanding AR are not both greater than zero, "
                "so the existing account would be re-parented. Its revenue and AR figures stay on this account."
            )
        if bellhaven_parent is None and action == "reparent":
            action = "needs_review"
            category = "needs_review"
            proposed = {}
            evidence.append("The Bellhaven parent account was not found in the CRM extract, so no parent id is proposed.")
    if action == "needs_review":
        proposed = {}
        new_account = None
    elif action != "chow_create":
        for key, value in field_changes.items():
            if key in {"parent_id", "parent_name"}:
                continue
            proposed[key] = value
        if field_changes and category == "confident_match":
            category = "field_correction"
            action = "update_fields"
            confidence = min(confidence, 0.9)
        elif field_changes and action == "no_change":
            action = "update_fields"
    if category == "confident_match":
        care_note = _care_note(facility, account)
        if care_note:
            evidence.append(care_note)
    elif "care_type" not in proposed:
        care_note = _care_note(facility, account)
        if care_note:
            evidence.append(care_note)
    if action == "no_change":
        evidence.append("Name, street, city, state, ZIP, and Bellhaven parent already agree.")
    current = _snapshot(account)
    summary = _summary(category, facility.name, account.get("name") or "")
    return _item(
        category,
        action,
        confidence,
        summary,
        evidence,
        facility,
        account,
        current,
        proposed,
        new_account,
        [{"account_id": other.get("account_id"), "name": other.get("name"), "role": "same building"} for other in historical],
    )


def _historical_item(facility, primary, account, historical) -> ReviewItem:
    rivals = [
        other
        for other in historical
        if other["account_id"] != account["account_id"] and name_score(facility.name, other.get("name") or "") >= NAME_SAME
    ]
    evidence = [
        f"Same building as {facility.name}, which the website currently lists.",
        f"This record is named {account.get('name')} and remains under {account.get('parent_name') or 'no parent'}.",
        "It is not a duplicate. A duplicate must share the normalized name and the same parent.",
        "Parent, status, billing fields, lifetime revenue, and outstanding AR are left as they are.",
    ]
    proposed = {}
    action = "link_chow"
    category = "ownership_change"
    confidence = 0.72
    existing = (account.get("chow_current_account") or "").strip()
    primary_id = primary.get("account_id") or ""
    if not _parent_is_bellhaven(primary):
        action = "needs_review"
        category = "needs_review"
        confidence = 0.5
        evidence.append(
            "The account that matches the website is not under Bellhaven yet, so there is no existing successor id to store."
        )
    elif rivals or (existing and existing != primary_id):
        action = "needs_review"
        category = "needs_review"
        confidence = 0.5
        evidence.append(
            "More than one possible successor exists, or chow_current_account already points somewhere else. "
            "No link is proposed."
        )
    elif existing == primary_id:
        action = "no_change"
        category = "ownership_change"
        evidence.append("chow_current_account already points at the website's current account.")
    else:
        proposed = {"chow_current_account": primary_id}
        evidence.append(
            f"chow_current_account would point at the existing account {primary_id} "
            f"({primary.get('name')}). A new successor account is not created."
        )
    return _item(
        category,
        action,
        confidence,
        f"Prior record at {facility.name}",
        evidence,
        facility,
        account,
        _snapshot(account),
        proposed,
        None,
        [{"account_id": primary_id, "name": primary.get("name"), "role": "current website account"}],
    )


def _duplicate_item(facility, survivor, loser) -> ReviewItem:
    evidence = [
        "These accounts share a normalized name, parent, and building.",
        f"Survivor {survivor.get('account_id')} ({survivor.get('name')}) keeps its billing history.",
        "The other account would become Inactive and duplicate_of_account would store the survivor id.",
        "Lifetime revenue and outstanding AR are not cleared or moved.",
        _survivor_reason(survivor, loser),
    ]
    return _item(
        "duplicate",
        "mark_duplicate",
        0.93,
        f"Duplicate of {survivor.get('name')}",
        evidence,
        facility,
        loser,
        _snapshot(loser),
        {
            "duplicate_of_account": survivor.get("account_id") or "",
            "status": "Inactive",
        },
        None,
        [{"account_id": survivor.get("account_id"), "name": survivor.get("name"), "role": "survivor"}],
    )


def _ambiguous_item(facility, candidates, rejections) -> ReviewItem:
    evidence = [
        "Several CRM accounts share this building, and none is close enough to the website name to choose automatically.",
        "No parent change, duplicate flag, or new account is proposed.",
    ]
    evidence.extend(
        f"{account.get('account_id')} {account.get('name')} ({account.get('parent_name') or 'no parent'}), "
        f"name score {name_score(facility.name, account.get('name') or ''):.0f}."
        for account in candidates
    )
    evidence.extend(rejections)
    return _item(
        "ambiguous",
        "needs_review",
        0.42,
        f"Ambiguous building for {facility.name}",
        evidence,
        facility,
        None,
        {},
        {},
        None,
        [
            {"account_id": account.get("account_id"), "name": account.get("name"), "role": "candidate"}
            for account in candidates
        ],
    )


def _unmatched_facility(facility, accounts, rejections) -> ReviewItem:
    same_city = _same_city_name_hits(facility, accounts)
    if same_city:
        evidence = [
            "A CRM account in the same city has a partly similar name, but the streets do not match.",
            "Name similarity alone is not a match.",
        ]
        evidence.extend(same_city)
        evidence.extend(rejections)
        return _item(
            "ambiguous",
            "needs_review",
            0.4,
            f"Ambiguous name for {facility.name}",
            evidence,
            facility,
            None,
            {},
            {},
            None,
            [],
        )
    evidence = [
        "No CRM account shares the normalized street in this city, and no PO Box record shares the strong name here.",
        "A ZIP-only comparison was not used to call this account missing.",
    ]
    evidence.extend(rejections)
    bellhaven_parent = _bellhaven_parent(accounts)
    if rejections:
        evidence.append(
            "A similarly named account was rejected because the city or state disagrees. "
            "A new account is not proposed until a person confirms these are different places."
        )
        return _item(
            "missing_account",
            "needs_review",
            0.63,
            f"No geographic match for {facility.name}",
            evidence,
            facility,
            None,
            {},
            {},
            None,
            [],
        )
    proposed_create = _new_account(facility, bellhaven_parent) if bellhaven_parent else None
    if proposed_create is None:
        evidence.append("The Bellhaven parent account was not found, so a create payload has no parent id.")
    return _item(
        "missing_account",
        "propose_create" if proposed_create else "needs_review",
        0.78 if proposed_create else 0.5,
        f"No CRM account for {facility.name}",
        evidence,
        facility,
        None,
        {},
        {},
        proposed_create,
        [],
    )


def _stale_item(account, accounts) -> ReviewItem:
    companions = _building_companions(account, accounts)
    others = [other for other in companions if not _parent_is_bellhaven(other)]
    evidence = [
        "This account's parent is Bellhaven, and no website facility was matched to it.",
        "The public directory and outside community links were both searched.",
    ]
    if not others:
        evidence.append(
            "No account under a different parent shares this street and city or ZIP. "
            "A new parent was not chosen."
        )
        note = (
            "Needs Review. This Bellhaven account is not on the current website. "
            "The directory and outside community links were searched. "
            "No other owner shares this street and city or ZIP, so a new parent was not chosen. "
            "Parent, status, billing, lifetime revenue, and outstanding AR were left unchanged."
        )
        return _item(
            "stale_bellhaven",
            "record_note",
            0.48,
            f"Bellhaven account not on the website: {account.get('name')}",
            evidence,
            None,
            account,
            _snapshot(account),
            {"note": note},
            None,
            [],
        )
    evidence.append("Another company has an account at the same building. That is a lead, not a confirmed transfer.")
    evidence.extend(
        f"{other.get('account_id')} {other.get('name')} under {other.get('parent_name') or 'no parent'}."
        for other in others
    )
    revenue = _money(account.get("lifetime_revenue"))
    ar = _money(account.get("outstanding_ar"))
    lead = others[0]
    lead_text = (
        f"{lead.get('account_id')} {lead.get('name')} under {lead.get('parent_name') or 'no parent'}"
    )
    if revenue > 0 and ar > 0:
        evidence.append(
            "Lifetime revenue and outstanding AR are both greater than zero, so this account is not re-parented "
            "and a successor is not created."
        )
        safeguard = (
            "Lifetime revenue and outstanding AR are both greater than zero, so this account was not re-parented "
            "and no successor account was created."
        )
    else:
        evidence.append(
            "The website does not confirm a new owner, so this account is not re-parented even though both balances are not positive."
        )
        safeguard = (
            "The website does not confirm the new owner, so a new parent was not chosen. "
            "Lifetime revenue and outstanding AR were left unchanged."
        )
    note = (
        "Needs Review. This Bellhaven account is not on the current website. "
        f"{lead_text} is at the same building. That is a lead, not a confirmed transfer. "
        f"{safeguard}"
    )
    return _item(
        "needs_review",
        "record_note",
        0.55,
        f"Possible former Bellhaven facility: {account.get('name')}",
        evidence,
        None,
        account,
        _snapshot(account),
        {"note": note},
        None,
        [{"account_id": other.get("account_id"), "name": other.get("name"), "role": "possible other owner"} for other in others],
    )


def _address_cluster(facility: Facility, accounts: list[dict]) -> list[dict]:
    found: dict[str, dict] = {}
    street = normalize_street(facility.street)
    city = normalize_city(facility.city)
    state = normalize_state(facility.state)
    zip_code = normalize_zip(facility.zip_code)
    for account in accounts:
        if is_parent_account(account):
            continue
        relation = _relation(street, city, state, zip_code, facility.name, account)
        if relation:
            found[account["account_id"]] = account
    return list(found.values())


def _relation(street, city, state, zip_code, facility_name, account) -> str | None:
    account_street = normalize_street(account.get("billing_street") or "")
    account_city = normalize_city(account.get("billing_city") or "")
    account_state = normalize_state(account.get("billing_state") or "")
    account_zip = normalize_zip(account.get("billing_zip") or "")
    if street and account_street and street == account_street and city and state and city == account_city and state == account_state:
        return "street_city"
    if street and account_street and street == account_street and zip_code and zip_code == account_zip:
        return "street_zip"
    po_box = is_po_box(account.get("billing_street") or "") or is_po_box(street)
    same_place = city and state and city == account_city and state == account_state
    if po_box and same_place and name_score(facility_name, account.get("name") or "") >= NAME_SAME:
        return "po_box"
    return None


def _rejections(facility, accounts, cluster) -> list[str]:
    clustered = {account["account_id"] for account in cluster}
    notes = []
    for account in accounts:
        if is_parent_account(account) or account.get("account_id") in clustered:
            continue
        score = name_score(facility.name, account.get("name") or "")
        if score < NAME_REJECT:
            continue
        reason = _geo_rejection(facility, account)
        notes.append(
            f"Rejected {account.get('account_id')} {account.get('name')} "
            f"in {account.get('billing_city')}, {account.get('billing_state')} "
            f"(name score {score:.0f}): {reason}."
        )
    return notes


def _geo_rejection(facility, account) -> str:
    if normalize_state(facility.state) != normalize_state(account.get("billing_state") or ""):
        return "different state"
    if normalize_city(facility.city) != normalize_city(account.get("billing_city") or ""):
        return "different city"
    if normalize_street(facility.street) != normalize_street(account.get("billing_street") or ""):
        if is_po_box(account.get("billing_street") or "") or is_po_box(facility.street):
            return "PO Box comparison did not meet the name bar"
        return "different street"
    if normalize_zip(facility.zip_code) != normalize_zip(account.get("billing_zip") or ""):
        return "ZIP differs, but this pair was not rejected for that alone"
    return "geography did not qualify"


def _same_city_name_hits(facility, accounts) -> list[str]:
    notes = []
    for account in accounts:
        if is_parent_account(account):
            continue
        if normalize_city(facility.city) != normalize_city(account.get("billing_city") or ""):
            continue
        if normalize_state(facility.state) != normalize_state(account.get("billing_state") or ""):
            continue
        if normalize_street(facility.street) == normalize_street(account.get("billing_street") or ""):
            continue
        score = name_score(facility.name, account.get("name") or "")
        if score < NAME_AMBIGUOUS:
            continue
        if is_po_box(account.get("billing_street") or "") and score >= NAME_SAME:
            continue
        notes.append(
            f"{account.get('account_id')} {account.get('name')} is at "
            f"{account.get('billing_street')}, {account.get('billing_city')} "
            f"(name score {score:.0f})."
        )
    return notes


def _duplicate_groups(cluster: list[dict]) -> list[list[dict]]:
    groups: dict[tuple, list[dict]] = {}
    for account in cluster:
        key = (
            normalize_name(account.get("name") or ""),
            (account.get("parent_id") or "").strip(),
        )
        groups.setdefault(key, []).append(account)
    return list(groups.values())


def _order_survivors(group: list[dict], facility: Facility) -> list[dict]:
    return sorted(
        group,
        key=lambda account: (
            -_money(account.get("lifetime_revenue")),
            -_money(account.get("outstanding_ar")),
            0 if account.get("status") == "Active" else 1,
            1 if is_po_box(account.get("billing_street") or "") else 0,
            -name_score(facility.name, account.get("name") or ""),
            account.get("account_id") or "",
        ),
    )


def _survivor_reason(survivor, loser) -> str:
    return (
        f"Survivor chosen by higher lifetime revenue ({_money(survivor.get('lifetime_revenue')):.0f} vs "
        f"{_money(loser.get('lifetime_revenue')):.0f}), then outstanding AR, active status, "
        "a physical street over a PO Box, then account id."
    )


def _ambiguous_cluster(facility, survivors) -> bool:
    if len(survivors) <= 1:
        return False
    scores = [name_score(facility.name, account.get("name") or "") for account in survivors]
    return max(scores) < NAME_SAME


def _pick_primary(facility, survivors) -> dict:
    return sorted(
        survivors,
        key=lambda account: (
            name_score(facility.name, account.get("name") or ""),
            1 if _parent_is_bellhaven(account) else 0,
            _money(account.get("lifetime_revenue")),
        ),
    )[-1]


def _field_changes(facility: Facility, account: dict) -> dict:
    changes = {}
    if normalize_name(facility.name) != normalize_name(account.get("name") or ""):
        changes["name"] = facility.name
    if normalize_street(facility.street) != normalize_street(account.get("billing_street") or ""):
        changes["billing_street"] = facility.street
    if normalize_city(facility.city) != normalize_city(account.get("billing_city") or ""):
        changes["billing_city"] = facility.city
    if normalize_state(facility.state) != normalize_state(account.get("billing_state") or ""):
        changes["billing_state"] = facility.state
    if normalize_zip(facility.zip_code) != normalize_zip(account.get("billing_zip") or ""):
        changes["billing_zip"] = facility.zip_code
    mapped = _single_care(facility)
    if mapped and mapped != (account.get("care_type") or ""):
        changes["care_type"] = mapped
    if account.get("status") == "Inactive":
        changes["status"] = "Active"
    return changes


def _single_care(facility: Facility) -> str | None:
    mapped = []
    for offering in facility.care_offerings:
        key = normalize_name(offering)
        if key in CARE_TO_CRM and CARE_TO_CRM[key] not in mapped:
            mapped.append(CARE_TO_CRM[key])
    if len(mapped) == 1:
        return mapped[0]
    return None


def _care_note(facility, account) -> str | None:
    offerings = list(facility.care_offerings)
    if len(offerings) <= 1:
        website = _single_care(facility)
        crm = account.get("care_type") or ""
        if website and website == crm:
            return ""
        if website and website != crm:
            return ""
        return ""
    return (
        "The website lists more than one care offering ("
        + ", ".join(offerings)
        + f"). The CRM care_type is {account.get('care_type') or 'blank'}. "
        "No single replacement is proposed."
    )


def _needs_bellhaven_parent(account, bellhaven_parent) -> bool:
    if bellhaven_parent is None:
        return not _parent_is_bellhaven(account)
    return (account.get("parent_id") or "") != bellhaven_parent.get("account_id")


def _parent_is_bellhaven(account) -> bool:
    return "bellhaven" in normalize_name(account.get("parent_name") or "")


def _bellhaven_parent(accounts) -> dict | None:
    matches = [
        account
        for account in accounts
        if is_parent_account(account) and "bellhaven" in normalize_name(account.get("name") or "")
    ]
    if len(matches) == 1:
        return matches[0]
    return None


def _parent_proposal(parent: dict | None) -> dict:
    if parent is None:
        return {}
    return {"parent_id": parent.get("account_id") or "", "parent_name": parent.get("name") or ""}


def _successor_candidates(account, accounts, bellhaven_parent) -> list[dict]:
    if bellhaven_parent is None:
        return []
    target_id = bellhaven_parent.get("account_id")
    found = []
    for other in _building_companions(account, accounts):
        if other.get("account_id") == account.get("account_id"):
            continue
        if other.get("parent_id") == target_id or _parent_is_bellhaven(other):
            found.append(other)
    return found


def _building_companions(account, accounts) -> list[dict]:
    street = normalize_street(account.get("billing_street") or "")
    city = normalize_city(account.get("billing_city") or "")
    state = normalize_state(account.get("billing_state") or "")
    zip_code = normalize_zip(account.get("billing_zip") or "")
    if not street:
        return []
    companions = []
    for other in accounts:
        if is_parent_account(other) or other.get("account_id") == account.get("account_id"):
            continue
        other_street = normalize_street(other.get("billing_street") or "")
        if not other_street or other_street != street:
            continue
        same_city = city and city == normalize_city(other.get("billing_city") or "") and state == normalize_state(other.get("billing_state") or "")
        same_zip = zip_code and zip_code == normalize_zip(other.get("billing_zip") or "")
        if same_city or same_zip:
            companions.append(other)
    return companions


def _new_account(facility: Facility, parent: dict | None) -> dict | None:
    if parent is None:
        return None
    payload = {
        "name": facility.name,
        "parent_id": parent.get("account_id") or "",
        "parent_name": parent.get("name") or "",
        "billing_street": facility.street,
        "billing_city": facility.city,
        "billing_state": facility.state,
        "billing_zip": facility.zip_code,
        "status": "Active",
        "lifetime_revenue": 0,
        "outstanding_ar": 0,
    }
    care = _single_care(facility)
    if care:
        payload["care_type"] = care
    return payload


def _relation_evidence(facility, account) -> str:
    street = normalize_street(facility.street)
    account_street = normalize_street(account.get("billing_street") or "")
    score = name_score(facility.name, account.get("name") or "")
    if street == account_street and normalize_zip(facility.zip_code) == normalize_zip(account.get("billing_zip") or ""):
        how = "Normalized street and ZIP match"
    elif street == account_street:
        how = "Normalized street, city, and state match. ZIP was not required"
    else:
        how = "A PO Box and the physical street are in the same city and state, and the name is strong"
    return f"{how}. Name score {score:.0f}. CRM account {account.get('account_id')}."


def _successor_evidence(successors) -> list[str]:
    return [
        f"Existing successor candidate {account.get('account_id')} {account.get('name')} "
        f"under {account.get('parent_name') or 'no parent'}."
        for account in successors
    ]


def _snapshot(account: dict) -> dict:
    return {key: account.get(key, "") for key in WATCHED_FIELDS}


def _summary(category: str, facility_name: str, account_name: str) -> str:
    labels = {
        "confident_match": "Confident match",
        "field_correction": "Field correction",
        "ownership_change": "Ownership change",
        "needs_review": "Needs review",
    }
    return f"{labels.get(category, category)}: {facility_name} → {account_name}"


def _item(category, action, confidence, summary, evidence, facility, account, current, proposed, new_account, related) -> ReviewItem:
    source = facility.source_url if facility else ""
    facility_name = facility.name if facility else ""
    account_id = (account or {}).get("account_id") or ""
    account_name = (account or {}).get("name") or ""
    raw = "|".join([category, action, source, account_id, summary])
    item_id = hashlib.sha1(raw.encode()).hexdigest()[:12]
    cleaned = [line for line in evidence if line]
    return ReviewItem(
        item_id=item_id,
        category=category,
        action=action,
        confidence=round(confidence, 2),
        summary=summary,
        evidence=cleaned,
        facility_name=facility_name,
        source_url=source,
        account_id=account_id,
        account_name=account_name,
        current=current,
        proposed=proposed,
        new_account=new_account,
        related=related,
    )


def _money(value) -> float:
    if value in (None, ""):
        return 0.0
    return float(value)
