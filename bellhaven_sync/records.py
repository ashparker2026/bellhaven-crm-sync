"""Load the saved website extract and CRM extract from the gitignored private folder."""

from __future__ import annotations

import json
from pathlib import Path

from bellhaven_sync.website import Facility

ROOT = Path(__file__).resolve().parent.parent
PRIVATE = ROOT / "private"


def save_records(facilities, accounts, private_dir: Path | None = None) -> None:
    """Write a finished website extract and CRM extract. Callers must finish both reads first."""
    folder = private_dir or PRIVATE
    folder.mkdir(parents=True, exist_ok=True)
    facility_rows = [
        {
            "name": facility.name,
            "street": facility.street,
            "city": facility.city,
            "state": facility.state,
            "zip_code": facility.zip_code,
            "care_offerings": list(facility.care_offerings),
            "source_url": facility.source_url,
            "in_directory": facility.in_directory,
        }
        for facility in facilities
    ]
    (folder / "website_facilities.json").write_text(json.dumps(facility_rows, indent=2), encoding="utf-8")
    (folder / "accounts.json").write_text(json.dumps(list(accounts), indent=2), encoding="utf-8")


def load_saved_records(private_dir: Path | None = None) -> tuple[list[Facility], list[dict]]:
    folder = private_dir or PRIVATE
    facilities_path = folder / "website_facilities.json"
    accounts_path = folder / "accounts.json"
    if not facilities_path.is_file() or not accounts_path.is_file():
        raise FileNotFoundError(
            "Saved facilities or accounts are missing from private/. Run a read-only collection first."
        )
    raw_facilities = json.loads(facilities_path.read_text(encoding="utf-8"))
    accounts = json.loads(accounts_path.read_text(encoding="utf-8"))
    facilities = [
        Facility(
            name=row["name"],
            street=row["street"],
            city=row["city"],
            state=row["state"],
            zip_code=row["zip_code"],
            care_offerings=tuple(row.get("care_offerings") or ()),
            source_url=row["source_url"],
            in_directory=bool(row.get("in_directory")),
        )
        for row in raw_facilities
    ]
    return facilities, accounts
