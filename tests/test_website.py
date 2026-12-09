from bellhaven_sync.checks import audit_facilities, compare_names, normalize_name, same_building
from bellhaven_sync.website import (
    DirectoryScan,
    Facility,
    parse_community_page,
    scrape_facilities,
)

FINDLAY = """
<html><body>
<h1>Bellhaven Meadows of Findlay</h1>
<dl class="detail">
  <dt>Address</dt><dd>1800 N Blanchard St<br>Findlay, OH 45840</dd>
  <dt>Care Offerings</dt><dd><span class="badge">Assisted Living</span><span class="badge">Memory Support</span></dd>
  <dt>Administrator</dt><dd>Sam Pruitt</dd>
  <dt>Phone</dt><dd>(231) 533-2969</dd>
</dl>
</body></html>
"""

MAPLEWOOD = """
<html><body>
<h1>Bellhaven of Maplewood</h1>
<dl class="detail">
  <dt>Address</dt><dd>210 Orchard Lane<br>Maplewood, OH 44280</dd>
  <dt>Care Offerings</dt><dd><span class="badge">Assisted Living</span></dd>
</dl>
</body></html>
"""

HOME = """
<html><body>
<a href="/communities">community directory</a>
<a href="/communities/bellhaven-meadows-of-findlay">Bellhaven Meadows of Findlay</a>
</body></html>
"""

ABOUT = "<html><body><p>Founded in 2003.</p></body></html>"

DIRECTORY_PAGE_1 = """
<html><body>
<p>Page 1 of 2 · 2 communities listed</p>
<h3><a href="/communities/bellhaven-of-maplewood">Bellhaven of Maplewood</a></h3>
<a href="/communities?page=2">Next</a>
</body></html>
"""

DIRECTORY_PAGE_2 = """
<html><body>
<p>Page 2 of 2 · 2 communities listed</p>
<h3><a href="/communities/bellhaven-of-goshen">Bellhaven of Goshen</a></h3>
</body></html>
"""

GOSHEN = """
<html><body>
<h1>Bellhaven of Goshen</h1>
<dl class="detail">
  <dt>Address</dt><dd>10 Main St<br>Goshen, IN 46526</dd>
  <dt>Care Offerings</dt><dd><span class="badge">Assisted Living</span></dd>
</dl>
</body></html>
"""

REPEATED_LAST_PAGE = DIRECTORY_PAGE_2


def test_community_page_splits_address_and_keeps_every_care_offering():
    facility = parse_community_page(
        FINDLAY,
        "https://example.test/communities/bellhaven-meadows-of-findlay",
        in_directory=False,
    )
    assert facility.name == "Bellhaven Meadows of Findlay"
    assert facility.street == "1800 N Blanchard St"
    assert facility.city == "Findlay"
    assert facility.state == "OH"
    assert facility.zip_code == "45840"
    assert facility.care_offerings == ("Assisted Living", "Memory Support")
    assert facility.in_directory is False


def test_scraper_includes_a_homepage_link_missing_from_the_directory():
    pages = {
        "https://example.test/communities": DIRECTORY_PAGE_1,
        "https://example.test/communities?page=2": DIRECTORY_PAGE_2,
        "https://example.test/communities?page=3": REPEATED_LAST_PAGE,
        "https://example.test/": HOME,
        "https://example.test/about": ABOUT,
        "https://example.test/communities/bellhaven-of-maplewood": MAPLEWOOD,
        "https://example.test/communities/bellhaven-of-goshen": GOSHEN,
        "https://example.test/communities/bellhaven-meadows-of-findlay": FINDLAY,
    }
    fetched = []

    def fetch(url):
        fetched.append(url)
        return pages[url]

    facilities = scrape_facilities("https://example.test", fetch)
    names = [facility.name for facility in facilities]
    assert names == [
        "Bellhaven of Maplewood",
        "Bellhaven of Goshen",
        "Bellhaven Meadows of Findlay",
    ]
    assert facilities[-1].in_directory is False
    assert "https://example.test/communities?page=3" not in fetched


def test_audit_flags_missing_fields_and_duplicate_names():
    first = Facility(
        name="Amberly Manor",
        street="1 Main",
        city="Hudson",
        state="OH",
        zip_code="44236",
        care_offerings=("Assisted Living",),
        source_url="https://example.test/communities/amberly-manor",
        in_directory=True,
    )
    duplicate = Facility(
        name="Amberly Manor",
        street="1 Main",
        city="Hudson",
        state="OH",
        zip_code="44236",
        care_offerings=("Assisted Living",),
        source_url="https://example.test/communities/amberly-manor-2",
        in_directory=True,
    )
    incomplete = Facility(
        name="Mystery Place",
        street="",
        city="",
        state="",
        zip_code="",
        care_offerings=(),
        source_url="https://example.test/communities/mystery",
        in_directory=False,
    )
    directory = DirectoryScan(slugs=("amberly-manor", "amberly-manor-2"), stated_count=2, pages_fetched=1)
    audit = audit_facilities((first, duplicate, incomplete), directory)
    assert audit["facility_count"] == 3
    assert audit["complete_count"] == 2
    assert audit["duplicate_names"]
    assert audit["duplicate_addresses"]
    assert audit["outside_directory"][0]["name"] == "Mystery Place"
    assert audit["missing_fields"][0]["missing"] == ["street", "city", "state", "zip_code", "care_offerings"]
    assert audit["directory_count_matches_stated"] is True


def test_name_comparison_skips_parent_accounts_and_spots_a_city_mismatch():
    facility = Facility(
        name="Amberly Manor",
        street="4390 Darrow Rd",
        city="Hudson",
        state="OH",
        zip_code="44236",
        care_offerings=("Assisted Living",),
        source_url="https://example.test/communities/amberly-manor",
        in_directory=True,
    )
    accounts = [
        {"name": "Bellhaven Senior Living (Parent Account)", "billing_city": "", "billing_state": ""},
        {"name": "Amberly Manor", "billing_city": "Colorado Springs", "billing_state": "CO"},
        {"name": "Bellhaven of Owosso", "billing_city": "Owosso", "billing_state": "MI"},
        {"name": "Bellhaven of Owosso", "billing_city": "Owosso", "billing_state": "MI"},
        {"name": "Only In CRM", "billing_city": "Lima", "billing_state": "OH"},
    ]
    gaps = compare_names((facility,), accounts)
    assert gaps["website_only_names"] == []
    assert "Only In CRM" in gaps["crm_only_names"]
    assert "Bellhaven Senior Living (Parent Account)" not in gaps["crm_only_names"]
    assert gaps["same_name_different_city"][0]["website_city"] == "Hudson, OH"
    assert gaps["duplicate_crm_names"][0]["count"] == 2
    assert normalize_name("Rehabilitation & Nursing") == "rehabilitation and nursing"


def test_same_building_treats_street_abbreviations_as_one_address():
    facility = Facility(
        name="Bellhaven Willow Creek",
        street="8060 Willow Creek Ln",
        city="Portage",
        state="MI",
        zip_code="49024",
        care_offerings=("Memory Support",),
        source_url="https://example.test/communities/bellhaven-willow-creek",
        in_directory=True,
    )
    accounts = [
        {
            "name": "Sunny Acres Retirement Home",
            "billing_street": "8060 Willow Creek Lane",
            "billing_zip": "49024",
        }
    ]
    overlaps = same_building((facility,), accounts)
    assert overlaps[0]["names_differ"] is True
    assert overlaps[0]["crm_names"] == ["Sunny Acres Retirement Home"]
