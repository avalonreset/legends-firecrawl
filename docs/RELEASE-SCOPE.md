# Release scope: 0.4.2

Official-only scope introduced in 0.2.0 continues in 0.4.2. Version 0.4.2 adds `developer` category exclusivity alongside `gov`, structured ISO `--from`/`--to` search dates and `--sources` (`web`, `news`, `images`, `papers`), deterministic `/v2/scrape` formats (`emails`, `phoneNumbers`, `--links-include-text`, `--parse-rules`/`--parse-rules-file`, `--network-urls`, `--markdown-source-preference`), free `lfc activity` (`GET /v2/team/activity`), `lfc team-usage --view token-usage|token-usage-historical`, unified `lfc feedback` (`POST /v2/feedback`), expanded `BLOCKED_VENDOR_COMMANDS` (`env`, `terms`, `skills`, `skills-install`, `skills-native`, `view-config`), vendor CLI recommendation `1.32.0`, and the `firecrawl-mcp@3.47.0` tool snapshot. Version 0.4.1 added `lfc search` domain, time and category filters with highlights, Ultra Search answer-credit surcharge accounting in the usage ledger, and an explicit loopback-only `--local-engine` path for Firecrawl Local that never forwards the cloud key. The evidence-bank release adds portable export, integrity checks, offline views and scoped reuse review. Version 0.4.0 added fail-closed independent-consensus SERP verification (`serp_guard.VERIFIED_BASES`), redirected retired `research --mode github` to `GET /v2/search/developer` with a deprecation warning, switched `/v2/agent` default model to `spark-2` (deprecating `spark-1-mini`/`spark-1-pro`), replaced the exact vendor CLI pin with a minimum semver floor (`firecrawl-cli>=1.23.3`, recommended `1.30.0`, bumped to `1.32.0` in `0.4.2`), and expanded OpenAPI v2 routes (`crawl-cancel`, `crawl-errors`, `crawl-active`, `crawl-preview --prompt`, spend-capped `batch-scrape`, `gov`, and free `team-usage`) alongside bundled Alexandria wheel assets, SSRF/DNS/redirect hardening, and native Python CLI entrypoints (`lfc`, `lax`, `legends-firecrawl`, `python -m legends_firecrawl`). See [changelog](../CHANGELOG.md). An installed copy can be older; check its version separately.

## Official Firecrawl only

All data execution uses official Firecrawl services. All native/direct-source substitutions are retired, including the two Treasury operations briefly considered for the 0.2.0rc1 allowlist. There is no direct bypass mode or automatic native fallback in the supported product.

Alexandria queries default to a request preview and require explicit `--confirm` before submission. Multi-page crawl, `crawl-cancel`, `crawl-preview --prompt`, spend-capped `batch-scrape start`/`cancel`, SERP batch scrape (`scrape-serp`), `developer`, `research`, `gov`, local file `parse`, `agent`, `interact`, and mutating `monitor` commands enforce explicit `--confirm` and `--dry-run` gates. Other existing single-call web operations (`scrape`, `map`, `search`, `resolve`) may charge on execution; the Alexandria preview rule is not a blanket rule for every command.

## Product value

- A consistent agent-facing CLI in the `cto-legends` workflow.
- Offline catalog browsing and provider inspection.
- Bounded job controls and reviewable request submission.
- Saved response provenance and research captures.

These are workflow features. They are not a proprietary data source, a guarantee of better data than Firecrawl, or a credit-saving system. Firecrawl already offers free discovery, and its API and CLI also do not require MCP.

The saved catalog contains 114 provider labels and 797 capabilities. Those are snapshot counts, not evidence that every provider and operation has been executed successfully. Current contracts and prices may differ.

## Historical experiment

The [October 1 audit](NATIVE-LIVE-AUDIT-20261001.md) is retained as historical evidence. It found narrow field matches on Treasury, partial SEC and USAspending comparisons, CourtListener record-identity matches, incorrect YC and ESPN substitutions, and a Wayback rate-limit failure. That research does not authorize any direct execution in 0.2.0.

Earlier 72/114 classification, 63.2% savings, zero-risk access and proxy-shielding claims are withdrawn. Neither broad savings nor sustained-scale direct reliability was established. Selling managed access to public records is not evidence of a scam; maintained integration, normalization and enrichment can provide value.

Historical captures remain unchanged. Their old routing and safety labels describe prior runs and are not current product policy. Existing research notes retain their paths for provenance, with retired status displayed prominently. Future direct integration work requires a new explicit product decision; it is not a promised feature of this release.
