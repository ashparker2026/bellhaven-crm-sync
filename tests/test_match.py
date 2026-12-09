from bellhaven_sync.match import build_review_items, parent_change_action
from bellhaven_sync.records import load_saved_records
from bellhaven_sync.website import Facility


PARENT = {
    "account_id": "P-BELL",
    "name": "Bellhaven Senior Living (Parent Account)",
    "parent_id": "",
    "parent_name": "",
    "billing_street": "",
    "billing_city": "",
    "billing_state": "",
    "billing_zip": "",
    "care_type": "",
    "status": "Active",
    "lifetime_revenue": 0,
    "outstanding_ar": 0,
    "chow_current_account": "",
    "duplicate_of_account": "",
}


def facility(name, street, city, state, zip_code, care=("Assisted Living",), url=None):
    slug = name.lower().replace(" ", "-")
    return Facility(
        name=name,
        street=street,
        city=city,
        state=state,
        zip_code=zip_code,
        care_offerings=tuple(care),
        source_url=url or f"https://example.test/communities/{slug}",
        in_directory=True,
    )


def account(account_id, name, street, city, state, zip_code, parent_name="", parent_id="", **extra):
    row = {
        "account_id": account_id,
        "name": name,
        "parent_id": parent_id,
        "parent_name": parent_name,
        "billing_street": street,
        "billing_city": city,
        "billing_state": state,
        "billing_zip": zip_code,
        "care_type": "Assisted Living",
        "status": "Active",
        "lifetime_revenue": 0,
        "outstanding_ar": 0,
        "chow_current_account": "",
        "duplicate_of_account": "",
    }
    row.update(extra)
    return row


def by_facility(items, name):
    return [item for item in items if item.facility_name == name]


def test_parent_change_safeguard_matrix():
    rich = {"lifetime_revenue": 10, "outstanding_ar": 5}
    quiet = {"lifetime_revenue": 10, "outstanding_ar": 0}
    assert parent_change_action(rich, successor_exists=False) == "chow_create"
    assert parent_change_action(rich, successor_exists=True) == "needs_review"
    assert parent_change_action(quiet, successor_exists=False) == "reparent"


def test_name_alone_does_not_match_across_geography():
    amberly = facility("Amberly Manor", "4390 Darrow Rd", "Hudson", "OH", "44236")
    colorado = account(
        "CO-1",
        "Amberly Manor",
        "918 S Nevada Ave",
        "Colorado Springs",
        "CO",
        "80903",
        parent_name="Juniper Point Healthcare (Parent Account)",
        parent_id="P-JUN",
    )
    items = build_review_items([amberly], [PARENT, colorado])
    assert items[0].category == "missing_account"
    assert items[0].action == "needs_review"
    assert items[0].account_id == ""
    assert items[0].new_account is None
    assert any("different state" in line for line in items[0].evidence)


def test_same_city_different_street_stays_ambiguous():
    union = facility("Bellhaven at Union Square", "118 Union Square Dr", "New Albany", "OH", "43054")
    other = account(
        "U-1",
        "Union Square Senior Living",
        "240 Market St",
        "New Albany",
        "OH",
        "43054",
        parent_name="Juniper Point Healthcare (Parent Account)",
        parent_id="P-JUN",
    )
    items = build_review_items([union], [PARENT, other])
    assert items[0].category == "ambiguous"
    assert items[0].proposed == {}
    assert "240 Market St" in " ".join(items[0].evidence)


def test_zip_mismatch_and_po_box_are_field_corrections():
    portsmouth = facility("Bellhaven of Portsmouth", "2222 Gallia St", "Portsmouth", "OH", "45662")
    ashtabula = facility("Bellhaven of Ashtabula", "3156 W Prospect Rd", "Ashtabula", "OH", "44004")
    accounts = [
        PARENT,
        account(
            "P-1",
            "Bellhaven of Portsmouth",
            "2222 Gallia St",
            "Portsmouth",
            "OH",
            "45626",
            parent_name=PARENT["name"],
            parent_id=PARENT["account_id"],
        ),
        account(
            "A-1",
            "Bellhaven of Ashtabula",
            "PO Box 517",
            "Ashtabula",
            "OH",
            "44005",
            parent_name=PARENT["name"],
            parent_id=PARENT["account_id"],
        ),
    ]
    items = build_review_items([portsmouth, ashtabula], accounts)
    port = by_facility(items, "Bellhaven of Portsmouth")[0]
    ashta = by_facility(items, "Bellhaven of Ashtabula")[0]
    assert port.category == "field_correction"
    assert port.proposed["billing_zip"] == "45662"
    assert "lifetime_revenue" not in port.proposed
    assert ashta.category == "field_correction"
    assert ashta.proposed["billing_street"] == "3156 W Prospect Rd"
    assert ashta.account_id == "A-1"


def test_duplicate_keeps_money_and_historical_owner_is_not_a_duplicate():
    owosso = facility("Bellhaven of Owosso", "1120 W Main St", "Owosso", "MI", "48867")
    clinton = facility("Bellhaven of Port Clinton", "1420 Harbor Point Dr", "Port Clinton", "OH", "43452")
    accounts = [
        PARENT,
        account(
            "O-2",
            "Bellhaven of Owosso",
            "1120 West Main Street",
            "Owosso",
            "MI",
            "48867",
            parent_name=PARENT["name"],
            parent_id=PARENT["account_id"],
            lifetime_revenue=0,
        ),
        account(
            "O-1",
            "Bellhaven of Owosso",
            "1120 W Main St",
            "Owosso",
            "MI",
            "48867",
            parent_name=PARENT["name"],
            parent_id=PARENT["account_id"],
            lifetime_revenue=50,
            outstanding_ar=0,
        ),
        account(
            "C-1",
            "Bellhaven of Port Clinton",
            "1420 Harbor Point Dr",
            "Port Clinton",
            "OH",
            "43452",
            parent_name=PARENT["name"],
            parent_id=PARENT["account_id"],
        ),
        account(
            "H-1",
            "Harborview Nursing & Rehab of Port Clinton",
            "1420 Harbor Point Dr",
            "Port Clinton",
            "OH",
            "43452",
            parent_name="Harborview Care Group (Parent Account)",
            parent_id="P-HAR",
            lifetime_revenue=80,
            outstanding_ar=20,
        ),
    ]
    items = build_review_items([owosso, clinton], accounts)
    duplicate = next(item for item in items if item.category == "duplicate")
    assert duplicate.account_id == "O-2"
    assert duplicate.proposed == {"duplicate_of_account": "O-1", "status": "Inactive"}
    assert "lifetime_revenue" not in duplicate.proposed
    assert duplicate.current["lifetime_revenue"] == 0
    harbor = next(item for item in items if item.account_id == "H-1")
    assert harbor.category == "ownership_change"
    assert harbor.action == "link_chow"
    assert harbor.proposed == {"chow_current_account": "C-1"}
    assert "duplicate_of_account" not in harbor.proposed
    assert harbor.proposed.get("parent_id") is None
    assert harbor.current["lifetime_revenue"] == 80


def test_chow_create_preserves_original_when_both_balances_are_positive():
    place = facility("Bellhaven of Tiffin", "1 Main St", "Tiffin", "OH", "44883", care=("Short-Term Rehabilitation & Nursing",))
    original = account(
        "T-1",
        "Cedar Trail of Tiffin",
        "1 Main St",
        "Tiffin",
        "OH",
        "44883",
        parent_name="Cedar Trail Communities (Parent Account)",
        parent_id="P-CED",
        lifetime_revenue=84000,
        outstanding_ar=12400,
        care_type="Skilled Nursing",
    )
    items = build_review_items([place], [PARENT, original])
    item = by_facility(items, "Bellhaven of Tiffin")[0]
    assert item.action == "chow_create"
    assert item.category == "ownership_change"
    assert item.proposed == {"chow_current_account": "(new account id after an approved create)"}
    assert item.current["parent_id"] == "P-CED"
    assert item.current["lifetime_revenue"] == 84000
    assert item.new_account["parent_id"] == "P-BELL"
    assert item.new_account["lifetime_revenue"] == 0
    assert item.new_account["name"] == "Bellhaven of Tiffin"


def test_existing_successor_blocks_another_create():
    place = facility("Bellhaven Healthcare Centre of Ashland", "1631 Claremont Ave", "Ashland", "OH", "44805")
    original = account(
        "Z-1",
        "Bellhaven Health Care Center of Ashland",
        "1631 Claremont Avenue",
        "Ashland",
        "OH",
        "44805",
        parent_name="Cedar Trail Communities (Parent Account)",
        parent_id="P-CED",
        lifetime_revenue=84000,
        outstanding_ar=12400,
    )
    # Another Bellhaven-owned account is already at this building.
    occupant = account(
        "Z-2",
        "Sunny Acres of Ashland",
        "1631 Claremont Ave",
        "Ashland",
        "OH",
        "44805",
        parent_name=PARENT["name"],
        parent_id=PARENT["account_id"],
    )
    items = build_review_items([place], [PARENT, original, occupant])
    assert [item for item in items if item.action == "chow_create" or item.new_account] == []
    original_item = next(item for item in items if item.account_id == "Z-1")
    assert original_item.action == "needs_review"
    assert original_item.proposed == {}
    assert original_item.current["lifetime_revenue"] == 84000


def test_blank_parent_with_only_revenue_is_a_direct_reparent():
    findlay = facility(
        "Bellhaven Meadows of Findlay",
        "1800 N Blanchard St",
        "Findlay",
        "OH",
        "45840",
        care=("Assisted Living", "Memory Support"),
        url="https://example.test/communities/bellhaven-meadows-of-findlay",
    )
    row = account(
        "F-1",
        "Bellhaven Meadows of Findlay",
        "1800 N Blanchard St",
        "Findlay",
        "OH",
        "45840",
        lifetime_revenue=22000,
        outstanding_ar=0,
    )
    item = build_review_items([findlay], [PARENT, row])[0]
    assert item.category == "field_correction"
    assert item.action == "reparent"
    assert item.proposed["parent_id"] == "P-BELL"
    assert "lifetime_revenue" not in item.proposed
    assert "outstanding_ar" not in item.proposed
    assert "care_type" not in item.proposed


def test_saved_extract_handles_the_named_cases():
    facilities, accounts = load_saved_records()
    items = build_review_items(facilities, accounts)
    facility_names = {facility.name for facility in facilities}
    covered = {item.facility_name for item in items if item.facility_name}
    assert facility_names <= covered

    def facility_item(name):
        return next(item for item in items if item.facility_name == name and item.category != "ownership_change")

    amberly = facility_item("Amberly Manor")
    assert amberly.category == "missing_account"
    assert amberly.account_id == ""
    assert any("Colorado Springs" in line for line in amberly.evidence)

    union = facility_item("Bellhaven at Union Square")
    assert union.category == "ambiguous"
    assert union.account_id == ""

    carlisle = facility_item("Bellhaven of Carlisle")
    assert carlisle.category == "missing_account"
    assert carlisle.account_id == ""
    assert any("New Carlisle" in line for line in carlisle.evidence)

    new_carlisle = facility_item("Bellhaven of New Carlisle")
    assert new_carlisle.account_id
    assert new_carlisle.category in {"confident_match", "field_correction"}

    assert facility_item("Bellhaven of Portsmouth").category == "field_correction"
    assert facility_item("Bellhaven of Portsmouth").proposed.get("billing_zip") == "45662"
    assert facility_item("Bellhaven of Ashtabula").proposed.get("billing_street") == "3156 W Prospect Rd"
    assert facility_item("Bellhaven of Batavia").category == "missing_account"

    owosso = [item for item in items if item.account_name == "Bellhaven of Owosso" and item.category == "duplicate"]
    assert len(owosso) == 1
    assert owosso[0].proposed["status"] == "Inactive"
    assert "lifetime_revenue" not in owosso[0].proposed

    findlay = facility_item("Bellhaven Meadows of Findlay")
    assert findlay.account_id
    assert findlay.category == "field_correction"

    sandusky = [item for item in items if item.account_name == "Bellhaven of Sandusky"]
    assert len(sandusky) == 1
    assert sandusky[0].category == "needs_review"
    assert sandusky[0].action == "record_note"
    assert set(sandusky[0].proposed) == {"note"}
    assert "not a confirmed transfer" in sandusky[0].proposed["note"]
    assert "no successor account was created" in sandusky[0].proposed["note"]
    assert sandusky[0].new_account is None
    assert sandusky[0].current["lifetime_revenue"] > 0
    assert sandusky[0].current["outstanding_ar"] > 0
    assert any("Millstone" in line for line in sandusky[0].evidence)

    harbor = next(item for item in items if "Harborview Nursing" in item.account_name)
    assert harbor.category == "ownership_change"
    assert "duplicate_of_account" not in harbor.proposed

    creates = [item for item in items if item.action == "chow_create"]
    for item in creates:
        assert set(item.proposed) == {"chow_current_account"}
        assert item.current["lifetime_revenue"] > 0
        assert item.current["outstanding_ar"] > 0

    for item in items:
        if item.category != "stale_bellhaven":
            continue
        assert item.action == "record_note"
        assert set(item.proposed) == {"note"}
        assert "new parent was not chosen" in item.proposed["note"]
        assert item.new_account is None
        assert "parent_id" not in item.proposed
        assert "lifetime_revenue" not in item.proposed


def test_stale_account_without_another_owner_records_a_note_only():
    leftover = account(
        "A-1",
        "Bellhaven of Coldwater",
        "1 Main St",
        "Coldwater",
        "MI",
        "49036",
        parent_name=PARENT["name"],
        parent_id="P-BELL",
        lifetime_revenue=1000,
        outstanding_ar=0,
    )
    item = build_review_items([], [PARENT, leftover])[0]
    assert item.category == "stale_bellhaven"
    assert item.action == "record_note"
    assert set(item.proposed) == {"note"}
    assert "new parent was not chosen" in item.proposed["note"]
    assert item.new_account is None
    assert item.current["lifetime_revenue"] == 1000


def test_stale_account_does_not_guess_a_new_owner_when_both_balances_are_positive():
    leftover = account(
        "A-1",
        "Bellhaven of Alliance",
        "100 State St",
        "Alliance",
        "OH",
        "44601",
        parent_name=PARENT["name"],
        parent_id="P-BELL",
        lifetime_revenue=4000,
        outstanding_ar=250,
    )
    other = account(
        "B-1",
        "Millstone Care of Alliance",
        "100 State Street",
        "Alliance",
        "OH",
        "44601",
        parent_name="Millstone Senior Living (Parent Account)",
        parent_id="P-MILL",
    )
    items = build_review_items([], [PARENT, leftover, other])
    item = next(row for row in items if row.account_id == "A-1")
    assert item.category == "needs_review"
    assert item.action == "record_note"
    assert set(item.proposed) == {"note"}
    assert "not a confirmed transfer" in item.proposed["note"]
    assert "no successor account was created" in item.proposed["note"]
    assert item.new_account is None
    assert item.current["lifetime_revenue"] == 4000
    assert item.current["outstanding_ar"] == 250
    assert [row for row in items if row.action in {"reparent", "chow_create"}] == []
