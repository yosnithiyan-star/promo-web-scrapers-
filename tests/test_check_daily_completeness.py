"""Tests for datahub/check_daily_completeness.py — mocked, no live network."""

import os
import sys
from datetime import date

import pytest
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datahub.check_daily_completeness import (
    EXPECTED_SITES,
    dataset_name,
    fetch_present_sites,
    main,
    missing_sites,
)


class _FakeResp:
    def __init__(self, payload=None, status=200):
        self._payload = payload or []
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._payload


class TestDatasetName:
    def test_formats_bangkok_date(self):
        assert dataset_name(date(2026, 12, 15)) == "promos-2026-12-15"


class TestMissingSites:
    def test_all_present_is_empty(self):
        assert missing_sites(set(EXPECTED_SITES)) == frozenset()

    def test_reports_absent_site(self):
        present = set(EXPECTED_SITES) - {"aeon"}
        assert missing_sites(present) == frozenset({"aeon"})

    def test_extra_unexpected_site_is_ignored(self):
        present = set(EXPECTED_SITES) | {"some_new_site"}
        assert missing_sites(present) == frozenset()


class TestFetchPresentSites:
    def test_returns_distinct_sites_and_builds_expected_request(self, monkeypatch):
        import datahub.check_daily_completeness as mod
        seen = {}

        def fake_get(url, timeout=20, headers=None):
            seen["url"] = url
            seen["timeout"] = timeout
            seen["headers"] = headers
            return _FakeResp([
                {"site": "truemoney"}, {"site": "truemoney"}, {"site": "aeon"},
            ])

        monkeypatch.setattr(mod, "session_get", fake_get)
        result = fetch_present_sites(date(2026, 12, 15), token="tok", owner="dashing_astronaut")

        assert result == {"truemoney", "aeon"}
        # The dataset is addressed as owner~name, with fields narrowed to
        # "site" — and the token must NOT be in the URL (it goes in a header
        # instead, so it never ends up in a logged exception/URL).
        assert seen["url"] == (
            "https://api.apify.com/v2/datasets/dashing_astronaut~promos-2026-12-15/items"
            "?clean=true&fields=site"
        )
        assert "tok" not in seen["url"]
        assert seen["headers"] == {"Authorization": "Bearer tok"}

    def test_404_raises_runtime_error(self, monkeypatch):
        import datahub.check_daily_completeness as mod

        monkeypatch.setattr(mod, "session_get", lambda url, timeout=20, headers=None: _FakeResp(status=404))
        with pytest.raises(RuntimeError, match="No dataset"):
            fetch_present_sites(date(2026, 12, 15), token="tok")

    def test_non_404_error_propagates_as_http_error(self, monkeypatch):
        import datahub.check_daily_completeness as mod

        monkeypatch.setattr(mod, "session_get", lambda url, timeout=20, headers=None: _FakeResp(status=500))
        with pytest.raises(RuntimeError, match="HTTP 500"):
            fetch_present_sites(date(2026, 12, 15), token="tok")

    def test_item_with_empty_site_is_excluded(self, monkeypatch):
        import datahub.check_daily_completeness as mod

        monkeypatch.setattr(
            mod, "session_get",
            lambda url, timeout=20, headers=None: _FakeResp([
                {"site": "truemoney"}, {"site": ""}, {"other": "field"},
            ]),
        )
        assert fetch_present_sites(date(2026, 12, 15), token="tok") == {"truemoney"}


class TestMain:
    def test_complete_day_exits_zero(self, monkeypatch, capsys):
        import datahub.check_daily_completeness as mod

        monkeypatch.setattr(
            mod, "fetch_present_sites",
            lambda day, token, owner=mod.DAILY_DATASET_OWNER: set(EXPECTED_SITES),
        )
        assert main(["--date", "2026-12-15", "--token", "tok"]) == 0
        assert "[OK]" in capsys.readouterr().out

    def test_partial_day_exits_one(self, monkeypatch, capsys):
        import datahub.check_daily_completeness as mod

        monkeypatch.setattr(
            mod, "fetch_present_sites",
            lambda day, token, owner=mod.DAILY_DATASET_OWNER: set(EXPECTED_SITES) - {"aeon"},
        )
        assert main(["--date", "2026-12-15", "--token", "tok"]) == 1
        err = capsys.readouterr().err
        assert "[INCOMPLETE]" in err and "aeon" in err

    def test_missing_dataset_exits_one(self, monkeypatch, capsys):
        import datahub.check_daily_completeness as mod

        def boom(day, token, owner=mod.DAILY_DATASET_OWNER):
            raise RuntimeError(f"No dataset for {day.isoformat()} yet — no run has happened that day.")

        monkeypatch.setattr(mod, "fetch_present_sites", boom)
        assert main(["--date", "2026-12-15", "--token", "tok"]) == 1
        assert "[INCOMPLETE]" in capsys.readouterr().err

    def test_no_token_exits_two(self, monkeypatch, capsys):
        monkeypatch.delenv("APIFY_API_TOKEN_MAIN", raising=False)
        assert main(["--date", "2026-12-15"]) == 2
        assert "token" in capsys.readouterr().err.lower()

    def test_http_error_is_caught_not_a_crash(self, monkeypatch, capsys):
        # Regression: a 401/500/etc. must exit cleanly, not propagate as an
        # uncaught traceback (which could also leak the token if it were
        # ever back in the URL).
        import datahub.check_daily_completeness as mod

        def boom(day, token, owner=mod.DAILY_DATASET_OWNER):
            raise requests.exceptions.HTTPError("401 Client Error: Unauthorized")

        monkeypatch.setattr(mod, "fetch_present_sites", boom)
        assert main(["--date", "2026-12-15", "--token", "tok"]) == 2
        err = capsys.readouterr().err
        assert "[ERROR]" in err
        assert "tok" not in err
