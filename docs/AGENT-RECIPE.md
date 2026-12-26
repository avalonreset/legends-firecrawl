# legends-firecrawl Agent Recipe

This recipe is the canonical agent handoff for `legends-firecrawl`, loaded by the `cto-legends` router (`cto-legends handoff legends-firecrawl`). Do not register `legends-firecrawl` as a separate skill.

## 1. Readiness Check (`doctor`)

Before running live Firecrawl or Alexandria operations, verify local environment readiness offline:

```sh
lfc doctor --offline
python -m legends_firecrawl doctor --offline
```

For a live credit-usage verification (when `FIRECRAWL_API_KEY` is configured):

```sh
lfc doctor
```

## 2. Core CLI Workflows (`lfc` and `lax`)

| Command | Purpose |
| --- | --- |
| `lfc version` / `python -m legends_firecrawl version` | Print module version and minimum/recommended vendor CLI versions |
| `lfc doctor [--offline\|--live]` | Check module layout, Python version, `firecrawl-cli>=1.23.3` (recommended `1.32.0`), and `FIRECRAWL_API_KEY` |
| `lfc routes` / `lfc route <operation>` | List supported operations and default scope bounds |
| `lfc estimate <operation> [--limit <n>] [--formats <csv>]` | Offline scope and page ceiling estimate |
| `lfc credits` / `lfc cost` | Check live account credit usage or local usage ledger summary |
| `lfc team-usage [--view all\|historical\|queue-status\|token-usage\|token-usage-historical] [--by-api-key] [--dry-run]` | Read free team telemetry: historical credit usage (`GET /v2/team/credit-usage/historical`), scrape queue status (`GET /v2/team/queue-status`), and token usage (`GET /v2/team/token-usage[/historical]`) |
| `lfc activity [--endpoint <ep>] [--limit 1-100] [--cursor <cur>] [--dry-run]` | Read free 24-hour team API activity log (`GET /v2/team/activity`) across `scrape`, `crawl`, `batch_scrape`, `search`, `map`, `agent`, `browser`, `interact`, `alexandria`, `extract`, `llmstxt`, and `deep_research` |
| `lfc scrape <url> [--formats markdown,links,emails,phoneNumbers] [--links-include-text] [--parse-rules JSON \| --parse-rules-file path] [--network-urls globs] [--markdown-source-preference html-conversion,markdown-direct] [--receipt] [--no-save]` | Bounded single-page scrape with automatic local JSON capture. Supports deterministic contact extraction (`emails`, `phoneNumbers`), anchor text (`--links-include-text` -> `linksWithText`), declarative CSS rule extraction (`--parse-rules` / `--parse-rules-file`, up to 5 nesting levels / 100 fields, no LLM credits), network subrequest globs (`--network-urls`, 1-10 patterns, private/local hosts refused), and `--markdown-source-preference` (note: requesting `markdown-direct` alone returns HTTP 422 `SCRAPE_MARKDOWN_NOT_AVAILABLE` when a site does not publish `text/markdown`). |
| `lfc batch-scrape start (--urls u1,u2 \| --urls-file file) [--max-urls 25] [--formats markdown] [--confirm] [--dry-run]` | Start a spend-capped multi-URL batch scrape via `POST /v2/batch/scrape` (hard ceiling 100 URLs; `--confirm` required) |
| `lfc batch-scrape <status\|cancel\|errors> <job_id> [--confirm] [--dry-run]` | Check (`GET /v2/batch/scrape/{id}`), cancel (`DELETE /v2/batch/scrape/{id}`, `--confirm` required), or inspect errors (`GET /v2/batch/scrape/{id}/errors`) |
| `lfc map <url> [--limit 100] [--search <terms>]` | Discover URLs on a target domain |
| `lfc search "<query>" [--limit 5] [--scrape-results] [--include-domains a.com,b.com \| --exclude-domains c.com] [--tbs qdr:d \| --from YYYY-MM-DD --to YYYY-MM-DD] [--sources web,news,images,papers] [--categories research,pdf\|developer\|gov] [--highlights \| --no-highlights]` | Bounded web search via official Firecrawl API (`POST /v2/search`, about 2 credits per 10 results; `--scrape-results` adds scrape credits per result). Scope to a site set with `--include-domains` (or drop sites with `--exclude-domains`; mutually exclusive in house policy, max 50 hostnames), filter by recency with `--tbs` (`qdr:h/d/w/m/y` or `cdr:1,...`) OR structured ISO dates `--from` / `--to` (`YYYY-MM-DD`, mutually exclusive with `--tbs`), optionally pass `--sources` (`papers` queries the Research Index for free), and narrow source types with `--categories` (both `developer` and `gov` stand alone and cannot be combined with other categories). The removed upstream `github` category returns HTTP 400, so the Kit rewrites it to `developer` with a warning; use `--include-domains github.com` for plain web results from github.com. `--no-highlights` keeps original snippets in `description` instead of query excerpts. `lane: "ultra"` and `enrichment` are intentionally not sent by default to avoid surprise search surcharges. |
| `lfc developer "<query>" [--limit 10] [--scrape] [--confirm] [--dry-run]` | Search Firecrawl's coding-agent index (`GET /v2/search/developer`: GitHub issues, merged PRs, READMEs, curated docs) |
| `lfc research "<query>" [--limit 10] [--mode papers\|inspect\|related\|read] [--scrape] [--confirm] [--dry-run]` | Search Firecrawl's ~43M scientific paper abstract index (`GET /v2/search/research/papers`, arXiv, PubMed, bioRxiv, medRxiv). Legacy `--mode github` is deprecated because `/v2/search/research/github` was removed upstream and transparently redirects to `GET /v2/search/developer` with a deprecation warning. |
| `lfc gov "<query>" [--limit 10] [--jurisdiction us-ca] [--court scotus] [--court-type ...] [--cites ...] [--domain irs.gov] [--sources gov,web] [--method get\|post] [--scrape] [--confirm] [--dry-run]` | Search Firecrawl's Government Index (`GET`/`POST /v2/search/gov`) across federal, state, and local legal and regulatory sources |
| `lfc parse <file> [--formats markdown,links] [--query "<prompt>"] [--confirm] [--dry-run]` | Parse a local file (HTML, PDF, DOCX, DOC, ODT, RTF, XLSX, XLS; symlink refused; 1 credit estimate) via `POST /v2/parse` |
| `lfc agent "<prompt>" [--urls u1,u2] [--model spark-2] [--max-credits 25] [--confirm] [--dry-run]` | Start an AI web extraction agent via `POST /v2/agent` with default model `spark-2` and hard `--max-credits` cap (1-500). Legacy `spark-1-mini` and `spark-1-pro` remain accepted with a deprecation warning because upstream routes them to `spark-2` (they are not cheaper). |
| `lfc agent-status <job_id> [--cancel --confirm] [--dry-run]` | Check (`GET /v2/agent/{id}`) or cancel (`DELETE /v2/agent/{id}`) an agent job |
| `lfc interact <scrape_id> (--prompt "<text>" \| --code "<code>" \| --stop) [--confirm] [--dry-run]` | Execute prompt/code or stop an interactive browser session bound to a scrape (`/v2/scrape/{id}/interact`) |
| `lfc monitor <create\|list\|get\|update\|delete\|run\|checks\|check> ... [--confirm] [--dry-run]` | Manage recurring change-tracking monitors via `/v2/monitor` (`--confirm` required on mutating actions) |
| `lfc search-feedback <search_id> --rating good\|bad\|partial [--valuable-sources ...] [--missing-content ...] [--dry-run]` | Submit search quality feedback (`POST /v2/search/{searchId}/feedback`; free, refunds 1 credit on first submission) |
| `lfc feedback <job_id> --endpoint search\|scrape\|parse\|map\|jobs --rating good\|bad\|partial [--issues ...] [--note ...] [--url ...] [--page-numbers ...] [--dry-run]` | Submit unified endpoint feedback (`POST /v2/feedback`; free, respects `FIRECRAWL_NO_FEEDBACK` / `FIRECRAWL_NO_SEARCH_FEEDBACK`; non-`jobs` endpoints require at least one substantive signal) |
| `lfc resolve <domain_or_breadcrumb> [--path-hint <slug>] [--title "<title>"] [--require-candidate] [--scrape]` | Resolve an exact inner URL on a domain from a SERP breadcrumb or slug/title hint and optionally scrape it |
| `lfc scrape-serp <serp.json> [--limit N] [--resolve-goto] (--confirm \| --dry-run) [--allow-unverified-serp]` | Scrape the organic URLs of a saved legends-dataforseo SERP envelope (`--dry-run` previews targets offline). Google now wraps organic links as `google.com/goto?url=...` (no real URL in the item); those are listed under `needs_resolve` and never scraped raw. `--resolve-goto` resolves each through `resolve_url(..., require_candidate=True)` (breadcrumb host or closed-allowlist `website_name` platform such as `Reddit · r/<sub>` plus path hint and title via map/search, about 2-3 extra credits per item; never slug-guesses business names and never substitutes a platform homepage) and scrapes the inner page, recording `resolution_basis` and preserving resolved URLs in `pages` even when downstream scraping fails. Fails closed: refused before HTTP unless every organic block has `serp_integrity.verified: true` with `verified_basis` in {'independent_consensus', 'independent_consensus_repaired'} (protected, clean, not unresolved), so unverified, unprotected, missing/untrusted-basis, `suspect_decoy`, `suspect_poisoned` and `unverified_decoy` SERPs are all refused; `--serp-envelope` adds the same gate to `scrape` / `resolve`. Override only with `--allow-unverified-serp` (alias `--allow-suspect-serp`; loud warning). |
| `lfc crawl-preview <url> [--limit 25] [--max-depth 2] [--prompt "<text>" --confirm\|--dry-run]` | Offline preview of crawl bounds, or prompt-generated crawl parameters via `POST /v2/crawl/params-preview` when `--prompt` is passed |
| `lfc crawl <url> [--limit 25] [--max-depth 2] --confirm` | Execute a bounded multi-page crawl after preview confirmation |
| `lfc crawl-status <job_id>` | Check asynchronous crawl status and archive returned results |
| `lfc crawl-cancel <job_id> [--confirm] [--dry-run]` | Cancel a running crawl job via `DELETE /v2/crawl/{id}` |
| `lfc crawl-errors <job_id> [--dry-run]` | Inspect per-URL crawl errors via `GET /v2/crawl/{id}/errors` |
| `lfc crawl-active [--dry-run]` | List active team crawls via `GET /v2/crawl/active` |
| `lax search "<term>"` / `lax inspect <provider> [--full]` / `lax audit` | Offline Alexandria catalog discovery (114 providers, 797 capabilities) |
| `lax query <provider> <capability> [--options JSON] [--confirm]` | Preview (default) or submit (`--confirm`) an official Alexandria query |
| `lax captures [--legacy]` | List local Alexandria response captures |
| `lfc evidence export\|export-capture\|inventory\|find\|verify\|view\|reuse ...` | Portable offline evidence bank operations |
| `lfc --local-engine http://127.0.0.1:<port> <route> ...` | Run HTTP routes against a Firecrawl Local engine (open source, $0 provider credits). Loopback IP literals only (`127.0.0.0/8` or `[::1]`, explicit port); never read from `FIRECRAWL_API_URL` or any environment variable; the cloud `FIRECRAWL_API_KEY` is never sent (optional `FIRECRAWL_LOCAL_API_KEY` is). Target URLs still pass the public-web guard, and `--confirm` / caps still apply. Not forwarded to `lfc vendor`; mutually exclusive with `--allow-custom-api-url`. |

### Upstream surfaces reachable outside this Kit

- **Ultra Search answers & `lane: "ultra"` (`answer` field)**: `lane: "ultra"` (and hosted MCP Ultra Search) bills each called provider's own price on top of the 2 credits/10 results base rate (up to +20 credits per search; timeout capped at 20s; ZDR runs as `instant`). The usage ledger counts `answer.credits.provider + uncertain + pending` on top of `creditsUsed` (an upper bound) and records it as `credits_answer_surcharge`. `lfc search` intentionally omits `lane` and `enrichment` to avoid surprise surcharges.
- **People/company search and enrich, jobs search, shopping search**: reachable through the hosted MCP or Universal Scrape with an Alexandria provider. For batch person or company enrichment, prefer your own enrichment provider; the hosted lookup is billed per hit and can mis-bind domains.
- **Search monitors (`lfc monitor`)**: bill per check and run on the vendor's scheduler. When you already run your own scheduler, prefer scheduling `lfc search` yourself and use `monitor` only when a vendor-side judged diff (`--goal`) is worth the per-check credits. Monitor webhooks now deliver an array-wrapped `data` payload with `judgment` and `diff`; the Kit creates monitors but does not consume webhooks.

## 3. Spend Gates and Credential Discipline

- Alexandria queries (`lax query`) default to offline preview and require explicit `--confirm` before submitting a billable request.
- Multi-page crawls require running `lfc crawl-preview` first, followed by `lfc crawl ... --confirm`.
- Configure `FIRECRAWL_API_KEY` in the process environment, Windows user environment, or via `FIRECRAWL_API_KEY_FILE` pointing to an explicit regular file. Never print, log, or commit API keys.

## 4. EDR and Security Guardrails

- **No hidden consoles or execution-policy bypass wrappers**: invoke `lfc`, `lax`, `legends-firecrawl`, or `python -m legends_firecrawl` directly through standard process execution without hidden console flags or shell execution-policy bypass wrappers.
- **No parent-process tree walking**: never enumerate parent processes or inspect system process trees.
- **No browser profile or OS credential harvesting**: read credentials strictly from `FIRECRAWL_API_KEY` or an explicit `FIRECRAWL_API_KEY_FILE` path, never from local browser profile databases or OS DPAPI stores.
- **Symlink refusal**: refuse symlink paths (`Path.is_symlink()`) on file inputs, key files, and evidence packages.
- **Network allowlist**: outbound HTTPS requests are restricted to `https://api.firecrawl.dev` (or explicit HTTPS `FIRECRAWL_API_URL` with `--allow-custom-api-url`) and target public HTTP(S) URLs. The only non-public API root is an explicit `--local-engine` loopback IP literal, which never carries the cloud API key.
- **Vendor CLI command blocklist (`lfc vendor`)**: blocks vendor installers, credential/env/config mutators, and legal terms flows (`init`, `setup`, `launch`, `launcher`, `login`, `logout`, `auth`, `config`, `mcp`, `env`, `terms`, `skills`, `skills-install`, `skills-native`, `view-config`) before probing the vendor binary.
