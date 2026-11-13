# CLAUDE.md

Project guide for Claude Code. Read this before making changes.

## What this is

`promo-web-scrapers` scrapes Thai promotions from multiple sites and writes
each site's promos to a dated JSON/CSV file. Every provider gets its own
folder with a self-contained scraper.

- `truemoney/truemoney_promo_scraper.py` — WordPress DOM scraping of
  https://www.truemoney.com/promotion. Output to `truemoney/raw/<date>/`.
- `seven_eleven/seven_eleven_promo_scraper.py` — Next.js `__NEXT_DATA__`
  JSON extraction of https://www.7eleven.co.th/promotion. Output to
  `seven_eleven/raw/<date>/`.
- `aeon/aeon_promo_scraper.py` — server-rendered DOM scraping of
  https://www.aeon.co.th/aeon/promotions/. Output to `aeon/raw/<date>/`.
- `umayplus/` and `firstchoice/` — two more DOM scrapers on the same base class.
- `kbj/kbj_promo_scraper.py` — KBJ Capital. The listing grid is rendered
  client-side, so the scraper POSTs to the site's own `/api/web/promotion`
  route for the full list (no credentials needed since 2026-11-11); on any
  failure it falls back to the few server-rendered highlight promos in the
  page's RSC flight data and says why on stderr. The API's short `desc` becomes
  a `short_detail` terms block (with or without `--details`).
- `actor/main.py` — umbrella Apify Actor running all six scrapers. With the
  `dailyDataset` input on, every run also appends to the named dataset
  `promos-YYYY-MM-DD` (Bangkok date at run start); ones older than 30 days are
  dropped by name. A promo starting over 180 days after the scrape date is
  logged as `[DATE-WARN]` (likely a site year typo) without failing the run.
- `datahub/` — the DataHub SeaTunnel job config that reads the day's
  `promos-YYYY-MM-DD` dataset, dedups by `id`, and overwrites that day's Hive
  partition. Its Apify token is a DataHub project variable, never a literal.
- `shared/` — reusable modules extracted in Phase 1.
- `tools/analyze_site.py` — design-time advisor: given a site's stage-1/stage-2
  HTML, heuristically recommends a selector→`terms`-block-type mapping (and
  flags see-more/CSS-clip wrappers) before a scraper is written.
- `tests/` — pytest suite.
- `docs/` — ADRs (`adr-001-firstchoice.md`), `spec-block-terms.md`,
  `glossary.md`.

## Setup & run

```
pip install -r requirements.txt        # requests, beautifulsoup4, lxml, pytest
python truemoney/truemoney_promo_scraper.py            # or seven_eleven/...
python truemoney/truemoney_promo_scraper.py --details  # add published/modified/terms
python truemoney/truemoney_promo_scraper.py --format csv
python truemoney/truemoney_promo_scraper.py --out path/to/out.json  # override path
python truemoney/truemoney_promo_scraper.py --details --max-items 3  # quick sample; caps before detail fetches
```

Run tests with `python -m pytest tests/ -q` (currently 265 passing).

## Shared modules (`shared/`)

- `base.py` — `PromotionScraper` ABC. Holds the orchestration every site shares
  (fetch → iterate → build → dedup by namespaced `id` → save) plus the CLI
  (`main`) and `default_output_path`. A site subclasses it, declares
  `SITE_NAME`/`DEFAULT_URL`/`OUTPUT_DIR`, and implements only `fetch_data`,
  `iter_raw_items`, `build_promo`. `OUTPUT_DIR` is the folder the site writes
  its dated `raw/` output into (declared explicitly, not derived by
  reflection). Each scraper's module just defines its subclass and a `main()`
  that delegates.
- `common.py` — HEADERS, THAILAND_TZ (GMT+7), `format_thai_dt*` helpers, and
  the Apify proxy `PROXIES`. The proxy is enabled only when
  `APIFY_PROXY_PASSWORD` is set (unset → direct connection). It connects as
  `groups-BUYPROXIES94952,session-promo_scrapers`, pinning one stable IP from
  the plan's included pool. The password is sent over plain HTTP — never
  commit, log, or share it. Two sites are exceptions to the pool because they
  403 every non-Thai IP (the US pool, Apify's servers, and US/SG residential
  included): KBJ's web API (Cloudflare) and, since 2026-10-24, all of U-May
  Plus. Those requests pass `thai_ip=True` to `session_get`/`session_post`/
  `fetch_html` → `groups-RESIDENTIAL,country-TH` (billed per GB; KBJ ~15 KB/run,
  U-May Plus ~1.3 MB/run with `--details`).
- `date_parser.py` — Thai Buddhist-era date parsing. Handles ranges
  (`"24 ส.ค. - 23 ก.ย. 69"`), open-ended (`"เป็นต้นไป"`), and the
  `"วันนี้"` (today) keyword. Year-backfill logic lives here (a missing year
  on the first token is borrowed from the second), NOT in the scrapers.
- `detail_fetcher.py` — fetch detail pages, follow JS redirects, extract meta.
- `link_identity.py` — `canonicalize_link` (strip tracking params/fragments,
  lower-case host, sort query params, drop trailing slash) and the cross-run
  `raw/seen.json` seen-store load/save used to flag re-numbered `post_id`s.
- `output.py` — `PROMO_FIELDNAMES` (the shared schema), `SITE_CODES`,
  `make_site_id`, `save_json`, `save_csv`, `default_output_path`.

## The shared schema (`PROMO_FIELDNAMES`)

Every scraper emits the same fields: `id`, `site`, `post_id`, `category`,
`category_slugs`, `title`, `date_range`, `date_start`, `date_end`, `link`,
`image`, `scraped_at`, `published_at`, `modified_at`, `terms`.

- `id` is the namespaced, cross-site-unique id (e.g. `tmn_236401`,
  `7el_3711`, `aeon_e564eb`) built by `shared.output.make_site_id`.
- `post_id` is the site's **native id**: a numeric id for TrueMoney/7-Eleven
  (e.g. `236401`, `3711`). For sites with no native id (AEON, FirstChoice,
  KBJ), `post_id` is a **synthetic** stable short hash of the promo link
  (`shared.output.post_id_from_link`), matching the namespaced `id`'s tail.
  `id`, `post_id`, and `title` are always non-empty; the run-path validator
  (`shared.output.validate_promos`) rejects any that are empty.
- `site` holds the site code (e.g. `truemoney`, `seven_eleven`, `aeon`), the
  key into `shared.output.SITE_CODES`.
- Dates are ISO `YYYY-MM-DD`. `scraped_at` is `YYYY-MM-DD HH:MM:SS` in GMT+7.
- `terms` is a **uniform object keyed by `term_detail_N`** — `{"term_detail_1":
  {section_title, content, type}, ...}` — across all sites, built via
  `shared.output.content_block` and grouped by `shared.output.number_blocks` so
  each section is addressed by its numbered key (`terms["term_detail_2"]`).
  `type` records where the text came from, not its topic: `short_detail`
  (stage-1 card text), `detail` (detail-page prose), `detail_table` (a
  flattened detail `<table>`). `section_title` is cleaned like `content`. FirstChoice
  additionally splits its detail prose at the h2/h3 headings so each heading +
  body is its own numbered block. `content` is clean single-line text
  (`clean_terms_text` output), never raw HTML. Without `--details`, `terms` holds
  only stage-1 `short_detail` card text where a site has it (AEON, FirstChoice,
  KBJ), else `{}`; it is `{}` when a site exposes no detail. Legacy shapes (plain string / `{label, text}`
  list) are coerced by `shared.output.normalize_terms`.
- `--details` adds `published_at`/`modified_at`/`terms` and is off by default.
  For 7-Eleven these fields come from the embedded JSON (no extra request);
  for TrueMoney each adds a per-promo request (~40s for 35 promos); for AEON
  each adds a per-promo detail fetch (~3.5 min for 171 promos).

## Conventions & gotchas

- **Do not scrape for speed** — these are live marketing pages; content
  changes constantly. A run writes one dated file per day; re-running the
  same day overwrites it (no append/versioning).
- **7-Eleven dates are already ISO** in the JSON blob — no Thai parsing there.
  TrueMoney needs `shared/date_parser` for Thai strings; AEON uses full-name
  Thai Buddhist-era strings via `parse_thai_date_range_full`.
- **Dedup by `id`** (the namespaced id) within a run; log duplicates to stderr
  instead of silently dropping. Cross-run, identity is by the **canonicalized
  `link`** (`shared/link_identity.py`): a persistent `raw/seen.json` store maps
  each link to the identity last scraped under it, and a `post_id` that was
  re-numbered (same link, new id) is **flagged on stderr, not dropped**.
- Output `raw/` and `__pycache__/` are git-ignored; scraped data is not committed.

## Git

- Branch `refactor/extract-shared-code` is the active work branch (pushed to
  GitHub). `master` is the older baseline.
- `git` must be invoked via full path `C:\Program Files\Git\cmd\git.exe` (the
  alias does not persist across PowerShell tool calls). Interactive
  push/pull (login prompts) must be run by the user, not the tool.
- Only commit when the user asks. Follow the existing style (concise
  imperative summaries, e.g. "Move year-backfill date normalization into
  shared date_parser").

## Planned / deferred

- **Namespaced IDs**: implemented. `shared.output.SITE_CODES` holds the locked
  site codes; `make_site_id` builds `id` (and `post_id` where a site has no
  native id). Every scraper emits `id`, `site`, `post_id`.
- **`shared/base.py` abstract base class** (`PromotionScraper` ABC):
  implemented. All three scrapers now subclass it; a new site only implements
  `fetch_data`, `iter_raw_items`, `build_promo`. See memory `future-base-class`.

## Testing notes

- `test_date_parser.py` covers Thai date edge cases (ranges, open-ended,
  year-backfill, `วันนี้`).
- `test_seven_eleven_scraper.py`, `test_aeon_scraper.py`, and
  `test_truemoney_scraper.py` use fixtures / mocked data — no live network.
- `test_shared_helpers.py` covers the shared `output`/`common` helpers.
- `test_link_identity.py` covers link canonicalization, the `seen.json`
  seen-store round-trip, and cross-run re-numbered-`post_id` flagging.
