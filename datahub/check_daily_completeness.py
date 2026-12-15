#!/usr/bin/env python3
"""
Pre-import check for the day's promos-YYYY-MM-DD dataset.

The SeaTunnel job (seatunnel_apify_competitor_web_scraping.conf) reads
whatever is in that dataset and overwrites the day's Hive partition
regardless of which sites actually made it in. If one site (e.g. AEON)
failed every run that day, the partition is overwritten with fewer promos
and nothing flags it — see CLAUDE.md "AEON 403" history.

This script is a standalone pre-check, not yet wired into the SeaTunnel
job or its trigger: run it before the 08:00 UTC+8 import (for example as a
step in whatever schedules that job) and treat a non-zero exit as "do not
import this day yet". Wiring it into the actual DataHub trigger needs
DataHub project access this repo does not have.

Usage:
    python datahub/check_daily_completeness.py [--date YYYY-MM-DD] [--token TOKEN]

Exits 0 if every expected site is present, 1 if any are missing (or the
day's dataset does not exist yet), 2 on a usage/config error.
"""

import argparse
import os
import sys
from datetime import date, datetime

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from shared.common import THAILAND_TZ, session_get  # noqa: E402
from shared.output import SITE_CODES  # noqa: E402

# The Apify account/actor that owns the named daily datasets (see actor/main.py).
DAILY_DATASET_OWNER = "dashing_astronaut"
DAILY_PREFIX = "promos-"

# Every site the scheduled task runs with enabled (see the `datahub` task's
# enable_<site> input, currently all six). A site's `site` field holds its
# SITE_CODES key (e.g. "aeon"), not the short code (e.g. "aeon" vs "tmn").
EXPECTED_SITES = frozenset(SITE_CODES)


def dataset_name(day: date) -> str:
    return f"{DAILY_PREFIX}{day.isoformat()}"


def missing_sites(present: set, expected: frozenset = EXPECTED_SITES) -> frozenset:
    """Expected sites absent from `present`. Pure helper, no network."""
    return frozenset(expected) - set(present)


def fetch_present_sites(day: date, token: str, owner: str = DAILY_DATASET_OWNER) -> set:
    """Distinct `site` values in that day's named dataset.

    The token goes in an Authorization header, not the URL, so it can't end
    up logged via a URL embedded in an exception message (e.g. a 401/500
    HTTPError, or any retry/proxy log that records the request URL).

    Raises RuntimeError (not an HTTP exception) when the dataset does not
    exist yet — the same "no run happened that day" case the SeaTunnel job's
    own 404 handling documents — so a caller can tell it apart from a real
    partial-day result (dataset exists, but some sites are missing). Any
    other error status (401, 429 exhausted, 5xx exhausted) propagates as
    requests.exceptions.HTTPError for the caller to handle.
    """
    url = f"https://api.apify.com/v2/datasets/{owner}~{dataset_name(day)}/items?clean=true&fields=site"
    resp = session_get(url, timeout=30, headers={"Authorization": f"Bearer {token}"})
    if resp.status_code == 404:
        raise RuntimeError(
            f"No dataset for {day.isoformat()} yet — no run has happened that day."
        )
    resp.raise_for_status()
    items = resp.json()
    return {item["site"] for item in items if item.get("site")}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", help="Bangkok date YYYY-MM-DD; default today")
    parser.add_argument("--token", help="Apify API token; default APIFY_API_TOKEN_MAIN env var")
    args = parser.parse_args(argv)

    day = date.fromisoformat(args.date) if args.date else datetime.now(THAILAND_TZ).date()
    token = args.token or os.environ.get("APIFY_API_TOKEN_MAIN")
    if not token:
        print("No Apify token: pass --token or set APIFY_API_TOKEN_MAIN", file=sys.stderr)
        return 2

    try:
        present = fetch_present_sites(day, token)
    except RuntimeError as exc:
        print(f"[INCOMPLETE] {exc}", file=sys.stderr)
        return 1
    except requests.exceptions.RequestException as exc:
        # Caught here (rather than left to crash) so a bad/expired token, a
        # rate limit, or a 5xx never surfaces as a raw traceback in a
        # scheduler's logs — and, since the token is a header not part of the
        # URL (see fetch_present_sites), this message never carries it either.
        print(f"[ERROR] Could not reach the Apify API: {exc}", file=sys.stderr)
        return 2

    missing = missing_sites(present)
    if missing:
        print(
            f"[INCOMPLETE] {day.isoformat()}: missing site(s) {sorted(missing)} "
            f"(present: {sorted(present)}). Do not import this day yet.",
            file=sys.stderr,
        )
        return 1

    print(f"[OK] {day.isoformat()}: all {len(present)} expected site(s) present.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
