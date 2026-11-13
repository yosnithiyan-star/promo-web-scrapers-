"""Tests for shared/output.py and shared/detail_fetcher.py helpers."""

import sys
import os

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from shared.output import (
    SITE_CODES,
    make_site_id,
    post_id_from_link,
    content_block,
    normalize_terms,
    number_blocks,
    BLOCK_TYPES,
    validate_promos,
)
from shared.detail_fetcher import clean_terms_text


class TestMakeSiteId:
    def test_namespaces_native_post_id(self):
        assert make_site_id("tmn", 236401) == "tmn_236401"
        assert make_site_id("7el", 3711) == "7el_3711"

    def test_link_fallback_when_post_id_missing(self):
        sid = make_site_id("tmn", None, "https://www.truemoney.com/promotion/foo")
        assert sid is not None
        assert sid.startswith("tmn_")
        assert len(sid) == len("tmn_") + 6

    def test_link_fallback_is_stable_across_calls(self):
        link = "https://www.truemoney.com/promotion/foo"
        assert make_site_id("tmn", None, link) == make_site_id("tmn", None, link)

    def test_link_fallback_differs_between_links(self):
        a = make_site_id("tmn", None, "https://x/one")
        b = make_site_id("tmn", None, "https://x/two")
        assert a != b

    def test_no_id_without_post_id_or_link(self):
        assert make_site_id("tmn", None) is None

    def test_post_id_from_link_stable_and_matches_make_site_id_tail(self):
        link = "https://www.truemoney.com/promotion/foo"
        pid = post_id_from_link(link)
        assert isinstance(pid, str) and len(pid) == 6
        assert pid == post_id_from_link(link)
        assert make_site_id("tmn", None, link) == f"tmn_{pid}"

    def test_post_id_from_link_differs_between_links(self):
        assert post_id_from_link("https://x/one") != post_id_from_link("https://x/two")


class TestContentBlock:
    def test_builds_block(self):
        b = content_block("เงื่อนไข", "text here", "detail")
        assert b == {"section_title": "เงื่อนไข", "content": "text here", "type": "detail"}

    def test_rejects_unknown_type(self):
        import pytest
        with pytest.raises(ValueError):
            content_block(None, "x", "bogus")

    def test_allows_all_block_types(self):
        for t in BLOCK_TYPES:
            assert content_block(None, "x", t)["type"] == t

    def test_cleans_section_title(self):
        b = content_block("  **เงื่อนไข\n ทั่วไป* ", "x", "detail")
        assert b["section_title"] == "เงื่อนไข ทั่วไป"

    def test_blank_section_title_is_none(self):
        assert content_block(" ** ", "x", "detail")["section_title"] is None


class TestNormalizeTerms:
    def test_none_to_empty(self):
        assert normalize_terms(None) == {}

    def test_string_to_detail_block(self):
        assert normalize_terms("สแกน") == {
            "term_detail_1": {"section_title": None, "content": "สแกน", "type": "detail"}
        }

    def test_empty_string_to_empty(self):
        assert normalize_terms("") == {}

    def test_legacy_label_text_to_blocks(self):
        out = normalize_terms([{"label": "detail", "text": "a"}, {"label": "tables", "text": "b"}])
        assert out == {
            "term_detail_1": {"section_title": "detail", "content": "a", "type": "detail"},
            "term_detail_2": {"section_title": "tables", "content": "b", "type": "detail_table"},
        }

    def test_already_blocks_get_keyed(self):
        blocks = [content_block(None, "a", "detail")]
        out = normalize_terms(blocks)
        assert out == {
            "term_detail_1": {"section_title": None, "content": "a", "type": "detail"}
        }

    def test_non_dict_items_skipped(self):
        assert normalize_terms(["nope", {"label": "detail", "text": "ok"}]) == {
            "term_detail_1": {"section_title": "detail", "content": "ok", "type": "detail"}
        }


class TestNumberBlocks:
    def test_keys_blocks_by_term_detail_N(self):
        blocks = [
            content_block("a", "x", "short_detail"),
            content_block("b", "y", "detail"),
        ]
        out = number_blocks(blocks)
        assert list(out.keys()) == ["term_detail_1", "term_detail_2"]
        assert out["term_detail_1"] == {"section_title": "a", "content": "x", "type": "short_detail"}
        assert out["term_detail_2"] == {"section_title": "b", "content": "y", "type": "detail"}

    def test_empty_returns_empty_dict(self):
        assert number_blocks([]) == {}

    def test_does_not_mutate_input(self):
        blocks = [content_block(None, "x", "detail")]
        number_blocks(blocks)
        assert blocks[0] == {"section_title": None, "content": "x", "type": "detail"}


class TestCleanTermsText:
    def test_collapses_newlines_to_spaces(self):
        assert clean_terms_text("สแกนเพื่อใช้งานผ่าน\nทรูมันนี่") == "สแกนเพื่อใช้งานผ่าน ทรูมันนี่"

    def test_collapses_multiple_spaces(self):
        assert clean_terms_text("a   b\n\nc") == "a b c"

    def test_empty_and_none(self):
        assert clean_terms_text("") is None
        assert clean_terms_text("   ") is None
        assert clean_terms_text(None) is None

    def test_strips_footnote_asterisks(self):
        # Trailing, mid-text, and multi-star footnote markers are all removed,
        # and the gap a mid-text run leaves collapses to a single space.
        assert clean_terms_text("600 บาท*") == "600 บาท"
        assert clean_terms_text("รับ 0%*** ของสมนาคุณ") == "รับ 0% ของสมนาคุณ"
        assert clean_terms_text("บาท**จำกัด") == "บาท จำกัด"

    def test_keeps_asterisk_between_digits(self):
        # A '*' flanked by digits on both sides is multiplication, not a
        # footnote marker, so it survives.
        assert clean_terms_text("2*100") == "2*100"
        assert clean_terms_text("ราคา 2*100 บาท") == "ราคา 2*100 บาท"
        # only one digit side -> still a marker, stripped
        assert clean_terms_text("สูงสุด 5*") == "สูงสุด 5"

    def test_asterisk_only_input_is_none(self):
        assert clean_terms_text("***") is None


class TestDefaultOutputPath:
    """default_output_path must build from the declared OUTPUT_DIR, not from
    where the subclass's source file lives."""

    def _scraper(self, output_dir):
        from shared.base import PromotionScraper

        class _Stub(PromotionScraper):
            SITE_NAME = "stub"
            DEFAULT_URL = "https://example.com"
            OUTPUT_DIR = output_dir

            def fetch_data(self, url):
                return None

            def iter_raw_items(self, data):
                return iter(())

            def build_promo(self, item, today, fetch_details=False):
                return None

        return _Stub()

    def test_path_uses_declared_output_dir(self, tmp_path):
        out = str(tmp_path / "somewhere_else")
        scraper = self._scraper(out)
        path = scraper.default_output_path("json", details=False)
        # The path is rooted at the declared OUTPUT_DIR, not the tests dir.
        assert path.startswith(out)
        assert os.path.basename(path) == "promos.json"

    def test_details_suffix(self, tmp_path):
        scraper = self._scraper(str(tmp_path))
        path = scraper.default_output_path("csv", details=True)
        assert os.path.basename(path) == "promos_with_details.csv"
        assert path.endswith(".csv")

    def test_creates_raw_today_dir(self, tmp_path):
        scraper = self._scraper(str(tmp_path))
        path = scraper.default_output_path("json", details=False)
        assert os.path.isdir(os.path.dirname(path))
        assert os.path.basename(os.path.dirname(path)).count("-") == 2  # YYYY-MM-DD


class TestSaveCsvBlockProjection:
    def test_terms_block_list_joins_content(self, tmp_path):
        from shared.output import save_csv
        out = str(tmp_path / "p.csv")
        promos = [{
            "id": "fcb_x", "site": "firstchoice", "post_id": "ab12cd",
            "category": "กิจกรรม", "category_slugs": [], "title": "t",
            "date_range": "1 ส.ค. 69 - 15 พ.ย. 69", "date_start": "2026-08-01",
            "date_end": "2026-11-15", "link": "https://x/p",
            "image": None, "scraped_at": "2026-09-12 00:00:00",
            "published_at": None, "modified_at": None,
            "terms": {
                "term_detail_1": {"section_title": "เงื่อนไข", "content": "ข้อ 1 ข้อ 2", "type": "detail"},
                "term_detail_2": {"section_title": "รางวัล", "content": "ยอดใช้จ่าย | 3%", "type": "detail_table"},
            },
        }]
        save_csv(promos, out)
        with open(out, encoding="utf-8-sig") as f:
            row = f.readlines()[1].rstrip("\n")
        # The terms cell joins block contents with ';'.
        assert "ข้อ 1 ข้อ 2" in row and "ยอดใช้จ่าย | 3%" in row
        assert ";".join(["ข้อ 1 ข้อ 2", "ยอดใช้จ่าย | 3%"]) in row


def _valid_promo(**overrides):
    promo = {
        "id": "fcb_x", "site": "firstchoice", "post_id": "ab12cd",
        "category": "กิจกรรม", "category_slugs": [], "title": "t",
        "date_range": "1 ส.ค. 69 - 15 พ.ย. 69", "date_start": "2026-08-01",
        "date_end": "2026-11-15", "link": "https://x/p",
        "image": None, "scraped_at": "2026-09-12 00:00:00",
        "published_at": None, "modified_at": None,
        "terms": {
            "term_detail_1": {"section_title": "เงื่อนไข", "content": "ข้อ 1", "type": "detail"},
        },
    }
    promo.update(overrides)
    return promo


class TestValidatePromos:
    def test_valid_promo_has_no_problems(self):
        assert validate_promos([_valid_promo()]) == []

    def test_missing_field_reported(self):
        bad = _valid_promo()
        del bad["date_start"]
        problems = validate_promos([bad])
        assert any("missing fields" in p and "date_start" in p for p in problems)

    def test_empty_title_reported(self):
        assert any("empty title" in p for p in validate_promos([_valid_promo(title="")]))
        assert any("empty title" in p for p in validate_promos([_valid_promo(title="   ")]))

    def test_empty_post_id_reported(self):
        assert any("empty post_id" in p for p in validate_promos([_valid_promo(post_id="")]))
        assert any("empty post_id" in p for p in validate_promos([_valid_promo(post_id=None)]))

    def test_empty_id_reported(self):
        assert any("missing id" in p for p in validate_promos([_valid_promo(id="  ")]))

    def test_unknown_site_reported(self):
        problems = validate_promos([_valid_promo(site="notasite")])
        assert any("unknown site" in p for p in problems)

    def test_duplicate_id_reported(self):
        problems = validate_promos([_valid_promo(), _valid_promo(id="fcb_x")])
        assert any("duplicate id" in p for p in problems)

    def test_inverted_dates_reported(self):
        problems = validate_promos([_valid_promo(date_start="2026-11-16", date_end="2026-11-15")])
        assert any("date_start" in p and "after date_end" in p for p in problems)

    def test_bad_date_format_reported(self):
        problems = validate_promos([_valid_promo(date_start="16/11/2026")])
        assert any("not YYYY-MM-DD" in p for p in problems)

    def test_terms_bad_key_reported(self):
        terms = {"detail": {"section_title": None, "content": "x", "type": "detail"}}
        problems = validate_promos([_valid_promo(terms=terms)])
        assert any("term_detail_N" in p for p in problems)

    def test_terms_bad_type_reported(self):
        terms = {"term_detail_1": {"section_title": None, "content": "x", "type": "tables"}}
        problems = validate_promos([_valid_promo(terms=terms)])
        assert any("type" in p and "not in" in p for p in problems)

    def test_non_dict_terms_reported(self):
        problems = validate_promos([_valid_promo(terms=["x"])])
        assert any("terms" in p and "expected dict" in p for p in problems)

    def test_non_dict_promo_reported(self):
        assert any("not an object" in p for p in validate_promos(["not-a-dict"]))

    def test_empty_terms_object_is_fine(self):
        assert validate_promos([_valid_promo(terms={})]) == []


class _FakeResp:
    def __init__(self, status=200):
        self.status_code = status


class TestCommonRetry:
    """shared/common.py session_get/session_post retry-on-transient behavior."""

    def test_get_retries_then_succeeds(self, monkeypatch):
        import shared.common as common
        monkeypatch.setattr(common, "_BACKOFF", (0, 0, 0))
        calls = []

        def flaky(*a, **k):
            calls.append(1)
            if len(calls) < 3:
                return _FakeResp(status=503)
            return _FakeResp(status=200)

        monkeypatch.setattr(common._SESSION, "get", flaky)
        resp = common.session_get("http://x")
        assert resp.status_code == 200
        assert len(calls) == 3

    def test_get_gives_up_after_max_retries(self, monkeypatch):
        import shared.common as common
        monkeypatch.setattr(common, "_BACKOFF", (0, 0, 0))
        calls = []

        def always_500(*a, **k):
            calls.append(1)
            return _FakeResp(status=500)

        monkeypatch.setattr(common._SESSION, "get", always_500)
        resp = common.session_get("http://x")
        assert resp.status_code == 500  # final attempt returned, not raised
        assert len(calls) == common._MAX_RETRIES + 1

    def test_get_does_not_retry_on_404(self, monkeypatch):
        import shared.common as common
        calls = []

        def not_found(*a, **k):
            calls.append(1)
            return _FakeResp(status=404)

        monkeypatch.setattr(common._SESSION, "get", not_found)
        resp = common.session_get("http://x")
        assert resp.status_code == 404
        assert len(calls) == 1  # never retried

    def test_get_retries_body_cut_off_mid_download(self, monkeypatch):
        """'Response ended prematurely' (AEON, 2026-11-03) is retried."""
        import requests
        import shared.common as common
        monkeypatch.setattr(common, "_BACKOFF", (0, 0, 0))
        calls = []

        def cut_off_once(*a, **k):
            calls.append(1)
            if len(calls) == 1:
                raise requests.exceptions.ChunkedEncodingError("Response ended prematurely")
            return _FakeResp(status=200)

        monkeypatch.setattr(common._SESSION, "get", cut_off_once)
        assert common.session_get("http://x").status_code == 200
        assert len(calls) == 2

    def test_get_retries_connection_error_then_raises(self, monkeypatch):
        import requests
        import shared.common as common
        monkeypatch.setattr(common, "_BACKOFF", (0, 0, 0))
        calls = []

        def conn_err(*a, **k):
            calls.append(1)
            raise requests.exceptions.ConnectionError("down")

        monkeypatch.setattr(common._SESSION, "get", conn_err)
        with pytest.raises(requests.exceptions.ConnectionError):
            common.session_get("http://x")
        assert len(calls) == common._MAX_RETRIES + 1

    def test_post_thai_ip_uses_thai_residential_session(self, monkeypatch):
        import shared.common as common
        used = []
        monkeypatch.setattr(common._SESSION, "post", lambda *a, **k: used.append("default") or _FakeResp())
        monkeypatch.setattr(common._TH_SESSION, "post", lambda *a, **k: used.append("thai") or _FakeResp())
        common.session_post("http://x", json={}, thai_ip=True)
        common.session_post("http://x", json={})
        assert used == ["thai", "default"]
        if common.TH_RESIDENTIAL_PROXIES:
            assert "groups-RESIDENTIAL,country-TH" in common._TH_SESSION.proxies["https"]

    def test_get_thai_ip_uses_thai_residential_session(self, monkeypatch):
        import shared.common as common
        used = []
        monkeypatch.setattr(common._SESSION, "get", lambda *a, **k: used.append("default") or _FakeResp())
        monkeypatch.setattr(common._TH_SESSION, "get", lambda *a, **k: used.append("thai") or _FakeResp())
        common.session_get("http://x", thai_ip=True)
        common.session_get("http://x")
        assert used == ["thai", "default"]

    def test_fetch_html_forwards_thai_ip(self, monkeypatch):
        import shared.common as common
        seen = {}

        class Resp:
            text = "<html></html>"
            apparent_encoding = "utf-8"
            encoding = None

            def raise_for_status(self):
                pass

        def fake_get(url, timeout=20, thai_ip=False):
            seen["thai_ip"] = thai_ip
            return Resp()

        monkeypatch.setattr(common, "session_get", fake_get)
        assert common.fetch_html("http://x", thai_ip=True) == "<html></html>"
        assert seen["thai_ip"] is True


class TestFarFutureStarts:
    """Promos starting implausibly far ahead are reported (a warning, not a failure)."""

    def test_flags_only_starts_beyond_the_window(self):
        from datetime import date, timedelta
        from shared.output import FAR_FUTURE_DAYS, far_future_starts
        today = date(2026, 11, 13)
        edge = (today + timedelta(days=FAR_FUTURE_DAYS)).isoformat()
        beyond = (today + timedelta(days=FAR_FUTURE_DAYS + 1)).isoformat()
        promos = [
            _valid_promo(id="kbj_edge", date_start=edge, date_end=None),
            _valid_promo(id="kbj_far", date_start=beyond, date_end="2027-11-30"),
            _valid_promo(id="kbj_none", date_start=None, date_end=None),
            _valid_promo(id="kbj_bad", date_start="not-a-date", date_end=None),
        ]
        messages = far_future_starts(promos, today)
        assert len(messages) == 1
        assert messages[0].startswith(f"kbj_far starts {beyond}")
        assert "ends 2027-11-30" in messages[0]
