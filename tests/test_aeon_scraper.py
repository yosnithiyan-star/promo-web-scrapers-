"""Tests for aeon/aeon_promo_scraper.py — fixture-based, no live network."""

import pytest
from datetime import date

import aeon.aeon_promo_scraper as aeon_mod
from aeon.aeon_promo_scraper import (
    AeonPromotionScraper,
    build_form_category_map,
    extract_field,
    fetch_terms,
    AEON_CATEGORIES,
    SITE_CODE,
)
from bs4 import BeautifulSoup
from shared.output import post_id_from_link


def test_listing_fetch_uses_thai_ip(monkeypatch):
    # Regression: AEON 403s the Apify datacenter pool, so the listing must use the Thai residential IP.
    seen = {}

    def fake_fetch(url, timeout=20, thai_ip=False):
        seen["thai_ip"] = thai_ip
        return "<html></html>"

    monkeypatch.setattr(aeon_mod, "_fetch_html", fake_fetch)
    aeon_mod.fetch_html(BASE_URL)
    assert seen["thai_ip"] is True

BASE_URL = "https://www.aeon.co.th/aeon/promotions/"

# Minimal HTML mirroring the real AEON page: two section <form>s (insurance and
# credit-card), each wrapping a .promotions-packages div of <a class="package">
# cards, plus the keyGroup() calls that tie form ids to category slugs.
SAMPLE_HTML = """
<html><body>
<form id="INS_HASH"><div class="promotions"><div class="promotions-packages">
  <a class="package" href="insurance-big-care-counter">
    <img src="/contentAsset/raw-data/aaa/banner?inode=bbb&amp;language_id=4397539"/>
    <div class="package__content">
      <div class="package__content-heading">ประกันบิ๊กแคร์<br/></div>
      <p><strong>ระยะเวลา :</strong> 1 เมษายน 2568 เป็นต้นไป<br/>
         <strong>สถานที่ :</strong> สาขาอิออนและบิ๊กแคร์เคาน์เตอร์</p>
    </div>
  </a>
</div></div></form>
<form id="CC_HASH"><div class="promotions"><div class="promotions-packages">
  <a class="package" href="lazada-september-2026">
    <img src="/contentAsset/raw-data/ccc/banner?inode=ddd&amp;language_id=4397539"/>
    <div class="package__content">
      <div class="package__content-heading">9.9 Lazada<br/></div>
      <p><strong>ระยะเวลา :</strong> 8 กันยายน (20.00 น.) &#8211; 11 กันยายน 2569<br/>
         <strong>สถานที่ :</strong> Lazada Application</p>
    </div>
  </a>
  <a class="package" href="handheld-fan-2026">
    <img src="/contentAsset/raw-data/eee/banner?inode=fff&amp;language_id=4397539"/>
    <div class="package__content">
      <div class="package__content-heading">พัดลมมือถือ<br/></div>
      <p><strong>ระยะเวลา :</strong> ตั้งแต่วันนี้จนกว่าสินค้าจะหมด<br/>
         <strong>สถานที่ :</strong> AEON Happy Reward Catalog</p>
    </div>
  </a>
</div></div></form>
<script>keyGroup('INS_HASH', 'insurance'); keyGroup('CC_HASH', 'credit-card');</script>
</body></html>
"""


@pytest.fixture
def soup_packages():
    soup = BeautifulSoup(SAMPLE_HTML, "lxml")
    return {p.get("href"): p for p in soup.select("a.package")}


class TestFormCategoryMap:
    def test_maps_form_id_to_slug(self):
        mapping = build_form_category_map(SAMPLE_HTML)
        assert mapping == {"INS_HASH": "insurance", "CC_HASH": "credit-card"}

    def test_ignores_unrelated_forms(self):
        html = SAMPLE_HTML + '<form id="OTHER"></form>'
        mapping = build_form_category_map(html)
        assert "OTHER" not in mapping


class TestExtractField:
    def test_extracts_period(self, soup_packages):
        pkg = soup_packages["insurance-big-care-counter"]
        assert extract_field(pkg, "ระยะเวลา") == "1 เมษายน 2568 เป็นต้นไป"

    def test_extracts_location(self, soup_packages):
        pkg = soup_packages["insurance-big-care-counter"]
        assert extract_field(pkg, "สถานที่") == "สาขาอิออนและบิ๊กแคร์เคาน์เตอร์"

    def test_missing_label_returns_none(self, soup_packages):
        pkg = soup_packages["insurance-big-care-counter"]
        assert extract_field(pkg, "ไม่มี") is None


class TestBuildPromo:
    def _build(self, pkg, slug, details=False):
        return AeonPromotionScraper().build_promo(
            {"package": pkg, "slug": slug}, date(2026, 9, 10), details
        )

    def test_schema_and_open_ended(self, soup_packages):
        p = self._build(soup_packages["insurance-big-care-counter"], "insurance")
        assert p["site"] == "aeon"
        assert p["id"].startswith(f"{SITE_CODE}_")  # namespaced id
        assert p["post_id"] == post_id_from_link(p["link"])  # synthetic from link hash
        assert p["category"] == "ประกันภัย"
        assert p["category_slugs"] == ["insurance"]
        assert p["title"] == "ประกันบิ๊กแคร์"
        assert p["date_start"] == "2025-04-01"
        assert p["date_end"] is None  # เป็นต้นไป
        assert p["link"] == BASE_URL + "insurance-big-care-counter"
        assert p["image"].startswith("https://www.aeon.co.th/contentAsset/")
        assert p["id"].startswith(f"{SITE_CODE}_")
        # Stage-1 card body is a short_detail block (present even without --details).
        assert p["terms"] and p["terms"]["term_detail_1"]["type"] == "short_detail"

    def test_range_with_year_backfill(self, soup_packages):
        p = self._build(soup_packages["lazada-september-2026"], "credit-card")
        # start token "8 กันยายน" has no year; borrows 2569 from end token
        assert p["date_start"] == "2026-09-08"
        assert p["date_end"] == "2026-09-11"
        assert p["category"] == "บัตรเครดิตอิออน"

    def test_free_text_date_is_none(self, soup_packages):
        p = self._build(soup_packages["handheld-fan-2026"], "credit-card")
        assert p["date_start"] is None
        assert p["date_end"] is None
        assert p["date_range"] == "ตั้งแต่วันนี้จนกว่าสินค้าจะหมด"

    def test_details_fetches_terms(self, monkeypatch):
        # --details prefetches each promo's detail page in parallel (via
        # scrape_promotions -> _prefetch_detail_terms -> fetch_terms), caches by
        # link, then build_promo emits a block list: short_detail + detail.
        monkeypatch.setattr(
            "aeon.aeon_promo_scraper.fetch_html", lambda url: SAMPLE_HTML
        )
        monkeypatch.setattr(
            "aeon.aeon_promo_scraper.fetch_terms",
            lambda link: "DETAIL " + link,
        )
        promos = AeonPromotionScraper().scrape_promotions(BASE_URL, fetch_details=True)
        assert len(promos) == 3
        for p in promos:
            assert p["terms"]["term_detail_1"]["type"] == "short_detail"
            assert p["terms"]["term_detail_2"]["type"] == "detail"
            assert p["terms"]["term_detail_2"]["content"] == "DETAIL " + p["link"]
        assert "terms_items" not in promos[0]
        assert "card_body" not in promos[0]

    def test_max_items_caps_detail_prefetch(self, monkeypatch):
        # With max_items, only the first N promos are built and only their
        # detail pages are fetched.
        fetched = []
        monkeypatch.setattr(
            "aeon.aeon_promo_scraper.fetch_html", lambda url: SAMPLE_HTML
        )
        monkeypatch.setattr(
            "aeon.aeon_promo_scraper.fetch_terms",
            lambda link: fetched.append(link) or "DETAIL " + link,
        )
        promos = AeonPromotionScraper().scrape_promotions(BASE_URL, fetch_details=True, max_items=2)
        assert len(promos) == 2
        assert sorted(fetched) == sorted(p["link"] for p in promos)
        for p in promos:
            assert p["terms"]["term_detail_2"]["content"] == "DETAIL " + p["link"]

    def test_no_details_leaves_only_short_detail(self, soup_packages):
        p = self._build(soup_packages["insurance-big-care-counter"], "insurance", details=False)
        # Without --details only the stage-1 short_detail block is present.
        assert p["terms"] == {
            "term_detail_1": {"section_title": "สรุปย่อ", "type": "short_detail", "content": "ระยะเวลา : 1 เมษายน 2568 เป็นต้นไป สถานที่ : สาขาอิออนและบิ๊กแคร์เคาน์เตอร์"}
        }


# Detail page HTML: full terms live in div.newDetails (real AEON structure).
DETAIL_HTML = """
<html><body>
<div class="bgbody"><div class="container"><div class="card-details">
  <div class="newDetails">
    <p><strong>ข้อกำหนดและเงื่อนไข :</strong></p>
    <ol>
      <li>รายการส่งเสริมการขายนี้จัดขึ้นตั้งแต่ 1 เมษายน 2568 เป็นต้นไป</li>
      <li>สงวนสิทธิ์เฉพาะผู้ถือบัตรเครดิตอิออน</li>
      <li>ใช้เท่าที่จำเป็นและชำระคืนได้เต็มจำนวน จะได้ไม่เสียดอกเบี้ย 16% ต่อปี</li>
    </ol>
  </div>
</div></div></div>
</body></html>
"""


class _FakeResp:
    def __init__(self, text, status=200):
        self.text = text
        self.status_code = status
        self.apparent_encoding = "utf-8"
        self.encoding = "utf-8"

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f"status {self.status_code}")


class TestFetchTerms:
    def test_extracts_terms(self, monkeypatch):
        monkeypatch.setattr(
            "aeon.aeon_promo_scraper.session_get",
            lambda *a, **k: _FakeResp(DETAIL_HTML),
        )
        terms = fetch_terms("https://www.aeon.co.th/aeon/promotions/x")
        assert "รายการส่งเสริมการขายนี้จัดขึ้น" in terms
        assert "ดอกเบี้ย 16%" in terms
        assert "ข้อกำหนดและเงื่อนไข" in terms

    def test_missing_container_returns_none(self, monkeypatch):
        monkeypatch.setattr(
            "aeon.aeon_promo_scraper.session_get",
            lambda *a, **k: _FakeResp("<html><body>no details</body></html>"),
        )
        assert fetch_terms("https://www.aeon.co.th/aeon/promotions/x") is None

    def test_request_failure_returns_none(self, monkeypatch):
        import requests

        def boom(*a, **k):
            raise requests.ConnectionError("down")

        monkeypatch.setattr("aeon.aeon_promo_scraper.session_get", boom)
        assert fetch_terms("https://www.aeon.co.th/aeon/promotions/x") is None

    def test_empty_link_returns_none(self):
        assert fetch_terms("") is None


class TestScrapePromotions:
    def test_scrapes_all_cards(self, monkeypatch):
        monkeypatch.setattr(
            "aeon.aeon_promo_scraper.fetch_html", lambda url: SAMPLE_HTML
        )
        promos = AeonPromotionScraper().scrape_promotions(BASE_URL)
        assert len(promos) == 3
        slugs = {p["category_slugs"][0] for p in promos}
        assert slugs == {"insurance", "credit-card"}

    def test_ids_are_unique(self, monkeypatch):
        monkeypatch.setattr(
            "aeon.aeon_promo_scraper.fetch_html", lambda url: SAMPLE_HTML
        )
        promos = AeonPromotionScraper().scrape_promotions(BASE_URL)
        ids = [p["id"] for p in promos]
        assert len(ids) == len(set(ids))

    def test_details_fetches_listing_once(self, monkeypatch):
        # --details must fetch the listing page once, not twice (the prefetch
        # hands its fetched data to the base loop). fetch_terms covers the
        # detail requests.
        calls = []

        def fake_fetch(url):
            calls.append(url)
            return SAMPLE_HTML

        monkeypatch.setattr("aeon.aeon_promo_scraper.fetch_html", fake_fetch)
        monkeypatch.setattr(
            "aeon.aeon_promo_scraper.fetch_terms", lambda link: "DETAIL " + link
        )
        promos = AeonPromotionScraper().scrape_promotions(BASE_URL, fetch_details=True)
        assert len(promos) == 3
        assert len(calls) == 1, f"listing page fetched {len(calls)} times, expected 1"

    def test_all_categories_known(self):
        # every slug used by the map has a Thai display name
        assert set(AEON_CATEGORIES) == {
            "credit-card", "cash-card", "personal-loan",
            "purpose-loan", "hire-purchase", "insurance",
        }
