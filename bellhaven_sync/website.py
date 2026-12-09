"""Read public Bellhaven community pages.

The directory is paginated and does not list every facility. The home page
links at least one community (Findlay) that is absent from the directory, so
discovery is the directory plus any /communities/{slug} link on the home and
about pages.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

_CITY_STATE_ZIP = re.compile(
    r"^(?P<city>.+?),\s*(?P<state>[A-Z]{2})\s+(?P<zip>\d{5}(?:-\d{4})?)$"
)
_PAGE_OF = re.compile(r"Page\s+(\d+)\s+of\s+(\d+)", re.IGNORECASE)
_LISTED_COUNT = re.compile(r"(\d+)\s+communities listed", re.IGNORECASE)


@dataclass(frozen=True)
class Facility:
    name: str
    street: str
    city: str
    state: str
    zip_code: str
    care_offerings: tuple[str, ...]
    source_url: str
    in_directory: bool


@dataclass(frozen=True)
class DirectoryScan:
    slugs: tuple[str, ...]
    stated_count: int | None
    pages_fetched: int


def community_slugs(html: str) -> list[str]:
    """Return community slugs in the order they appear, without duplicates."""
    soup = BeautifulSoup(html, "html.parser")
    slugs: list[str] = []
    seen: set[str] = set()
    for anchor in soup.find_all("a", href=True):
        slug = _slug_from_href(anchor["href"])
        if slug and slug not in seen:
            seen.add(slug)
            slugs.append(slug)
    return slugs


def stated_directory_count(html: str) -> int | None:
    match = _LISTED_COUNT.search(BeautifulSoup(html, "html.parser").get_text(" ", strip=True))
    if not match:
        return None
    return int(match.group(1))


def directory_page_total(html: str) -> int | None:
    match = _PAGE_OF.search(BeautifulSoup(html, "html.parser").get_text(" ", strip=True))
    if not match:
        return None
    return int(match.group(2))


def parse_community_page(html: str, source_url: str, *, in_directory: bool) -> Facility:
    soup = BeautifulSoup(html, "html.parser")
    heading = soup.find("h1")
    name = heading.get_text(" ", strip=True) if heading else ""
    fields = _detail_fields(soup)
    street, city, state, zip_code = _split_address(fields.get("Address", ""))
    offerings = tuple(fields.get("care_offering_list") or ())
    return Facility(
        name=name,
        street=street,
        city=city,
        state=state,
        zip_code=zip_code,
        care_offerings=offerings,
        source_url=source_url,
        in_directory=in_directory,
    )


def scan_directory(fetch_html, base_url: str) -> DirectoryScan:
    """Read each directory page once.

    The site repeats the last page when the page number is too high, so this
    stops at the published page count and also stops if a page repeats.
    """
    base = base_url.rstrip("/")
    collected: list[str] = []
    seen_pages: list[tuple[str, ...]] = []
    stated: int | None = None
    page = 1
    pages_fetched = 0

    while page <= 20:
        url = f"{base}/communities" if page == 1 else f"{base}/communities?page={page}"
        html = fetch_html(url)
        pages_fetched += 1
        slugs = tuple(community_slugs(html))
        if slugs in seen_pages:
            break
        seen_pages.append(slugs)
        for slug in slugs:
            if slug not in collected:
                collected.append(slug)
        if stated is None:
            stated = stated_directory_count(html)
        total_pages = directory_page_total(html)
        if total_pages is not None and page >= total_pages:
            break
        page += 1

    return DirectoryScan(
        slugs=tuple(collected),
        stated_count=stated,
        pages_fetched=pages_fetched,
    )


def scrape_facilities(base_url: str, fetch_html=None) -> tuple[Facility, ...]:
    """Collect every community detail page, including links outside the directory."""
    fetch = fetch_html or _http_get
    base = base_url.rstrip("/")
    directory = scan_directory(fetch, base)
    directory_slugs = set(directory.slugs)
    extra: list[str] = []
    for path in ("/", "/about"):
        for slug in community_slugs(fetch(f"{base}{path}")):
            if slug not in directory_slugs and slug not in extra:
                extra.append(slug)

    facilities: list[Facility] = []
    for slug in (*directory.slugs, *extra):
        source_url = f"{base}/communities/{slug}"
        html = fetch(source_url)
        facilities.append(
            parse_community_page(html, source_url, in_directory=slug in directory_slugs)
        )
    return tuple(facilities)


def _http_get(url: str) -> str:
    response = requests.get(
        url,
        timeout=45,
        headers={"Accept": "text/html", "User-Agent": "BellhavenCRMSync/0.1"},
    )
    response.raise_for_status()
    return response.text


def _slug_from_href(href: str) -> str | None:
    path = urlparse(urljoin("https://placeholder.local", href)).path.strip("/")
    parts = path.split("/")
    if len(parts) == 2 and parts[0] == "communities" and parts[1]:
        return parts[1]
    return None


def _detail_fields(soup: BeautifulSoup) -> dict:
    fields: dict = {}
    for term in soup.find_all("dt"):
        label = term.get_text(" ", strip=True)
        value = term.find_next_sibling("dd")
        if value is None:
            continue
        if label == "Care Offerings":
            badges = [badge.get_text(" ", strip=True) for badge in value.select(".badge")]
            if badges:
                fields["care_offering_list"] = badges
            else:
                text = value.get_text(" ", strip=True)
                fields["care_offering_list"] = [text] if text else []
            continue
        for line_break in value.find_all("br"):
            line_break.replace_with("\n")
        fields[label] = value.get_text("\n", strip=True)
    return fields


def _split_address(raw: str) -> tuple[str, str, str, str]:
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    if not lines:
        return "", "", "", ""
    match = _CITY_STATE_ZIP.match(lines[-1])
    if not match:
        return " ".join(lines), "", "", ""
    street = ", ".join(lines[:-1])
    return street, match.group("city").strip(), match.group("state"), match.group("zip")
