"""Completeness checks for scraped facilities and a first look at CRM gaps.

Name comparison is exact after light cleanup (case, spacing, and "&").
It is not a fuzzy match.
"""

from __future__ import annotations

import re
from collections import Counter

from bellhaven_sync.website import DirectoryScan, Facility

REQUIRED_FIELDS = ("name", "street", "city", "state", "zip_code", "care_offerings", "source_url")


def normalize_name(name: str) -> str:
    cleaned = name.lower().replace("&", " and ")
    cleaned = re.sub(r"[^a-z0-9]+", " ", cleaned)
    return " ".join(cleaned.split())


_STREET_TOKENS = {
    "street": "st",
    "avenue": "ave",
    "drive": "dr",
    "lane": "ln",
    "road": "rd",
    "boulevard": "blvd",
    "court": "ct",
    "place": "pl",
    "north": "n",
    "south": "s",
    "east": "e",
    "west": "w",
    "northwest": "nw",
    "northeast": "ne",
    "southwest": "sw",
    "southeast": "se",
}


def normalize_street(street: str) -> str:
    """Fold common address words so 'West' and 'W' compare as the same street."""
    text = (street or "").lower().replace("&", " and ")
    text = re.sub(r"\bp\.?\s*o\.?\s+box\b", "po box", text)
    tokens = re.sub(r"[^a-z0-9]+", " ", text).split()
    folded = [_STREET_TOKENS.get(token, token) for token in tokens]
    return " ".join(folded)


def normalize_city(city: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", (city or "").lower()).split())


def normalize_state(state: str) -> str:
    return (state or "").strip().upper()


def normalize_zip(zip_code: str) -> str:
    digits = re.sub(r"\D", "", zip_code or "")
    return digits[:5]


def is_po_box(street: str) -> bool:
    text = (street or "").lower()
    text = re.sub(r"\bp\.?\s*o\.?\s+box\b", "po box", text)
    return "po box" in text


def normalize_address(street: str, zip_code: str) -> str:
    return f"{normalize_street(street)}|{normalize_zip(zip_code)}"


def is_parent_account(account: dict) -> bool:
    return "(parent account)" in (account.get("name") or "").lower()


def audit_facilities(facilities: list[Facility] | tuple[Facility, ...], directory: DirectoryScan | None = None) -> dict:
    missing = []
    for facility in facilities:
        blank = []
        for field_name in REQUIRED_FIELDS:
            value = getattr(facility, field_name)
            if value in ("", None, ()):
                blank.append(field_name)
        if blank:
            missing.append({"source_url": facility.source_url, "name": facility.name, "missing": blank})

    name_groups: dict[str, list[str]] = {}
    address_groups: dict[str, list[str]] = {}
    url_counts = Counter(facility.source_url for facility in facilities)
    for facility in facilities:
        name_groups.setdefault(normalize_name(facility.name), []).append(facility.source_url)
        address_groups.setdefault(
            normalize_address(facility.street, facility.zip_code), []
        ).append(facility.name)

    duplicate_names = [
        {"name_key": key, "source_urls": urls}
        for key, urls in name_groups.items()
        if key and len(urls) > 1
    ]
    duplicate_addresses = [
        {"address_key": key, "names": names}
        for key, names in address_groups.items()
        if key != "|" and len(names) > 1
    ]
    duplicate_urls = sorted(url for url, count in url_counts.items() if count > 1)
    outside = [
        {"name": facility.name, "source_url": facility.source_url}
        for facility in facilities
        if not facility.in_directory
    ]

    stated = directory.stated_count if directory else None
    directory_slug_count = len(directory.slugs) if directory else sum(1 for f in facilities if f.in_directory)
    return {
        "facility_count": len(facilities),
        "directory_count": directory_slug_count,
        "stated_directory_count": stated,
        "directory_count_matches_stated": stated is None or stated == directory_slug_count,
        "outside_directory": outside,
        "missing_fields": missing,
        "duplicate_names": duplicate_names,
        "duplicate_addresses": duplicate_addresses,
        "duplicate_urls": duplicate_urls,
        "complete_count": len(facilities) - len(missing),
    }


def compare_names(facilities: list[Facility] | tuple[Facility, ...], accounts: list[dict]) -> dict:
    """Exact-name gaps between public facilities and non-parent CRM accounts."""
    facility_by_key: dict[str, Facility] = {}
    for facility in facilities:
        facility_by_key.setdefault(normalize_name(facility.name), facility)

    account_by_key: dict[str, list[dict]] = {}
    for account in accounts:
        if is_parent_account(account):
            continue
        account_by_key.setdefault(normalize_name(account.get("name") or ""), []).append(account)

    only_website = []
    for key, facility in facility_by_key.items():
        if key not in account_by_key:
            only_website.append(facility.name)

    only_crm = []
    duplicate_crm_names = []
    same_name_different_city = []
    for key, group in account_by_key.items():
        if len(group) > 1:
            duplicate_crm_names.append(
                {
                    "name": group[0].get("name"),
                    "count": len(group),
                    "cities": [f"{a.get('billing_city')}, {a.get('billing_state')}" for a in group],
                }
            )
        facility = facility_by_key.get(key)
        if facility is None:
            only_crm.append(group[0].get("name"))
            continue
        cities = {(a.get("billing_city") or "").strip().lower() for a in group}
        if facility.city.strip().lower() not in cities:
            same_name_different_city.append(
                {
                    "name": facility.name,
                    "website_city": f"{facility.city}, {facility.state}",
                    "crm_cities": [f"{a.get('billing_city')}, {a.get('billing_state')}" for a in group],
                }
            )

    return {
        "website_only_names": sorted(only_website),
        "crm_only_names": sorted(only_crm),
        "duplicate_crm_names": duplicate_crm_names,
        "same_name_different_city": same_name_different_city,
    }


def same_building(facilities: list[Facility] | tuple[Facility, ...], accounts: list[dict]) -> list[dict]:
    """Facilities and CRM accounts that share a normalized street and ZIP.

    A shared building does not by itself prove the records are the same community.
    It is a discrepancy to review when the names differ.
    """
    by_address: dict[str, list[dict]] = {}
    for account in accounts:
        if is_parent_account(account):
            continue
        key = normalize_address(account.get("billing_street") or "", account.get("billing_zip") or "")
        if key == "|":
            continue
        by_address.setdefault(key, []).append(account)

    overlaps = []
    for facility in facilities:
        key = normalize_address(facility.street, facility.zip_code)
        matches = by_address.get(key, [])
        if not matches:
            continue
        overlaps.append(
            {
                "website_name": facility.name,
                "website_address": f"{facility.street}, {facility.city}, {facility.state} {facility.zip_code}",
                "crm_names": [account.get("name") for account in matches],
                "names_differ": any(
                    normalize_name(account.get("name") or "") != normalize_name(facility.name)
                    for account in matches
                ),
            }
        )
    return overlaps
