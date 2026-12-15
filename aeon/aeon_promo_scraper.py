#!/usr/bin/env python3
"""
AEON Thailand Promotion Page Scraper
====================================
Scrapes https://www.aeon.co.th/aeon/promotions/ and extracts, for every promo
card (<a class="package">) on the page:
    - id           (namespaced id derived from the link slug, e.g. "aeon_e564eb";
                     AEON has no native numeric id, so the namespaced id is the
                     dedup key)
    - post_id      (synthetic — AEON exposes no native id; a stable short hash
                     of the promo link, matching the namespaced id's tail)
    - site         ("aeon")
    - category      (Thai category name, e.g. "บัตรเครดิตอิออน")
    - category_slugs (the site's own filter key, e.g. ["credit-card"])
    - title      (promo headline from .package__content-heading)
    - date_range (raw display text of the ระยะเวลา field)
    - date_start (validity start date, ISO format; None if not parseable)
    - date_end   (validity end date, ISO format; None if open-ended/not parseable)
    - link       (URL to the promo detail page)
    - image      (banner image URL, absolute)
    - scraped_at (timestamp the page was scraped, GMT+7)

With --details, also includes:
    - published_at (None — not exposed by AEON)
    - modified_at  (None — not exposed by AEON)
    - terms        (list joining the listing-card body and the detail-page body,
                    each as {label, text} with label "card"/"detail")

Built on shared.PromotionScraper — only the site-specific fetch/extract/build
logic lives here; dedup, output paths, and the CLI come from the base class.

Requirements:
    pip install requests beautifulsoup4 lxml

Usage:
    python aeon_promo_scraper.py
        writes raw/<today>/promos.json (auto-created, dated per run)
    python aeon_promo_scraper.py --details
        writes raw/<today>/promos_with_details.json (adds terms text)
    python aeon_promo_scraper.py --format csv
    python aeon_promo_scraper.py --out somewhere/else.json
    python aeon_promo_scraper.py --url https://www.aeon.co.th/aeon/promotions/

Notes:
    - AEON's promotion page is server-rendered HTML (Liferay/dotCMS-style), not
      a JSON app — so this scrapes the DOM like TrueMoney, not __NEXT_DATA__.
    - All 6 promo categories (credit card, cash card, personal loan, purpose
      loan, hire purchase, insurance) live on the single /promotions/ page,
      each wrapped in a <form id="{hash}"> matching a keyGroup() filter call.
    - Dates are full-name Thai Buddhist-era strings (e.g. "1 กรกฎาคม 2569 –
      31 ธันวาคม 2569"), parsed by shared.date_parser.parse_thai_date_range_full.
    - --details adds one request per promo to fetch its detail page's full
      terms text (div.newDetails); slow (~3.5 min for 171 promos). Off by default.
    - This is a live marketing page; content changes frequently.
"""

import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from shared.base import PromotionScraper
from shared.common import fetch_html as _fetch_html, session_get
from shared.date_parser import parse_thai_date_range_full
from shared.detail_fetcher import clean_terms_text
from shared.output import SITE_CODES, content_block, make_site_id, number_blocks, post_id_from_link

DEFAULT_URL = "https://www.aeon.co.th/aeon/promotions/"
SITE_NAME = "aeon"
SITE_CODE = SITE_CODES[SITE_NAME]

# The 6 AEON promo categories are a fixed, locked set. keyGroup(hash, slug)
# calls in the page tie each section <form id="{hash}"> to one of these slugs;
# the human-readable Thai name is not reliably in the DOM, so map it here.
AEON_CATEGORIES = {
    "credit-card": "บัตรเครดิตอิออน",
    "cash-card": "บัตรกดเงินสดอิออน",
    "personal-loan": "สินเชื่อส่วนบุคคล",
    "purpose-loan": "สินเชื่อผ่อนชำระ",
    "hire-purchase": "สินเชื่อเช่าซื้อ",
    "insurance": "ประกันภัย",
}

KEYGROUP_RE = re.compile(r"keyGroup\('([^']+)',\s*'([^']+)'\)")
PERIOD_LABEL = "ระยะเวลา"

# Full terms live on each promo's own detail page (div.newDetails), not on the
# listing card. Fetching them therefore costs one extra request per promo.
DETAIL_TERMS_SELECTOR = "div.newDetails"
DETAIL_CONCURRENCY = 8


def fetch_html(url: str) -> str:
    # AEON's pages are larger/slower than the other sites, so allow a longer timeout.
    # AEON 403s the Apify datacenter pool (since 2026-12-04), so the listing goes
    # through a Thai residential IP. Detail pages stay on the datacenter pool
    # (session_get default): they are many small requests, and residential is billed per GB.
    return _fetch_html(url, timeout=30, thai_ip=True)


def promo_link(package) -> str:
    """Build a promo's absolute detail URL, or '' when the card has no link."""
    href = package.get("href", "")
    return urljoin(DEFAULT_URL, href) if href else ""


def build_form_category_map(html: str) -> dict:
    """Map each section <form id="{hash}"> to its category slug via keyGroup() calls."""
    return {form_id: slug for form_id, slug in KEYGROUP_RE.findall(html)}


def extract_field(package, label: str) -> str | None:
    """Extract the text following a <strong>{label} :</strong> up to the next <strong>."""
    for strong in package.find_all("strong"):
        if label in strong.get_text():
            parts = []
            for sib in strong.next_siblings:
                if getattr(sib, "name", None) == "strong":
                    break
                text = sib.get_text(" ", strip=True) if hasattr(sib, "get_text") else str(sib).strip()
                if text:
                    parts.append(text)
            return " ".join(parts).strip() or None
    return None


def fetch_terms(link: str) -> str | None:
    """Fetch a promo's detail page and return its full terms text.

    AEON renders the complete terms (ข้อกำหนดและเงื่อนไข, reward tables, fine
    print) inside div.newDetails on the detail page — none of it is on the
    listing card. This is one extra HTTP request per promo. Returns None if the
    request fails or the container is absent.
    """
    if not link:
        return None
    try:
        resp = session_get(link, timeout=20)
        resp.raise_for_status()
    except requests.RequestException:
        return None
    resp.encoding = resp.apparent_encoding
    soup = BeautifulSoup(resp.text, "lxml")
    container = soup.select_one(DETAIL_TERMS_SELECTOR)
    if container is None:
        return None
    return clean_terms_text(container.get_text(" ", strip=True))


def extract_card_body(package) -> str | None:
    """Extract the listing-card body text as plain text.

    The listing card (<a class="package">) shows a short summary under the title
    (สถานที่, บัตรที่ร่วมรายการ, ของรางวัล, ...). We capture all its body <p>
    paragraphs (excluding the .package__content-heading title) so this short
    preview text is preserved separately from the full detail-page terms.
    """
    content = package.select_one(".package__content")
    if content is None:
        return None
    paragraphs = [p.get_text(" ", strip=True) for p in content.find_all("p")]
    return clean_terms_text(" ".join(t for t in paragraphs if t))


class AeonPromotionScraper(PromotionScraper):
    """AEON-specific scraper: DOM scraping of the /promotions/ page."""

    SITE_NAME = SITE_NAME
    DEFAULT_URL = DEFAULT_URL
    OUTPUT_DIR = os.path.dirname(os.path.abspath(__file__))

    def __init__(self):
        # Cache of detail-page terms keyed by promo link, populated by
        # scrape_promotions when --details is on.
        self._detail_terms = None

    def fetch_data(self, url: str) -> str:
        return fetch_html(url)

    def iter_raw_items(self, html: str):
        """Yield (package, slug) raw items from each category's <form> section."""
        soup = BeautifulSoup(html, "lxml")
        form_category = build_form_category_map(html)
        for form in soup.find_all("form", id=True):
            slug = form_category.get(form.get("id"))
            if not slug:
                continue
            for package in form.select("a.package"):
                yield {"package": package, "slug": slug}

    def scrape_promotions(self, url: str | None = None, fetch_details: bool = False, data=None,
                          max_items: int = 0) -> list[dict]:
        """Fetch all promos' detail terms in parallel when --details is on.

        The base class builds promos one at a time, which would fetch each detail
        page serially. We instead prefetch every detail page concurrently (bounded
        by DETAIL_CONCURRENCY, order-preserving), cache the terms by link, then let
        the base loop read from that cache. The listing page is fetched once here
        and handed to the base so it is not fetched a second time.
        """
        if not fetch_details:
            return super().scrape_promotions(url, fetch_details, data, max_items)

        url = url or self.DEFAULT_URL
        data = data if data is not None else self.fetch_data(url)
        links = [promo_link(item["package"]) for item in self.iter_raw_items(data)]
        self._detail_terms = self._prefetch_detail_terms(self._cap_links(links, max_items))
        return super().scrape_promotions(url, fetch_details, data, max_items)

    @staticmethod
    def _prefetch_detail_terms(links: list[str]) -> dict:
        """Fetch each promo's detail-page terms concurrently, preserving link order."""
        if not links:
            return {}
        with ThreadPoolExecutor(max_workers=DETAIL_CONCURRENCY) as pool:
            terms = list(pool.map(fetch_terms, links))
        return {link: term for link, term in zip(links, terms)}

    def build_promo(self, item: dict, today, fetch_details: bool = False) -> dict:
        """Map one <a class="package"> card to the standard promo schema."""
        package = item["package"]
        slug = item["slug"]
        base_url = self.DEFAULT_URL

        heading_el = package.select_one(".package__content-heading")
        title = heading_el.get_text(" ", strip=True) if heading_el else ""

        link = promo_link(package)

        img = package.find("img")
        image = None
        if img and img.get("src"):
            image = urljoin(base_url, img["src"])

        date_range = extract_field(package, PERIOD_LABEL) or ""
        date_start, date_end = parse_thai_date_range_full(date_range, today)

        card_body = extract_card_body(package)

        # terms is a uniform block list (shared.output.content_block): the
        # listing-card body is a stage-1 short_detail block; the detail-page
        # content (div.newDetails) is a detail block.
        terms = []
        if card_body:
            terms.append(content_block("สรุปย่อ", card_body, "short_detail"))
        if fetch_details:
            detail_terms = (self._detail_terms or {}).get(link)
            if detail_terms:
                terms.append(content_block("ข้อกำหนดและเงื่อนไข", detail_terms, "detail"))
        terms = number_blocks(terms)

        return {
            "id": make_site_id(SITE_CODE, None, link),
            "site": SITE_NAME,
            "post_id": post_id_from_link(link),
            "category": AEON_CATEGORIES.get(slug, slug),
            "category_slugs": [slug],
            "title": title,
            "date_range": date_range,
            "date_start": date_start,
            "date_end": date_end,
            "link": link,
            "image": image,
            "published_at": None,
            "modified_at": None,
            "terms": terms,
        }


def main():
    AeonPromotionScraper().main()


if __name__ == "__main__":
    main()
