# 0.4.2 - 2026-12-26

- **`developer` Category Exclusivity & ISO Search Dates (`client.py`, `cli.py`, `routes.json`)**: `normalize_search_filters()` now enforces that neither `developer` nor `gov` can be combined with other categories (preventing live HTTP 400 errors upstream), adds structured ISO `--from YYYY-MM-DD` / `--to YYYY-MM-DD` date filters (`date: {from, to}`, mutually exclusive with `--tbs`, validated calendar-strict with `from <= to`), and exposes `--sources` (`web`, `news`, `images`, `papers`; `papers` queries the Research Index for free). `lane: "ultra"` and `enrichment` remain intentionally omitted to prevent surprise search surcharges.
- **Deterministic `/v2/scrape` Formats (`client.py`, `cli.py`, `routes.json`)**: Expanded `SCRAPE_ALLOWED_FORMATS` with `emails` and `phoneNumbers` and added `normalize_scrape_formats()` with strict typed validation for `--links-include-text` (`{type: "links", includeText: true}`), `--parse-rules` / `--parse-rules-file` (declarative CSS selector extraction into `parsed` without LLM credits, capped at 5 nesting levels and 100 total fields, symlink-refused on files), `--network-urls` (1-10 URL glob patterns with local/private-IP refusal), and `--markdown-source-preference` (`html-conversion`, `markdown-direct`, documenting HTTP 422 `SCRAPE_MARKDOWN_NOT_AVAILABLE` when `markdown-direct` is requested alone).
- **Free Telemetry & Unified Feedback (`client.py`, `cli.py`, `routes.json`)**: Added `lfc activity` (`GET /v2/team/activity`, free read-only 24h team audit log with `--endpoint`, `--limit`, `--cursor`, `--dry-run`), extended `lfc team-usage --view` with free `token-usage` (`GET /v2/team/token-usage`) and `token-usage-historical` (`GET /v2/team/token-usage/historical`), and added `lfc feedback` (`POST /v2/feedback`, free unified endpoint feedback across `search`, `scrape`, `parse`, `map`, and `jobs` with preflight substantive-signal validation and local env opt-out).
- **Vendor CLI Pin, `BLOCKED_VENDOR_COMMANDS`, & MCP `3.47.0` Catalog Sync (`cli.py`, `routes.json`, `data/mcp_tools.json`)**: Bumped `RECOMMENDED_VENDOR_CLI` from `1.30.0` to `1.32.0` (minimum floor remains `1.23.3`), expanded `BLOCKED_VENDOR_COMMANDS` to also block `env`, `terms`, `skills`, `skills-install`, `skills-native`, and `view-config`, and refreshed `data/mcp_tools.json` from `firecrawl-mcp@3.43.0` (39 tools) to `firecrawl-mcp@3.47.0` (52 tools, capturing all `3.46.0` additions including `firecrawl_job_*`, `firecrawl_batch_*`, `firecrawl_alexandria_{save,status,remix}`, `firecrawl_creator_{alerts,opportunities}`, `shopping_search.condition`, `firecrawl_search.enrichment`, and `firecrawl_scrape` typed options, plus the `3.47.0` MCP removal of `firecrawl_agent`/`firecrawl_agent_status` while REST `/v2/agent` remains live).
- **Agent Recipe & Docs (`docs/AGENT-RECIPE.md`, `docs/RELEASE-SCOPE.md`, `README.md`)**: Updated CLI command reference, 24-route counts and cards, deterministic scrape format caveats, `lane: "ultra"` surcharge guardrails, and vendor CLI hygiene documentation.

# 0.4.1 - 2026-12-09

- **Search Filters (`client.py`, `cli.py`, `routes.json`)**: `lfc search` and `FirecrawlClient.search()` now expose upstream `/v2/search` filters: `--include-domains` / `--exclude-domains` (mutually exclusive, bare hostnames only, IDN punycoded, max 50), `--tbs` recency windows (`qdr:h/d/w/m/y` or `cdr:1,cd_min:...,cd_max:...`), `--categories` (`research`, `pdf`, `developer`, `gov`; `gov` cannot be combined), and `--highlights` / `--no-highlights`. The removed upstream `github` category (HTTP 400) is rewritten to `developer` with a `DeprecationWarning` (the CLI prints it as an `lfc search: notice:` line on stderr) and is never sent. Default payloads are unchanged when no filter is passed, and the usage ledger records filter shapes (domain counts, not hostnames).
- **Ultra Search Ledger Surcharge (`client.py`)**: The usage ledger now adds `answer.credits.provider + uncertain + pending` (top-level or under `data`) on top of `creditsUsed`, so hosted Ultra Search answer surcharges are not under-counted, and records the surcharge as `credits_answer_surcharge`.
- **Firecrawl Local Loopback Engine (`client.py`, `cli.py`, `routes.json`)**: New explicit `--local-engine http://127.0.0.1:<port>` flag (and `FirecrawlClient(local_engine=...)`) for the open-source Firecrawl Local engine. It accepts only literal loopback IPs (`127.0.0.0/8`, `[::1]`) with an explicit port and no path, userinfo, query, fragment, zone id, or IPv4-mapped form; it is never read from `FIRECRAWL_API_URL` or any environment variable; it never forwards the cloud `FIRECRAWL_API_KEY` (optional `FIRECRAWL_LOCAL_API_KEY` only); it is refused for `lfc vendor` and alongside `--allow-custom-api-url`. The public-host `FIRECRAWL_API_URL` path and the target-URL public-web guard are unchanged. `doctor --local-engine` reports the engine without probing cloud credits, and ledger rows are tagged `engine: local`.
- **MCP Catalog Snapshot `firecrawl-mcp@3.43.0` (`data/mcp_tools.json`)**: Refreshed from 3.42.0 (35 tools) to 3.43.0 (39 tools): added `shopping_search`, `firecrawl_agent_activity`, `firecrawl_provider_directory`, `firecrawl_recommended_providers`, `firecrawl_usage_dashboard`; removed `firecrawl_extract`. Each tool now lists its input-schema `params` and `required` names so parameter drift is diffable.
- **Agent Recipe (`docs/AGENT-RECIPE.md`, `README.md`)**: Documented search filters, the local engine, Ultra Search answer surcharges, people/company/jobs/shopping pointers, and the monitor per-check billing and webhook payload caveat.

# 0.4.0 - 2026-12-02

- **SERP Truth Gate Guard Hardening (`python/legends_firecrawl/serp_guard.py`)**: `guard_serp()` and `serp_verdict()` now fail closed unless `serp_integrity.verified=true` with `verified_basis` in {'independent_consensus', 'independent_consensus_repaired'} (`VERIFIED_BASES`), `integrity='protected'`, and a positive integer `organic_count`; missing, `None`, legacy provider-only (`provider_from_web`, `double_pull_stable`, `provider_clean_no_decoy_signals`), or otherwise untrusted bases are rejected with explicit reasons unless `--allow-unverified-serp` / `LEGENDS_FIRECRAWL_ALLOW_UNVERIFIED_SERP=1` is explicitly supplied.
- **Removed `/v2/search/research/github` Alias (`client.py`, `cli.py`, `routes.json`)**: Removed live calls to the retired `/v2/search/research/github` endpoint; `research --mode github` now transparently redirects to `GET /v2/search/developer` with a clear deprecation warning (never hitting a dead 404 endpoint).
- **Agent Model Default `spark-2` (`client.py`, `cli.py`, `routes.json`)**: Switched the default `/v2/agent` model to `spark-2`. Legacy `spark-1-mini` and `spark-1-pro` remain accepted for backwards compatibility with a deprecation warning noting upstream routes them to `spark-2` (removing misleading lower-cost assumptions for `spark-1-mini`).
- **Vendor CLI Version Floor (`cli.py`, `routes.json`)**: Replaced the brittle exact-match `vendor_version == EXPECTED_VENDOR_CLI` doctor check with a minimum semver floor (`MIN_VENDOR_CLI = "1.23.3"`, `RECOMMENDED_VENDOR_CLI = "1.30.0"`) so `firecrawl-cli >= 1.27.0` self-updates pass cleanly while versions below `1.23.3` fail cleanly.
- **OpenAPI v2 Route Expansion (`client.py`, `cli.py`, `routes.json`)**: Added preflight/dry-run/confirm routes and subcommands for crawl safety and preview (`crawl-cancel` `DELETE /v2/crawl/{id}`, `crawl-errors` `GET /v2/crawl/{id}/errors`, `crawl-active` `GET /v2/crawl/active`, `crawl-preview --prompt` `POST /v2/crawl/params-preview`), spend-capped batch scraping (`batch-scrape start|status|cancel|errors` over `/v2/batch/scrape`), Government Index search (`gov` `GET/POST /v2/search/gov`), and free team telemetry (`team-usage` `GET /v2/team/credit-usage/historical` and `GET /v2/team/queue-status`).
- **Router Skill Pin & Upstream Catalog Refresh**: Synced `.legends-router-pin` (`ff90a8bd2348`) and vendored `skills/cto-legends/SKILL.md`, and refreshed `data/mcp_tools.json` to accurately reflect the `firecrawl-mcp@3.42.0` tool catalog.

# 0.3.9 - 2026-11-22

- Sync vendored `cto-legends` router skill pin (`69ddc4f68faa`), enforce LF line endings via `.gitattributes`, and standardize release artifact checksums.

# 0.3.8

- **Architecture & Visual Reference Cards (`assets/cards/r1/`, `scripts/render_cards.py`, `README.md`)**: Added vector-outlined SVG architecture and workflow cards (`slot-1-agent-handoff.svg`, `slot-2-three-pillars.svg`, `slot-3-plain-english-chains.svg`, `slot-4-serp-to-markdown.svg`, `slot-5-disposable-vs-firecrawl.svg`, `slot-7-message-avalon-reset.svg`, `slot-collection-star-shrine.svg`) and expanded `README.md` documentation covering the 15-route Firecrawl v2 CLI (`lfc`), fail-closed SERP integrity verification and `/goto` target resolution (`lfc scrape-serp --resolve-goto`), the 114-provider / 797-capability Alexandria data catalog (`lax`), local document parsing (`/v2/parse`), 43M research paper discovery (`/v2/search/research/papers`), and the SHA-256 local evidence bank (`~/.legends-firecrawl/research`).

# 0.3.7

- **Allowlisted `website_name` SERP Target Resolution (`serp_guard.website_name_target`, `require_candidate`)**: Added closed platform allowlist (`WEBSITE_NAME_PLATFORMS`: Reddit, YouTube, Facebook, Instagram, X/Twitter, LinkedIn, TikTok, Yelp, Nextdoor, Quora, Pinterest, Tripadvisor, Medium), `_clean_path_hint()` engagement-text stripping, and `website_name_target()` in `serp_guard.py` so `google.com/goto`-wrapped SERP items with engagement breadcrumbs (for example `Reddit · r/Phoenixville`) resolve via domain + path hint without ever slug-guessing a business name into a domain. Added `require_candidate: bool = False` in `FirecrawlClient.resolve_url()` and passed `require_candidate=True` from `scrape-serp --resolve-goto` so failed resolution raises `SafetyError` instead of silently scraping a platform homepage or bare subreddit container, recording `resolution_basis` (`breadcrumb` or `website_name`) and preserving already-resolved URLs in `pages` when downstream `/v2/scrape` rejects a host.
- **Firecrawl v2 / `firecrawl-cli@1.23.3` Catalog Expansion (`routes.json`, `client.py`, `cli.py`)**: Expanded first-class routes, `FirecrawlClient` methods, and `lfc` subcommands with `--dry-run`, `--confirm`, credit caps, symlink refusal, and local capture archival for `developer` (`GET /v2/search/developer`), `research` (`GET /v2/search/research/papers`, plus `inspect`, `related`, `read`, `github` modes), `parse` (`POST /v2/parse` multipart local file upload for HTML/PDF/DOCX/DOC/ODT/RTF/XLSX/XLS), `agent` & `agent-status` (`POST /v2/agent`, `GET/DELETE /v2/agent/{id}` with hard `--max-credits` safety cap), `interact` (`POST/DELETE /v2/scrape/{id}/interact`), `monitor` (`/v2/monitor` create/list/get/update/delete/run/checks/check with `X-Origin: cli`), and `search-feedback` (`POST /v2/search/{searchId}/feedback`, free with 1-credit refund on first submit and `FIRECRAWL_NO_SEARCH_FEEDBACK` opt-out).
- **Decoy SERP Scrape Guard (`lfc scrape-serp`, `--serp-envelope`, `legends_firecrawl.serp_guard`)**: Added `lfc scrape-serp <envelope>` to scrape the organic URLs of a saved legends-dataforseo SERP envelope (bounded `--limit`, max 20, `--confirm` required) and `--serp-envelope` provenance on `scrape` / `resolve`. Fail closed: a SERP is scraped only when every organic block carries legends-dataforseo >= 0.1.12 `serp_integrity.verified: true` and is protected, `clean` and not `unresolved`. Everything else (verified false or missing, pre-0.1.12 envelopes, `integrity: unprotected`, `suspect_decoy`, `suspect_poisoned`, `unverified_decoy`, `unresolved`, no integrity block) is refused before any HTTP unless `--allow-unverified-serp` (alias `--allow-suspect-serp`) or `LEGENDS_FIRECRAWL_ALLOW_SUSPECT_SERP=1` / `LEGENDS_FIRECRAWL_ALLOW_UNVERIFIED_SERP=1` overrides it, which prints a loud `lfc WARNING: OVERRIDE` and records `serp_provenance` (with `verified`, `unprotected`, reasons) in the output.
- **Goto-Wrapped SERP Results (`serp_targets`, `--resolve-goto`)**: Google SERPs fetched through DataForSEO now return organic links as `google.com/goto?url=...` with no real URL. `serp_urls` returns only direct URLs, `serp_targets` splits wrapped items into `needs_resolve` (rank, breadcrumb or domain target, path hint, title, website name), and `scrape-serp` refuses an all-wrapped SERP unless `--resolve-goto` is set, which resolves each item through `resolve_url` and scrapes the inner page. A legends-dataforseo `unverified` integrity flag is surfaced as a warning.

# 0.3.6

- **HTTP Redirect, Proxy, API-Host & DNS SSRF Hardening**: Disabled HTTP redirect following (`_NoRedirect`) and ambient proxy overrides (`ProxyHandler({})`) in `FirecrawlClient`, added `redirect: 'error'` in `alexandria-src/router.js`, restricted `FIRECRAWL_API_URL` to `https://api.firecrawl.dev` unless `--allow-custom-api-url` (`FIRECRAWL_ALLOW_CUSTOM_API_URL=1`) is explicitly set with public-host verification, and enforced numeric-label rejection plus DNS IP resolution checks in `validate_public_url()` alongside bounded response reads and `UnicodeDecodeError` handling.
- **Windows Vendor Shim & Blocklist Hardening**: Resolved `firecrawl-cli` Node entrypoints directly on Windows without `cmd.exe` `.cmd` shell expansion and expanded the case-insensitive `lfc vendor` blocklist to refuse `login`, `logout`, `auth`, `config`, and `mcp` alongside `init`, `setup`, `launch`, and `launcher`.
- **Wheel Packaging for `lax` / `lfc alexandria` & Symlink Refusal**: Bundled `alexandria-src/*.js` and `data/alexandria_catalog.json` inside `legends_firecrawl` package data so `lax` and `lfc alexandria` work in isolated wheel installs, added `FIRECRAWL_API_KEY_FILE` support to `lax`, enforced ancestor-chain symlink/reparse refusal across Python and Node capture/evidence paths, registered `evidence` and `alexandria` in `lfc --help`, and upgraded `scripts/check_release.py` to Gold Standard parity.

# 0.3.5

- **Inner-URL Resolution & Scrape (`lfc resolve` / `FirecrawlClient.resolve_url`)**: Added first-class `resolve` route and CLI subcommand to resolve concrete inner URLs from a target domain, SERP breadcrumb string (`https://domain.com › slug-hint...`), `--path-hint`, `--title`, or `--keyword` via `/v2/map` and `/v2/search` (`site:<domain>`), with optional `--scrape` to extract clean Markdown in one operation.
- **Redirect Wrapper Safety Gate**: Updated `validate_public_url()` to block opaque Google redirect wrapper URLs (`google.com/goto` and `google.com/url`) before HTTP so scrapes never hit interstitial redirect pages.
- **Windows UTF-8 Console & Dynamic User-Agent Hygiene**: Reconfigured CLI `stdout`/`stderr` streams to UTF-8 on Windows consoles and bound `FirecrawlClient` `User-Agent` header dynamically to `__version__`.

# 0.3.4

- **Ecosystem Gold Standard & Release Gate**: Added `docs/AGENT-RECIPE.md`, `scripts/check_release.py`, `THIRD_PARTY_NOTICES.md`, `MANIFEST.in`, `assets/manifest.json`, and `python/legends_firecrawl/__main__.py` (`python -m legends_firecrawl`) aligned with the CTO Legends public release standard.
- **Native Cross-Platform Entrypoints & EDR Hygiene**: Removed legacy `bin/*.ps1` and `bin/*.cmd` shell wrapper scripts in favor of native Python console entrypoints (`lfc`, `lax`, `legends-firecrawl`) and added explicit `FIRECRAWL_API_KEY_FILE` support with symlink refusal (`Path.is_symlink()`).
- **Documentation & Asset Hygiene**: Sanitized `assets/banner.json`, updated documentation to `0.3.4`, and repaired release scope links.

# 0.3.3

- Add Python `[project.scripts]` entrypoints (`lfc`, `lax`, `legends-firecrawl`) and native `lfc alexandria` / `lax_main` routing in `python/legends_firecrawl/cli.py`.
- Replace execution-policy bypass flags in CLI launchers with direct `python -m legends_firecrawl.cli` invocation.
- Replace `.NET` `Marshal.SecureStringToBSTR` / `PtrToStringBSTR` memory marshaling in auth setup with Python standard library `getpass.getpass()`.
- Remove third-party `firecrawl-cli` `credentials.json` reading from `alexandria-src/router.js` so `getCredentials()` relies exclusively on `FIRECRAWL_API_KEY`.

# 0.3.2

- Raise minimum supported Python runtime to Python 3.11 (`requires-python = ">=3.11"`) across package metadata and multi-OS CI.
- Upgrade Node CI runtime from EOL Node 20 to Node 22 LTS, pin GitHub Actions to 40-character commit SHAs with explicit `contents: read` permissions, and upgrade `pip>=26.2.2` before package installation.

# 0.3.1

- Reject prohibited vendor integration commands before probing vendor availability, including on clean hosts.
- Supersedes the unpromoted 0.3.0 tag; its tag remains immutable.

# 0.3.0

- Portable offline evidence export, verification, manifest inventory, find, bounded/full view and scoped reuse review.
- External capture root, relative references and explicit workspace identity.
- Optional receipt output; complete response storage remains mandatory unless explicitly skipped.
- Provider failure envelopes retained; submitted Alexandria empty/error responses archived without retries.
- Metadata-only capture listing with explicit legacy inspection.

# 0.2.1

- Fix one-word Alexandria commands through CLI forwarding.
- Automatically save complete web-operation JSON and a vault reference; preserve full CLI response with capture paths. `--no-save` opts out.
- Catalog search returns compact discovery with the full catalog path; `--full` exposes full contracts.
- Capture listing returns timestamped JSON entries and raw paths; nested provider rows counted correctly.

# 0.2.0

- Retire all direct-source substitution, including Treasury; every Alexandria query uses official Firecrawl.
- Keep offline discovery, explicit paid confirmation, bounded crawl and source-labelled response captures.
- Remove savings, proxy shielding and superior-intelligence claims. No MCP runtime required.
- Preserve raw error responses, zero versus unknown costs and unique capture filenames.

# 0.2.0rc1

- Restrict default direct execution to two verified Treasury operations.
- Remove provider-level savings and scale guarantees; preserve paid envelopes and unknown costs.
- Require explicit paid confirmation; no automatic paid fallback.
- Validate pagination and fields; bound response size, timeout and process-local pacing.
- Exclude local captures and unvalidated adapters from release archives.

# Changelog

## 0.1.0 - 2026-09-25

- Router-native reset generation: de-skillified to the single registered `cto-legends` router skill (vendored pinned copy at `skills/cto-legends/SKILL.md`, router commit `6975dcb`).
- Removed per-module skill registrations (`skills/legends-firecrawl/`, `skills/legends-alexandria/`), host shims (`CLAUDE.md`, `GEMINI.md`, `LEGENDS.md`), house-only `NEXT.md`, and per-host module installers.
- `VERSION` is the authoritative version string; `pyproject.toml` reads it dynamically. Old releases and tags wiped; history preserved.
