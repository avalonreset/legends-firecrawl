"""House command-line surface for Legends Firecrawl."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import warnings
from pathlib import Path
from typing import Any

from . import __version__
from .client import (
    ACTIVITY_ENDPOINTS,
    ApiError,
    CredentialError,
    DEFAULT_AGENT_MODEL,
    DEFAULT_BATCH_SCRAPE_MAX_URLS,
    FEEDBACK_ENDPOINTS,
    FirecrawlClient,
    GOV_COURT_TYPES,
    JOB_ID_PATTERN,
    LOCAL_ENGINE_KEY_ENV,
    SCRAPE_ALLOWED_FORMATS,
    SafetyError,
    _clean_api_key,
    _safe_local_path,
    _windows_user_environment,
    credential_status,
    estimate,
    load_routes,
    load_local_engine_credentials,
    local_engine_root,
    read_api_key_file,
    usage_summary,
)


KIT_ROOT = Path(__file__).resolve().parents[2]
MIN_VENDOR_CLI = "1.23.3"
RECOMMENDED_VENDOR_CLI = "1.32.0"
EXPECTED_VENDOR_CLI = RECOMMENDED_VENDOR_CLI
_SEMVER_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")
BLOCKED_VENDOR_COMMANDS = frozenset({
    "init",
    "setup",
    "launch",
    "launcher",
    "login",
    "logout",
    "auth",
    "config",
    "mcp",
    "env",
    "terms",
    "skills",
    "skills-install",
    "skills-native",
    "view-config",
})
_CMD_META_RE = re.compile(r'[&|<>^()%!"\r\n\x00]')


def _resolve_vendor_argv(executable: str, vendor_args: list[str]) -> list[str]:
    """Resolve vendor CLI execution safely without Windows cmd.exe batch injection."""
    for arg in vendor_args:
        if any(ch in arg for ch in ("\r", "\n", "\x00")):
            raise SafetyError("Control characters are forbidden in vendor arguments.")
    exe_path = Path(executable)
    if os.name == "nt" and not exe_path.suffix:
        cmd_sibling = exe_path.with_suffix(".cmd")
        if cmd_sibling.is_file() and not cmd_sibling.is_symlink():
            exe_path = cmd_sibling
            executable = str(cmd_sibling)
    if os.name == "nt" and exe_path.suffix.lower() in {".cmd", ".bat"}:
        node_exe = shutil.which("node")
        if node_exe and exe_path.is_file() and not exe_path.is_symlink():
            try:
                shim_text = exe_path.read_text(encoding="utf-8", errors="ignore")
                m = re.search(r'"%~dp0\\([^"]*node_modules[\\/][^"]+\.c?m?js)"', shim_text, re.I)
                if m:
                    candidate = (exe_path.parent / m.group(1).replace("\\", "/")).resolve()
                    if candidate.is_file() and not candidate.is_symlink():
                        return [node_exe, str(candidate), *vendor_args]
            except OSError:
                pass
        if any(_CMD_META_RE.search(arg) for arg in vendor_args):
            raise SafetyError(
                "Refusing to pass shell metacharacters to a Windows .cmd/.bat shim."
            )
    return [executable, *vendor_args]


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        encoding = getattr(stream, "encoding", None)
        if isinstance(encoding, str) and encoding.lower().replace("-", "") != "utf8":
            reconfigure = getattr(stream, "reconfigure", None)
            if callable(reconfigure):
                try:
                    reconfigure(encoding="utf-8", errors="replace")
                except (OSError, ValueError, AttributeError):
                    pass


def emit(payload: Any) -> None:
    _ensure_utf8_stdio()
    print(json.dumps(payload, indent=2, ensure_ascii=False))


def _parse_semver(raw: str | None) -> tuple[int, int, int] | None:
    if not isinstance(raw, str):
        return None
    m = _SEMVER_RE.search(raw.strip())
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def _vendor_cli_meets_floor(observed: str | None, *, minimum: str = MIN_VENDOR_CLI) -> bool:
    obs_ver = _parse_semver(observed)
    min_ver = _parse_semver(minimum)
    return obs_ver is not None and min_ver is not None and obs_ver >= min_ver


def _vendor_cli_version() -> tuple[str | None, str | None]:
    executable = shutil.which("firecrawl")
    if not executable:
        return None, None
    completed = subprocess.run(
        _resolve_vendor_argv(executable, ["--version"]),
        text=True,
        capture_output=True,
        check=False,
        timeout=20,
    )
    version = completed.stdout.strip() if completed.returncode == 0 else None
    return executable, version


def _runtime_layout_check() -> dict[str, Any]:
    """Wheel runtime and source recipe layouts are distinct valid installations."""
    marker = KIT_ROOT / ".legends-module"
    source_layout = marker.exists() or (KIT_ROOT / "python" / "legends_firecrawl").is_dir()
    if source_layout:
        valid = marker.is_file() and marker.read_text(encoding="utf-8").strip() == "legends-firecrawl" and (KIT_ROOT / "skills" / "cto-legends" / "SKILL.md").is_file()
        return {"name":"kit-root", "status":"pass" if valid else "fail", "detail":{"layout":"source", "path":str(KIT_ROOT), "recipes":"verified" if valid else "missing_or_invalid"}}
    try:
        routes = load_routes()
        valid = routes.get("schema") == "legends-firecrawl-routes/v1" and routes.get("version") == __version__ and isinstance(routes.get("routes"), list) and bool(routes["routes"])
    except (OSError, ValueError, AttributeError):
        valid = False
    return {"name":"kit-root", "status":"pass" if valid else "fail", "detail":{"layout":"installed_python", "path":str(Path(__file__).parent), "recipes":"not_bundled_in_wheel", "runtime_data":"verified" if valid else "missing_or_invalid"}}


def doctor(
    *, offline: bool = False, allow_custom_api_url: bool = False, local_engine: str | None = None
) -> tuple[dict[str, Any], int]:
    executable, vendor_version = _vendor_cli_version()
    auth = credential_status()
    obs_semver = _parse_semver(vendor_version)
    min_semver = _parse_semver(MIN_VENDOR_CLI)
    rec_semver = _parse_semver(RECOMMENDED_VENDOR_CLI)
    meets_floor = bool(executable and obs_semver is not None and min_semver is not None and obs_semver >= min_semver)
    below_recommended = bool(meets_floor and rec_semver is not None and obs_semver is not None and obs_semver < rec_semver)
    vendor_detail: dict[str, Any] = {
        "path": executable,
        "min_version": MIN_VENDOR_CLI,
        "recommended_version": RECOMMENDED_VENDOR_CLI,
        "observed": vendor_version,
        "meets_floor": meets_floor,
    }
    if below_recommended:
        vendor_detail["below_recommended"] = True
        vendor_detail["note"] = (
            f"Observed firecrawl-cli {vendor_version} meets minimum floor >={MIN_VENDOR_CLI}; "
            f"{RECOMMENDED_VENDOR_CLI}+ is recommended."
        )
    elif executable and vendor_version and not meets_floor:
        vendor_detail["note"] = (
            f"Observed firecrawl-cli {vendor_version} is below minimum floor >={MIN_VENDOR_CLI}; upgrade required."
        )
    checks = [
        _runtime_layout_check(),
        {"name": "python", "status": "pass", "detail": sys.version.split()[0]},
        {
            "name": "official-firecrawl-cli",
            "status": "pass" if meets_floor else "fail",
            "detail": vendor_detail,
        },
        {
            "name": "api-key",
            "status": "pass" if auth["present"] else ("skipped" if local_engine is not None else "fail"),
            "detail": auth if local_engine is None else {**auth, "note": "cloud key not used with --local-engine"},
        },
        {"name": "mcp-runtime", "status": "pass", "detail": "not installed, not required, not checked"},
    ]
    live: dict[str, Any] = {
        "status": "skipped",
        "reason": (
            "offline requested" if offline
            else "local engine selected (cloud credit-usage not probed)" if local_engine is not None
            else "auth unavailable"
        ),
    }
    if local_engine is not None:
        try:
            engine_root = local_engine_root(local_engine)
            local_creds = load_local_engine_credentials()
            checks.append({
                "name": "local-engine",
                "status": "pass",
                "detail": {
                    "root": engine_root,
                    "cloud_key_forwarded": False,
                    "local_key_present": bool(local_creds.api_key),
                    "note": "Loopback-only engine. Live readiness is not probed by doctor; run a bounded scrape to verify.",
                },
            })
        except (SafetyError, CredentialError) as exc:
            checks.append({"name": "local-engine", "status": "fail", "detail": str(exc)})
    if not offline and auth["present"] and local_engine is None:
        try:
            usage = FirecrawlClient(consumer="doctor", allow_custom_api_url=allow_custom_api_url).credit_usage()
            live = {"status": "pass", "credit_usage": usage}
        except (CredentialError, ApiError, SafetyError) as exc:
            live = {"status": "fail", "error": str(exc)}
        checks.append({"name": "live-credit-usage", "status": live["status"], "detail": live})
    failed = [item for item in checks if item["status"] == "fail"]
    result = {
        "schema": "legends-firecrawl-doctor/v1",
        "kit": "Legends Firecrawl",
        "version": __version__,
        "ready": not failed,
        "mode": "offline" if offline else "live",
        "checks": checks,
        "live": live,
        "remediation": (
            []
            if not failed
            else [
                f"Install or upgrade the official spine (firecrawl-cli>={MIN_VENDOR_CLI}, recommended {RECOMMENDED_VENDOR_CLI}) via npm if its check failed.",
                "Set FIRECRAWL_API_KEY in your environment if auth failed.",
                "Re-run doctor. Do not install or fall back to Firecrawl MCP.",
            ]
        ),
    }
    return result, 0 if result["ready"] else 1


def split_csv(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


def _parse_valuable_sources(raw: str | None) -> list[dict[str, str]] | None:
    if not raw or not raw.strip():
        return None
    text = raw.strip()
    if text.startswith(("[", "{")):
        try:
            loaded = json.loads(text)
        except json.JSONDecodeError:
            raise SafetyError("--valuable-sources must be valid JSON or a comma-separated list of URLs") from None
        entries = loaded if isinstance(loaded, list) else [loaded]
        if not entries:
            return None
        out: list[dict[str, str]] = []
        for entry in entries:
            if isinstance(entry, str) and entry.strip():
                out.append({"url": entry.strip()})
            elif isinstance(entry, dict) and isinstance(entry.get("url"), str) and entry["url"].strip():
                row: dict[str, str] = {"url": entry["url"].strip()}
                if isinstance(entry.get("reason"), str) and entry["reason"].strip():
                    row["reason"] = entry["reason"].strip()
                out.append(row)
            else:
                raise SafetyError("--valuable-sources JSON entries must be non-empty URL strings or {url, reason} objects")
        return out or None
    return [{"url": item} for item in split_csv(text)] or None


def _parse_missing_content(values: list[str] | None) -> list[dict[str, str]] | None:
    if not values:
        return None
    out: list[dict[str, str]] = []
    for raw in values:
        text = (raw or "").strip()
        if not text:
            continue
        if text.startswith(("[", "{")):
            try:
                loaded = json.loads(text)
            except json.JSONDecodeError:
                raise SafetyError("--missing-content must be valid JSON, 'topic: description', or comma-separated topics") from None
            entries = loaded if isinstance(loaded, list) else [loaded]
            for entry in entries:
                if isinstance(entry, str) and entry.strip():
                    out.append({"topic": entry.strip()})
                elif isinstance(entry, dict) and isinstance(entry.get("topic"), str) and entry["topic"].strip():
                    row: dict[str, str] = {"topic": entry["topic"].strip()}
                    if isinstance(entry.get("description"), str) and entry["description"].strip():
                        row["description"] = entry["description"].strip()
                    out.append(row)
                else:
                    raise SafetyError("--missing-content JSON entries must be non-empty topic strings or {topic, description} objects")
            continue
        for part in split_csv(text):
            if ":" in part:
                topic, desc = part.split(":", 1)
                if topic.strip():
                    row = {"topic": topic.strip()}
                    if desc.strip():
                        row["description"] = desc.strip()
                    out.append(row)
                else:
                    raise SafetyError("--missing-content entry requires a non-empty topic before ':'")
            else:
                out.append({"topic": part})
    return out[:20] or None


def _parse_inline_schema(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        raise SafetyError("Invalid JSON in --schema option") from None
    if not isinstance(parsed, dict):
        raise SafetyError("--schema must be a JSON object")
    return parsed


def _parse_inline_parse_rules(raw: str | None) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not raw.strip():
        raise SafetyError("Invalid JSON in --parse-rules option")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        raise SafetyError("Invalid JSON in --parse-rules option") from None
    if not isinstance(parsed, dict):
        raise SafetyError("--parse-rules must be a JSON object")
    return parsed


def _parse_page_numbers(raw: str | None) -> list[int] | None:
    if raw is None:
        return None
    numbers: list[int] = []
    for token in split_csv(raw):
        try:
            value = int(token)
        except ValueError:
            raise SafetyError(f"--page-numbers entries must be positive integers, got: {token!r}") from None
        if value < 1:
            raise SafetyError("--page-numbers entries must be positive integers")
        numbers.append(value)
    if not numbers:
        raise SafetyError("--page-numbers requires at least one positive integer")
    return numbers


def _monitor_kwargs(args: argparse.Namespace) -> dict[str, Any]:
    return {
        "monitor_id": getattr(args, "monitor_id", None),
        "check_id": getattr(args, "check_id", None),
        "name": getattr(args, "name", None),
        "cron": getattr(args, "cron", None),
        "schedule_text": getattr(args, "schedule_text", None),
        "timezone_name": getattr(args, "timezone_name", None),
        "page": getattr(args, "page", None),
        "scrape_urls": split_csv(getattr(args, "scrape_urls", None)) or None,
        "crawl_url": getattr(args, "crawl_url", None),
        "queries": split_csv(getattr(args, "queries", None)) or None,
        "search_window": getattr(args, "search_window", None),
        "max_results": getattr(args, "max_results", None),
        "include_domains": split_csv(getattr(args, "include_domains", None)) or None,
        "exclude_domains": split_csv(getattr(args, "exclude_domains", None)) or None,
        "webhook_url": getattr(args, "webhook_url", None),
        "webhook_events": split_csv(getattr(args, "webhook_events", None)) or None,
        "email_recipients": split_csv(getattr(args, "email", None)) or None,
        "retention_days": getattr(args, "retention_days", None),
        "goal": getattr(args, "goal", None),
        "state": getattr(args, "state", None),
        "limit": getattr(args, "limit", None),
        "offset": getattr(args, "offset", None),
        "skip": getattr(args, "skip", None),
        "page_status": getattr(args, "page_status", None),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lfc", description="Legends Firecrawl house spine")
    parser.add_argument(
        "--allow-custom-api-url",
        action="store_true",
        help="Allow a custom HTTPS FIRECRAWL_API_URL outside api.firecrawl.dev",
    )
    parser.add_argument(
        "--local-engine",
        metavar="URL",
        help=(
            "Send API calls to a Firecrawl Local engine on a literal loopback address "
            "(for example http://127.0.0.1:3002). Never read from the environment; the cloud "
            "FIRECRAWL_API_KEY is not sent (optional FIRECRAWL_LOCAL_API_KEY is)."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("version")
    doctor_parser = sub.add_parser("doctor")
    doctor_mode = doctor_parser.add_mutually_exclusive_group()
    doctor_mode.add_argument("--offline", action="store_true", help="Run offline readiness checks only")
    doctor_mode.add_argument("--live", action="store_true", help="Run live API credit-usage check (default)")
    sub.add_parser("routes")
    route = sub.add_parser("route")
    route.add_argument("operation")
    estimate_parser = sub.add_parser("estimate")
    estimate_parser.add_argument("operation")
    estimate_parser.add_argument("--limit", type=int)
    estimate_parser.add_argument("--formats")
    sub.add_parser("cost")
    sub.add_parser("credits")
    team_usage_cmd = sub.add_parser(
        "team-usage",
        help="Read free team telemetry (historical credit usage, token usage, and scrape queue status)",
    )
    team_usage_cmd.add_argument(
        "--view",
        choices=["all", "historical", "queue-status", "token-usage", "token-usage-historical"],
        default="all",
        help="Telemetry view to fetch (default all)",
    )
    team_usage_cmd.add_argument(
        "--by-api-key",
        action="store_true",
        help="Break down historical credit or token usage by API key",
    )
    team_usage_cmd.add_argument("--dry-run", action="store_true")

    activity_cmd = sub.add_parser(
        "activity",
        help="List recent 24h team API activity via GET /v2/team/activity (free, read-only)",
    )
    activity_cmd.add_argument(
        "--endpoint",
        choices=sorted(ACTIVITY_ENDPOINTS),
        help="Optional endpoint filter",
    )
    activity_cmd.add_argument("--limit", type=int, help="Maximum entries per page (1-100, default 50 upstream)")
    activity_cmd.add_argument("--cursor", help="Pagination cursor returned by a previous activity call")
    activity_cmd.add_argument("--dry-run", action="store_true")
    evidence_parser = sub.add_parser("evidence", add_help=False, help="Portable offline evidence bank operations")
    evidence_parser.add_argument("args", nargs=argparse.REMAINDER)
    alexandria_parser = sub.add_parser("alexandria", add_help=False, help="Offline Alexandria catalog and bounded query routing")
    alexandria_parser.add_argument("args", nargs=argparse.REMAINDER)

    scrape = sub.add_parser("scrape")
    scrape.add_argument("url")
    scrape.add_argument(
        "--formats",
        default="markdown",
        help="Comma-separated formats: markdown, html, rawHtml, links, images, summary, branding, emails, phoneNumbers",
    )
    scrape.add_argument("--max-age-ms", type=int, default=86_400_000)
    scrape.add_argument("--country", default="US")
    scrape.add_argument("--full-page", action="store_true", help="include navigation and footer content")
    scrape.add_argument(
        "--links-include-text",
        action="store_true",
        help="Include resolved anchor text in linksWithText alongside links",
    )
    scrape_parse_group = scrape.add_mutually_exclusive_group()
    scrape_parse_group.add_argument(
        "--parse-rules",
        help="Inline JSON CSS selector rules object for deterministic parse format (no LLM credits)",
    )
    scrape_parse_group.add_argument(
        "--parse-rules-file",
        help="Path to JSON CSS selector rules file for deterministic parse format (symlinks refused)",
    )
    scrape.add_argument(
        "--network-urls",
        help="Comma-separated URL glob patterns (1-10, starting with http://, https://, or *://) for network format capture",
    )
    scrape.add_argument(
        "--markdown-source-preference",
        help="Comma-separated markdown source preference order: html-conversion,markdown-direct (markdown-direct alone returns HTTP 422 if unavailable)",
    )

    scrape_serp = sub.add_parser("scrape-serp", help="Scrape organic URLs from a saved legends-dataforseo SERP envelope")
    scrape_serp.add_argument("envelope", help="Saved legends-dataforseo SERP JSON (serp --output file)")
    scrape_serp.add_argument("--limit", type=int, default=10)
    scrape_serp.add_argument("--formats", default="markdown")
    scrape_serp.add_argument("--max-age-ms", type=int, default=86_400_000)
    scrape_serp.add_argument("--country", default="US")
    scrape_serp.add_argument("--full-page", action="store_true", help="include navigation and footer content")
    scrape_serp.add_argument("--confirm", action="store_true", help="required: scrapes one page per URL")
    scrape_serp.add_argument("--dry-run", action="store_true", help="preview SERP targets and integrity verdict without HTTP calls")
    scrape_serp.add_argument("--resolve-goto", action="store_true",
                             help="resolve google.com/goto-wrapped results via map/search before scraping (extra credits)")

    mapping = sub.add_parser("map")
    mapping.add_argument("url")
    mapping.add_argument("--limit", type=int, default=100)
    mapping.add_argument("--search")
    mapping.add_argument("--sitemap", choices=["only", "include", "skip"], default="include")
    mapping.add_argument("--include-subdomains", action="store_true")

    search = sub.add_parser("search")
    search.add_argument("query")
    search.add_argument("--limit", type=int, default=5)
    search.add_argument("--country", default="US")
    search.add_argument("--location")
    search.add_argument("--scrape-results", action="store_true")
    search_domains = search.add_mutually_exclusive_group()
    search_domains.add_argument("--include-domains", help="comma-separated hostnames to restrict results to")
    search_domains.add_argument("--exclude-domains", help="comma-separated hostnames to leave out of results")
    search.add_argument("--tbs", help="time filter, e.g. qdr:h, qdr:d, qdr:w, qdr:m, qdr:y or cdr:1,cd_min:MM/DD/YYYY,cd_max:MM/DD/YYYY (mutually exclusive with --from/--to)")
    search.add_argument("--from", dest="date_from", help="inclusive ISO start date YYYY-MM-DD (mutually exclusive with --tbs)")
    search.add_argument("--to", dest="date_to", help="inclusive ISO end date YYYY-MM-DD (mutually exclusive with --tbs)")
    search.add_argument(
        "--sources",
        help="comma-separated search sources: web, news, images, papers (default web; papers is free)",
    )
    search.add_argument(
        "--categories",
        help="comma-separated: research, pdf, developer, gov (developer and gov each stand alone; removed github is rewritten to developer)",
    )
    search_hl = search.add_mutually_exclusive_group()
    search_hl.add_argument("--highlights", dest="highlights", action="store_const", const=True, default=None,
                           help="request query-relevant excerpts in result descriptions")
    search_hl.add_argument("--no-highlights", dest="highlights", action="store_const", const=False,
                           help="keep original search snippets in result descriptions")

    resolve = sub.add_parser("resolve")
    resolve.add_argument("target", help="Target domain, URL, or SERP breadcrumb string")
    resolve.add_argument("--path-hint", help="Breadcrumb slug or URL path hint to match")
    resolve.add_argument("--title", help="Page title to match on the domain")
    resolve.add_argument("--keyword", help="Search keyword context")
    resolve.add_argument("--limit", type=int, default=25)
    resolve.add_argument("--scrape", action="store_true", help="Also scrape the resolved inner URL")
    resolve.add_argument("--formats", default="markdown")
    resolve.add_argument("--max-age-ms", type=int, default=86_400_000)
    resolve.add_argument("--full-page", action="store_true", help="include navigation and footer content")
    resolve.add_argument("--require-candidate", action="store_true", help="refuse to substitute site homepage when no inner candidate matches")
    resolve.add_argument("--country", default="US")

    crawl_preview_cmd = sub.add_parser(
        "crawl-preview",
        help="Preview crawl bounds offline or generate crawl parameters via POST /v2/crawl/params-preview (--prompt)",
    )
    crawl_preview_cmd.add_argument("url")
    crawl_preview_cmd.add_argument("--limit", type=int, default=25)
    crawl_preview_cmd.add_argument("--max-depth", type=int, default=2)
    crawl_preview_cmd.add_argument("--include-paths")
    crawl_preview_cmd.add_argument("--exclude-paths")
    crawl_preview_cmd.add_argument("--prompt", help="Natural-language prompt for POST /v2/crawl/params-preview")
    crawl_preview_cmd.add_argument("--confirm", action="store_true")
    crawl_preview_cmd.add_argument("--dry-run", action="store_true")

    crawl = sub.add_parser("crawl")
    crawl.add_argument("url")
    crawl.add_argument("--limit", type=int, default=25)
    crawl.add_argument("--max-depth", type=int, default=2)
    crawl.add_argument("--include-paths")
    crawl.add_argument("--exclude-paths")
    crawl.add_argument("--confirm", action="store_true")

    status = sub.add_parser("crawl-status")
    status.add_argument("job_id")

    crawl_cancel_cmd = sub.add_parser("crawl-cancel", help="Cancel a running crawl job via DELETE /v2/crawl/{id}")
    crawl_cancel_cmd.add_argument("job_id")
    crawl_cancel_cmd.add_argument("--confirm", action="store_true")
    crawl_cancel_cmd.add_argument("--dry-run", action="store_true")

    crawl_errors_cmd = sub.add_parser("crawl-errors", help="Inspect crawl job errors via GET /v2/crawl/{id}/errors")
    crawl_errors_cmd.add_argument("job_id")
    crawl_errors_cmd.add_argument("--dry-run", action="store_true")

    crawl_active_cmd = sub.add_parser("crawl-active", help="List active crawls for the team via GET /v2/crawl/active")
    crawl_active_cmd.add_argument("--dry-run", action="store_true")

    batch_cmd = sub.add_parser("batch-scrape", help="Manage multi-URL batch scrapes via /v2/batch/scrape")
    batch_sub = batch_cmd.add_subparsers(dest="batch_action", required=True)
    batch_start = batch_sub.add_parser("start", help="Start a bounded batch scrape via POST /v2/batch/scrape")
    batch_start.add_argument("--urls", help="Comma-separated public URLs to scrape")
    batch_start.add_argument("--urls-file", help="Path to newline-delimited URLs file (symlinks refused)")
    batch_start.add_argument("--formats", default="markdown")
    batch_start.add_argument("--max-urls", type=int, default=DEFAULT_BATCH_SCRAPE_MAX_URLS, help="Spend-cap URL ceiling (1-100, default 25)")
    batch_start.add_argument("--max-concurrency", type=int, help="Optional concurrency cap (1-20)")
    batch_start.add_argument("--ignore-invalid-urls", action="store_true")
    batch_start.add_argument("--full-page", action="store_true", help="include navigation and footer content")
    batch_start.add_argument("--max-age-ms", type=int, default=86_400_000)
    batch_start.add_argument("--country", default="US")
    batch_start.add_argument("--confirm", action="store_true")
    batch_start.add_argument("--dry-run", action="store_true")

    batch_status = batch_sub.add_parser("status", help="Check batch scrape status via GET /v2/batch/scrape/{id}")
    batch_status.add_argument("job_id")
    batch_status.add_argument("--dry-run", action="store_true")

    batch_cancel = batch_sub.add_parser("cancel", help="Cancel a batch scrape job via DELETE /v2/batch/scrape/{id}")
    batch_cancel.add_argument("job_id")
    batch_cancel.add_argument("--confirm", action="store_true")
    batch_cancel.add_argument("--dry-run", action="store_true")

    batch_errors = batch_sub.add_parser("errors", help="Inspect batch scrape errors via GET /v2/batch/scrape/{id}/errors")
    batch_errors.add_argument("job_id")
    batch_errors.add_argument("--dry-run", action="store_true")

    for bp in (batch_start, batch_status, batch_cancel, batch_errors):
        bp.add_argument("--receipt", action="store_true", help="Print archive receipt only; full response remains saved")
        bp.add_argument("--workspace", help="Client/project identity recorded with capture")
        bp.add_argument("--no-save", action="store_true", help="Skip automatic full response archive")

    developer = sub.add_parser(
        "developer",
        help="Search Firecrawl coding-agent index (GitHub issues, PRs, READMEs, curated docs)",
    )
    developer.add_argument("query")
    developer.add_argument("--limit", type=int, default=10)
    developer.add_argument("--scrape", action="store_true", help="Also scrape returned public URLs")
    developer.add_argument("--formats", default="markdown")
    developer.add_argument("--country", default="US")
    developer.add_argument("--confirm", action="store_true")
    developer.add_argument("--dry-run", action="store_true")

    research = sub.add_parser(
        "research",
        help="Search Firecrawl scientific paper abstract index (arXiv, PubMed, bioRxiv, medRxiv)",
    )
    research.add_argument("query", nargs="?", default="")
    research.add_argument("--limit", type=int, default=10)
    research.add_argument("--scrape", action="store_true", help="Also scrape returned public URLs")
    research.add_argument("--formats", default="markdown")
    research.add_argument("--country", default="US")
    research.add_argument(
        "--mode",
        choices=["papers", "inspect", "related", "read", "github"],
        default="papers",
        help="Research mode (github is a deprecated alias that redirects to GET /v2/search/developer)",
    )
    research.add_argument("--authors", help="Comma-separated author substring filters")
    research.add_argument("--categories", help="Comma-separated arXiv taxonomy category filters")
    research.add_argument("--from", dest="date_from", help="Lower bound date (YYYY-MM-DD)")
    research.add_argument("--to", dest="date_to", help="Upper bound date (YYYY-MM-DD)")
    research.add_argument("--paper-id", help="Paper ID for inspect/read modes")
    research.add_argument("--seed-ids", help="Comma-separated seed paper IDs for related mode")
    research.add_argument("--intent", help="Ranking intent for related mode")
    research.add_argument("--relation-mode", choices=["similar", "citers", "references"])
    research.add_argument("--rerank", action="store_true")
    research.add_argument("--question", help="Question for read mode")
    research.add_argument("--confirm", action="store_true")
    research.add_argument("--dry-run", action="store_true")

    gov_cmd = sub.add_parser(
        "gov",
        help="Search Firecrawl Government Index (GET/POST /v2/search/gov)",
    )
    gov_cmd.add_argument("query")
    gov_cmd.add_argument("--limit", type=int, default=10)
    gov_cmd.add_argument("--jurisdiction", help="Jurisdiction filter (e.g. us, us-ca, us-dc)")
    gov_cmd.add_argument("--court", help="CourtListener court id (e.g. scotus, ca9, nysd)")
    gov_cmd.add_argument("--court-type", choices=sorted(GOV_COURT_TYPES), help="Court type filter")
    gov_cmd.add_argument("--cites", action="append", help="Citation filter (repeatable or comma-separated, max 32)")
    gov_cmd.add_argument("--domain", help="Restrict results to one domain (e.g. irs.gov)")
    gov_cmd.add_argument("--sources", help="Comma-separated sources: gov,web")
    gov_cmd.add_argument("--method", choices=["get", "post", "GET", "POST"], default="get", help="HTTP method (GET or POST)")
    gov_cmd.add_argument("--scrape", action="store_true", help="Also scrape returned public URLs")
    gov_cmd.add_argument("--formats", default="markdown")
    gov_cmd.add_argument("--country", default="US")
    gov_cmd.add_argument("--confirm", action="store_true")
    gov_cmd.add_argument("--dry-run", action="store_true")

    parse_cmd = sub.add_parser(
        "parse",
        help="Parse a local file (HTML, PDF, DOCX, DOC, ODT, RTF, XLSX, XLS) via /v2/parse",
    )
    parse_cmd.add_argument("file", help="Path to local file to parse")
    parse_cmd.add_argument("--formats", default="markdown")
    parse_cmd.add_argument("--full-page", action="store_true", help="Disable onlyMainContent")
    parse_cmd.add_argument("--query", help="Ask a question about the parsed document")
    parse_cmd.add_argument("--include-tags")
    parse_cmd.add_argument("--exclude-tags")
    parse_cmd.add_argument("--timeout-ms", type=int)
    parse_cmd.add_argument("--confirm", action="store_true")
    parse_cmd.add_argument("--dry-run", action="store_true")

    agent_cmd = sub.add_parser("agent", help="Start an AI web extraction agent via POST /v2/agent")
    agent_cmd.add_argument("prompt")
    agent_cmd.add_argument("--urls", help="Comma-separated URLs to focus extraction on")
    agent_cmd.add_argument(
        "--model",
        choices=["spark-2", "spark-1-mini", "spark-1-pro"],
        default=DEFAULT_AGENT_MODEL,
        help="Agent model (default spark-2; spark-1-mini and spark-1-pro are deprecated upstream and route to spark-2)",
    )
    agent_cmd.add_argument("--max-credits", type=int, default=25, help="Hard credit cap (1-500, default 25)")
    agent_cmd.add_argument("--schema", help="Inline JSON schema object")
    agent_cmd.add_argument("--schema-file", help="Path to JSON schema file")
    agent_cmd.add_argument("--strict-urls", action="store_true")
    agent_cmd.add_argument("--confirm", action="store_true")
    agent_cmd.add_argument("--dry-run", action="store_true")

    agent_status = sub.add_parser("agent-status", help="Check or cancel an agent job via /v2/agent/{id}")
    agent_status.add_argument("job_id")
    agent_status.add_argument("--cancel", action="store_true", help="Cancel the running agent job")
    agent_status.add_argument("--confirm", action="store_true")
    agent_status.add_argument("--dry-run", action="store_true")

    interact_cmd = sub.add_parser("interact", help="Run prompt/code or stop an interactive scrape browser session")
    interact_cmd.add_argument("scrape_id")
    interact_cmd.add_argument("--prompt")
    interact_cmd.add_argument("--code")
    interact_cmd.add_argument("--language", choices=["node", "python", "bash"], default="node")
    interact_cmd.add_argument("--timeout", type=int)
    interact_cmd.add_argument("--stop", action="store_true")
    interact_cmd.add_argument("--confirm", action="store_true")
    interact_cmd.add_argument("--dry-run", action="store_true")

    monitor_cmd = sub.add_parser("monitor", help="Manage recurring content change monitors via /v2/monitor")
    monitor_sub = monitor_cmd.add_subparsers(dest="monitor_action", required=True)
    mon_create = monitor_sub.add_parser("create")
    mon_create.add_argument("--name", required=True)
    mon_create.add_argument("--cron")
    mon_create.add_argument("--schedule", dest="schedule_text")
    mon_create.add_argument("--timezone", dest="timezone_name", default="UTC")
    mon_create.add_argument("--page")
    mon_create.add_argument("--scrape-urls")
    mon_create.add_argument("--crawl-url")
    mon_create.add_argument("--queries")
    mon_create.add_argument("--search-window")
    mon_create.add_argument("--max-results", type=int)
    mon_create.add_argument("--include-domains")
    mon_create.add_argument("--exclude-domains")
    mon_create.add_argument("--webhook-url")
    mon_create.add_argument("--webhook-events")
    mon_create.add_argument("--email")
    mon_create.add_argument("--retention-days", type=int)
    mon_create.add_argument("--goal")

    mon_list = monitor_sub.add_parser("list")
    mon_list.add_argument("--limit", type=int)
    mon_list.add_argument("--offset", type=int)

    mon_get = monitor_sub.add_parser("get")
    mon_get.add_argument("monitor_id")

    mon_update = monitor_sub.add_parser("update")
    mon_update.add_argument("monitor_id")
    mon_update.add_argument("--name")
    mon_update.add_argument("--goal")
    mon_update.add_argument("--cron")
    mon_update.add_argument("--schedule", dest="schedule_text")
    mon_update.add_argument("--timezone", dest="timezone_name")
    mon_update.add_argument("--state", choices=["active", "paused"])
    mon_update.add_argument("--retention-days", type=int)

    mon_delete = monitor_sub.add_parser("delete")
    mon_delete.add_argument("monitor_id")

    mon_run = monitor_sub.add_parser("run")
    mon_run.add_argument("monitor_id")

    mon_checks = monitor_sub.add_parser("checks")
    mon_checks.add_argument("monitor_id")
    mon_checks.add_argument("--limit", type=int)
    mon_checks.add_argument("--offset", type=int)

    mon_check = monitor_sub.add_parser("check")
    mon_check.add_argument("monitor_id")
    mon_check.add_argument("check_id")
    mon_check.add_argument("--limit", type=int)
    mon_check.add_argument("--skip", type=int)
    mon_check.add_argument("--page-status", choices=["same", "new", "changed", "removed", "error"])

    for mon_p in (mon_create, mon_list, mon_get, mon_update, mon_delete, mon_run, mon_checks, mon_check):
        mon_p.add_argument("--confirm", action="store_true")
        mon_p.add_argument("--dry-run", action="store_true")
        mon_p.add_argument("--receipt", action="store_true", help="Print archive receipt only; full response remains saved")
        mon_p.add_argument("--workspace", help="Client/project identity recorded with capture")
        mon_p.add_argument("--no-save", action="store_true", help="Skip automatic full response archive")

    sf_cmd = sub.add_parser("search-feedback", help="Submit search feedback for a searchId (free; 1-credit refund on first submit)")
    sf_cmd.add_argument("search_id")
    sf_cmd.add_argument("--rating", required=True, choices=["good", "bad", "partial"])
    sf_cmd.add_argument("--valuable-sources", help="Comma-separated URLs or JSON array of {url, reason}")
    sf_cmd.add_argument("--missing-content", action="append", help="Missing topic(s) or JSON array of {topic, description}")
    sf_cmd.add_argument("--query-suggestions")
    sf_cmd.add_argument("--dry-run", action="store_true")

    fb_cmd = sub.add_parser("feedback", help="Submit unified v2 endpoint feedback via POST /v2/feedback (free)")
    fb_cmd.add_argument("job_id", help="Job UUID (search/scrape/parse/map) or job_<hex> handle (jobs)")
    fb_cmd.add_argument("--endpoint", required=True, choices=sorted(FEEDBACK_ENDPOINTS), help="Endpoint to rate")
    fb_cmd.add_argument("--rating", required=True, choices=["good", "bad", "partial"])
    fb_cmd.add_argument("--issues", help="Comma-separated issue slugs (e.g. missing_content,stale_data)")
    fb_cmd.add_argument("--tags", help="Comma-separated tag slugs")
    fb_cmd.add_argument("--note", help="Free-text explanation (max 4000 chars)")
    fb_cmd.add_argument("--objective", help="Optional job objective (max 2000 chars)")
    fb_cmd.add_argument("--url", help="Relevant public URL")
    fb_cmd.add_argument("--page-numbers", help="Comma-separated positive page numbers (e.g. 1,2,5)")
    fb_cmd.add_argument("--valuable-sources", help="Comma-separated URLs or JSON array of {url, reason}")
    fb_cmd.add_argument("--missing-content", action="append", help="Missing topic(s) or JSON array of {topic, description}")
    fb_cmd.add_argument("--query-suggestions")
    fb_cmd.add_argument("--external-request-id", help="Optional caller correlation id (max 128 chars)")
    fb_cmd.add_argument("--dry-run", action="store_true")

    for guarded in (scrape, resolve, scrape_serp):
        if guarded is not scrape_serp:
            guarded.add_argument("--serp-envelope", help="SERP envelope the target came from; refused unless verified")
        guarded.add_argument("--allow-unverified-serp", "--allow-suspect-serp", dest="allow_suspect_serp",
                             action="store_true",
                             help="Override the fail-closed refusal of a SERP whose serp_integrity.verified is not true "
                                  "(unverified, unprotected, suspect or unverified_decoy; loud warning)")

    for capture_parser in (
        team_usage_cmd,
        activity_cmd,
        scrape,
        scrape_serp,
        mapping,
        search,
        resolve,
        crawl_preview_cmd,
        crawl,
        status,
        crawl_cancel_cmd,
        crawl_errors_cmd,
        crawl_active_cmd,
        developer,
        research,
        gov_cmd,
        parse_cmd,
        agent_cmd,
        agent_status,
        interact_cmd,
        sf_cmd,
        fb_cmd,
    ):
        capture_parser.add_argument("--receipt", action="store_true", help="Print archive receipt only; full response remains saved")
        capture_parser.add_argument("--workspace", help="Client/project identity recorded with capture")
        capture_parser.add_argument("--no-save", action="store_true", help="Skip automatic full response archive")

    vendor = sub.add_parser("vendor")
    vendor.add_argument("args", nargs=argparse.REMAINDER)
    return parser


def lax_main(argv: list[str] | None = None) -> int:
    command_line = list(argv) if argv is not None else sys.argv[1:]
    pkg_dir = Path(__file__).resolve().parent
    if os.environ.get("LEGENDS_FIRECRAWL_HOME"):
        root = Path(os.environ["LEGENDS_FIRECRAWL_HOME"]).expanduser()
        script_path = root / "alexandria-src" / "cli.js"
    elif (KIT_ROOT / "alexandria-src" / "cli.js").is_file():
        script_path = KIT_ROOT / "alexandria-src" / "cli.js"
    else:
        script_path = pkg_dir / "alexandria-src" / "cli.js"
    try:
        script_path = _safe_local_path(script_path)
    except SafetyError as exc:
        emit({"status": "error", "message": str(exc)})
        return 2
    if not script_path.is_file():
        emit({"status": "error", "message": f"Alexandria CLI not found at {script_path}. Run from a legends-firecrawl checkout or installed package."})
        return 2
    node_exe = shutil.which("node")
    if not node_exe:
        emit({"status": "error", "message": "Node.js executable ('node') not found on PATH."})
        return 2
    env = os.environ.copy()
    try:
        if env.get("FIRECRAWL_API_KEY") and env["FIRECRAWL_API_KEY"].strip():
            env["FIRECRAWL_API_KEY"] = _clean_api_key(env["FIRECRAWL_API_KEY"], "FIRECRAWL_API_KEY")
        elif env.get("FIRECRAWL_API_KEY_FILE"):
            env["FIRECRAWL_API_KEY"] = read_api_key_file(env["FIRECRAWL_API_KEY_FILE"])
        elif env.get("FIRECRAWL_DISABLE_USER_ENV") != "1":
            user_key = _windows_user_environment("FIRECRAWL_API_KEY")
            if user_key and user_key.strip():
                env["FIRECRAWL_API_KEY"] = _clean_api_key(user_key, "FIRECRAWL_API_KEY")
    except (CredentialError, SafetyError) as exc:
        emit({"status": "error", "message": str(exc)})
        return 2
    completed = subprocess.run([node_exe, str(script_path), *command_line], env=env, check=False)
    return completed.returncode


def main(argv: list[str] | None = None) -> int:
    command_line = list(argv) if argv is not None else sys.argv[1:]
    if command_line and command_line[0] == 'evidence':
        from .evidence import main as evidence_main
        return evidence_main(command_line[1:])
    if command_line and command_line[0] == 'alexandria':
        return lax_main(command_line[1:])
    if command_line and command_line[0] == 'vendor':
        args = argparse.Namespace(command="vendor", args=command_line[1:], allow_custom_api_url=False)
    elif len(command_line) >= 2 and command_line[0] == '--allow-custom-api-url' and command_line[1] == 'vendor':
        args = argparse.Namespace(command="vendor", args=command_line[2:], allow_custom_api_url=True)
    else:
        args = build_parser().parse_args(argv)
    allow_custom_url = bool(getattr(args, "allow_custom_api_url", False))
    local_engine = getattr(args, "local_engine", None)
    try:
        if local_engine is not None:
            if allow_custom_url:
                raise SafetyError("--local-engine and --allow-custom-api-url are mutually exclusive.")
            if args.command in {"vendor", "alexandria"}:
                raise SafetyError(f"--local-engine applies to lfc HTTP routes only; it is not supported for '{args.command}'.")
            local_engine_root(local_engine)
        if args.command == "evidence":
            from .evidence import main as evidence_main
            return evidence_main(args.args)
        if args.command == "alexandria":
            return lax_main(args.args)
        if args.command == "version":
            emit({
                "kit_version": __version__,
                "vendor_cli_min": MIN_VENDOR_CLI,
                "vendor_cli_recommended": RECOMMENDED_VENDOR_CLI,
                "vendor_cli_expected": EXPECTED_VENDOR_CLI,
            })
            return 0
        if args.command == "doctor":
            result, code = doctor(offline=args.offline, allow_custom_api_url=allow_custom_url, local_engine=local_engine)
            emit(result)
            return code
        if args.command == "routes":
            emit(load_routes())
            return 0
        if args.command == "route":
            from .client import route_for

            emit(route_for(args.operation))
            return 0
        if args.command == "estimate":
            emit(estimate(args.operation, limit=args.limit, formats=split_csv(args.formats)))
            return 0
        if args.command == "cost":
            emit(usage_summary())
            return 0
        if args.command == "vendor":
            lowered: set[str] = set()
            for value in args.args:
                cleaned_val = str(value).strip().lower().lstrip("-")
                if cleaned_val:
                    lowered.add(cleaned_val)
                    lowered.add(cleaned_val.split("=", 1)[0])
            if lowered & BLOCKED_VENDOR_COMMANDS:
                raise SafetyError("vendor integration installers and credential/config mutators are blocked; use the house setup scripts")
            for raw_arg in args.args:
                if any(ch in str(raw_arg) for ch in ("\r", "\n", "\x00")):
                    raise SafetyError("Control characters are forbidden in vendor arguments.")
            executable, _ = _vendor_cli_version()
            if not executable:
                raise SafetyError(
                    f"official firecrawl CLI is missing; install firecrawl-cli>={MIN_VENDOR_CLI} "
                    f"(recommended {RECOMMENDED_VENDOR_CLI}) via npm"
                )
            return subprocess.call(_resolve_vendor_argv(executable, list(args.args)))

        if args.command == "team-usage":
            tu_plan = FirecrawlClient.team_usage_preview(args.view, by_api_key=args.by_api_key)
            if args.dry_run:
                emit(tu_plan)
                return 0
        elif args.command == "activity":
            act_plan = FirecrawlClient.team_activity_preview(
                endpoint=args.endpoint,
                limit=args.limit,
                cursor=args.cursor,
            )
            if args.dry_run:
                emit(act_plan)
                return 0

        if args.command == "crawl-preview":
            if args.prompt is not None:
                cp_plan = FirecrawlClient.crawl_params_preview_plan(args.url, args.prompt)
                if args.dry_run:
                    emit(cp_plan)
                    return 0
                if not args.confirm:
                    raise SafetyError(
                        "crawl-preview --prompt calls POST /v2/crawl/params-preview and requires --confirm (or pass --dry-run to preview)"
                    )
            else:
                emit(
                    FirecrawlClient.crawl_preview(
                        args.url,
                        limit=args.limit,
                        max_depth=args.max_depth,
                        include_paths=split_csv(args.include_paths),
                        exclude_paths=split_csv(args.exclude_paths),
                    )
                )
                return 0

        if args.command == "crawl" and not args.confirm:
            raise SafetyError("crawl is multi-page and requires --confirm after reviewing crawl-preview")

        if args.command == "crawl-cancel":
            cc_plan = FirecrawlClient.crawl_cancel_preview(args.job_id)
            if args.dry_run:
                emit(cc_plan)
                return 0
            if not args.confirm:
                raise SafetyError("cancelling a crawl job requires --confirm (or pass --dry-run to preview)")
        elif args.command == "crawl-errors":
            jid = args.job_id.strip()
            if not JOB_ID_PATTERN.fullmatch(jid):
                raise SafetyError("crawl job id format is invalid")
            if args.dry_run:
                emit({
                    "operation": "crawl-errors",
                    "dry_run": True,
                    "requires_confirm": False,
                    "method": "GET",
                    "path": f"/v2/crawl/{jid}/errors",
                    "job_id": jid,
                    "estimated_credits": 0,
                })
                return 0
        elif args.command == "crawl-active":
            if args.dry_run:
                emit({
                    "operation": "crawl-active",
                    "dry_run": True,
                    "requires_confirm": False,
                    "method": "GET",
                    "path": "/v2/crawl/active",
                    "estimated_credits": 0,
                })
                return 0
        elif args.command == "batch-scrape":
            if args.batch_action == "start":
                bs_plan = FirecrawlClient.batch_scrape_preview(
                    split_csv(args.urls),
                    urls_file=args.urls_file,
                    formats=split_csv(args.formats),
                    only_main_content=not args.full_page,
                    max_age_ms=args.max_age_ms,
                    country=args.country,
                    max_urls=args.max_urls,
                    max_concurrency=args.max_concurrency,
                    ignore_invalid_urls=args.ignore_invalid_urls,
                )
                if args.dry_run:
                    emit(bs_plan)
                    return 0
                if not args.confirm:
                    raise SafetyError(
                        f"batch-scrape scrapes {bs_plan['url_count']} URLs and requires --confirm (or pass --dry-run to preview)"
                    )
            elif args.batch_action in {"status", "errors"}:
                jid = args.job_id.strip()
                if not JOB_ID_PATTERN.fullmatch(jid):
                    raise SafetyError("batch-scrape job id format is invalid")
                if args.dry_run:
                    suffix = "/errors" if args.batch_action == "errors" else ""
                    emit({
                        "operation": "batch-scrape",
                        "action": args.batch_action,
                        "dry_run": True,
                        "requires_confirm": False,
                        "method": "GET",
                        "path": f"/v2/batch/scrape/{jid}{suffix}",
                        "job_id": jid,
                        "estimated_credits": 0,
                    })
                    return 0
            elif args.batch_action == "cancel":
                jid = args.job_id.strip()
                if not JOB_ID_PATTERN.fullmatch(jid):
                    raise SafetyError("batch-scrape job id format is invalid")
                if args.dry_run:
                    emit({
                        "operation": "batch-scrape",
                        "action": "cancel",
                        "dry_run": True,
                        "requires_confirm": True,
                        "method": "DELETE",
                        "path": f"/v2/batch/scrape/{jid}",
                        "job_id": jid,
                        "estimated_credits": 0,
                    })
                    return 0
                if not args.confirm:
                    raise SafetyError("cancelling a batch-scrape job requires --confirm (or pass --dry-run to preview)")

        if args.command == "developer":
            dev_plan = FirecrawlClient.developer_preview(
                args.query,
                limit=args.limit,
                scrape=args.scrape,
                formats=split_csv(args.formats),
            )
            if args.dry_run:
                emit(dev_plan)
                return 0
            if not args.confirm:
                raise SafetyError("developer search requires --confirm (or pass --dry-run to preview)")
        elif args.command == "research":
            res_plan = FirecrawlClient.research_preview(
                args.query,
                limit=args.limit,
                scrape=args.scrape,
                formats=split_csv(args.formats),
                mode=args.mode,
                authors=split_csv(args.authors),
                categories=split_csv(args.categories),
                date_from=args.date_from,
                date_to=args.date_to,
                paper_id=args.paper_id,
                seed_ids=split_csv(args.seed_ids),
                intent=args.intent,
                relation_mode=args.relation_mode,
                question=args.question,
                rerank=args.rerank,
            )
            if res_plan.get("deprecation_warning"):
                print("lfc WARNING: " + res_plan["deprecation_warning"], file=sys.stderr)
            if args.dry_run:
                emit(res_plan)
                return 0
            if not args.confirm:
                raise SafetyError("research search requires --confirm (or pass --dry-run to preview)")
        elif args.command == "gov":
            gov_cites: list[str] = []
            for raw_cite in args.cites or []:
                gov_cites.extend(split_csv(raw_cite))
            gov_plan = FirecrawlClient.gov_preview(
                args.query,
                limit=args.limit,
                jurisdiction=args.jurisdiction,
                court=args.court,
                court_type=args.court_type,
                cites=gov_cites or None,
                domain=args.domain,
                sources=split_csv(args.sources) or None,
                method=args.method,
                scrape=args.scrape,
                formats=split_csv(args.formats),
            )
            if args.dry_run:
                emit(gov_plan)
                return 0
            if not args.confirm:
                raise SafetyError("gov search requires --confirm (or pass --dry-run to preview)")
        elif args.command == "parse":
            parse_plan = FirecrawlClient.parse_preview(
                args.file,
                formats=split_csv(args.formats),
                only_main_content=not args.full_page,
                query=args.query,
                include_tags=split_csv(args.include_tags),
                exclude_tags=split_csv(args.exclude_tags),
                timeout_ms=args.timeout_ms,
            )
            if args.dry_run:
                emit(parse_plan)
                return 0
            if not args.confirm:
                raise SafetyError("parse uploads a local file and requires --confirm (or pass --dry-run to preview)")
        elif args.command == "agent":
            agent_schema = _parse_inline_schema(args.schema)
            agent_plan = FirecrawlClient.agent_preview(
                args.prompt,
                urls=split_csv(args.urls),
                model=args.model,
                max_credits=args.max_credits,
                schema=agent_schema,
                schema_file=args.schema_file,
                strict_constrain_to_urls=args.strict_urls,
            )
            if agent_plan.get("deprecation_warning"):
                print("lfc WARNING: " + agent_plan["deprecation_warning"], file=sys.stderr)
            if args.dry_run:
                emit(agent_plan)
                return 0
            if not args.confirm:
                raise SafetyError("agent runs autonomous multi-page extraction and requires --confirm (or --dry-run)")
        elif args.command == "agent-status":
            if args.cancel:
                if args.dry_run:
                    jid = args.job_id.strip()
                    if not JOB_ID_PATTERN.fullmatch(jid):
                        raise SafetyError("agent job id format is invalid")
                    emit({
                        "operation": "agent-cancel",
                        "dry_run": True,
                        "requires_confirm": True,
                        "method": "DELETE",
                        "path": f"/v2/agent/{jid}",
                        "job_id": jid,
                        "estimated_credits": 0,
                    })
                    return 0
                if not args.confirm:
                    raise SafetyError("cancelling an agent job requires --confirm (or pass --dry-run to preview)")
            elif args.dry_run:
                jid = args.job_id.strip()
                if not JOB_ID_PATTERN.fullmatch(jid):
                    raise SafetyError("agent job id format is invalid")
                emit({
                    "operation": "agent-status",
                    "dry_run": True,
                    "requires_confirm": False,
                    "method": "GET",
                    "path": f"/v2/agent/{jid}",
                    "job_id": jid,
                    "estimated_credits": 0,
                })
                return 0
        elif args.command == "interact":
            interact_plan = FirecrawlClient.interact_preview(
                args.scrape_id,
                prompt=args.prompt,
                code=args.code,
                language=args.language,
                timeout=args.timeout,
                stop=args.stop,
            )
            if args.dry_run:
                emit(interact_plan)
                return 0
            if not args.confirm:
                raise SafetyError("interact operates a live cloud browser session and requires --confirm (or --dry-run)")
        elif args.command == "monitor":
            mon_kwargs = _monitor_kwargs(args)
            mon_plan = FirecrawlClient.monitor_preview(args.monitor_action, **mon_kwargs)
            if args.dry_run:
                emit(mon_plan)
                return 0
            if mon_plan["requires_confirm"] and not args.confirm:
                raise SafetyError(
                    f"monitor {mon_plan['action']} is mutating/recurring and requires --confirm (or --dry-run)"
                )
        elif args.command == "search-feedback":
            sf_plan = FirecrawlClient.search_feedback_preview(
                args.search_id,
                rating=args.rating,
                valuable_sources=_parse_valuable_sources(args.valuable_sources),
                missing_content=_parse_missing_content(args.missing_content),
                query_suggestions=args.query_suggestions,
            )
            if args.dry_run:
                emit(sf_plan)
                return 0
        elif args.command == "feedback":
            fb_plan = FirecrawlClient.endpoint_feedback_preview(
                args.endpoint,
                args.job_id,
                rating=args.rating,
                issues=split_csv(args.issues) or None,
                tags=split_csv(args.tags) or None,
                note=args.note,
                objective=args.objective,
                url=args.url,
                page_numbers=_parse_page_numbers(args.page_numbers),
                valuable_sources=_parse_valuable_sources(args.valuable_sources),
                missing_content=_parse_missing_content(args.missing_content),
                query_suggestions=args.query_suggestions,
                external_request_id=args.external_request_id,
            )
            if args.dry_run:
                emit(fb_plan)
                return 0

        serp_provenance = None
        serp_envelope = None
        if args.command == "scrape-serp" or getattr(args, "serp_envelope", None):
            from .serp_guard import guard_serp, load_serp_envelope, serp_targets

            serp_envelope = load_serp_envelope(args.envelope if args.command == "scrape-serp" else args.serp_envelope)
            serp_provenance = guard_serp(serp_envelope, allow_suspect=getattr(args, "allow_suspect_serp", False))
            for warning in serp_provenance["warnings"]:
                print("lfc WARNING: " + warning, file=sys.stderr)
        if args.command == "scrape-serp":
            selected_serp_formats = split_csv(args.formats) or ["markdown"]
            unknown_serp_formats = [item for item in selected_serp_formats if item not in SCRAPE_ALLOWED_FORMATS]
            if unknown_serp_formats:
                raise SafetyError(f"Unsupported default-safe scrape formats: {', '.join(unknown_serp_formats)}")
            if not 0 <= args.max_age_ms <= 604_800_000:
                raise SafetyError("max_age_ms must be between 0 and seven days")
            split = serp_targets(serp_envelope, limit=args.limit)
            serp_direct, serp_wrapped = split["urls"], split["needs_resolve"]
            if not serp_direct and not serp_wrapped:
                raise SafetyError("SERP envelope contains no organic URLs to scrape")
            planned = len(serp_direct) + (len(serp_wrapped) if args.resolve_goto else 0)
            if args.dry_run:
                emit({
                    "operation": "scrape-serp",
                    "dry_run": True,
                    "requires_confirm": True,
                    "limit": args.limit,
                    "resolve_goto": args.resolve_goto,
                    "formats": selected_serp_formats,
                    "planned_pages": planned,
                    "direct_urls": serp_direct,
                    "needs_resolve": serp_wrapped,
                    "serp_provenance": serp_provenance,
                    "note": "No HTTP request was made. Review SERP targets and re-run scrape-serp with --confirm.",
                })
                return 0
            if serp_wrapped and not args.resolve_goto:
                print(f"lfc WARNING: {len(serp_wrapped)} of {len(serp_direct) + len(serp_wrapped)} organic results are "
                      "google.com/goto-wrapped and will NOT be scraped; rerun with --resolve-goto or use "
                      "'lfc resolve <target> --path-hint ... --scrape' (listed under needs_resolve).", file=sys.stderr)
                if not serp_direct:
                    raise SafetyError("All organic results are google.com/goto-wrapped; rerun scrape-serp with "
                                      "--resolve-goto (map/search credits per result) or use lfc resolve per item")
            if not args.confirm:
                raise SafetyError(f"scrape-serp scrapes {planned} pages and requires --confirm")

        if getattr(args, "receipt", False) and getattr(args, "no_save", False):
            raise SafetyError("--receipt requires saving; cannot combine --no-save")
        capture_failed = False
        def emit_result(payload):
            nonlocal capture_failed
            if serp_provenance is not None and isinstance(payload, dict):
                payload = {**payload, "serp_provenance": serp_provenance}
            if getattr(args, "no_save", False):
                emit(payload)
                return
            from .capture import archive_response
            request = {k: v for k, v in vars(args).items() if k not in {"command", "no_save", "confirm", "receipt", "workspace", "allow_suspect_serp"}}
            try:
                capture = archive_response(args.command, payload, request=request, workspace=getattr(args,"workspace",None))
                emit({"_capture":capture,"response_omitted":True} if getattr(args,"receipt",False) else {**payload, "_capture": capture})
            except OSError as exc:
                capture_failed = True
                emit({"success": False, "error": "Response received but local capture failed", "capture_error": str(exc), "requestCompleted": True, "response": payload})

        client = FirecrawlClient(consumer="lfc", allow_custom_api_url=allow_custom_url, local_engine=local_engine)
        if args.command == "credits":
            emit(client.credit_usage())
        elif args.command == "team-usage":
            emit_result(client.team_usage(view=args.view, by_api_key=args.by_api_key, dry_run=args.dry_run))
        elif args.command == "activity":
            emit_result(
                client.team_activity(
                    endpoint=args.endpoint,
                    limit=args.limit,
                    cursor=args.cursor,
                    dry_run=args.dry_run,
                )
            )
        elif args.command == "scrape":
            scrape_kwargs: dict[str, Any] = {
                "formats": split_csv(args.formats),
                "only_main_content": not args.full_page,
                "max_age_ms": args.max_age_ms,
                "country": args.country,
            }
            if args.links_include_text:
                scrape_kwargs["links_include_text"] = True
            if args.parse_rules is not None:
                scrape_kwargs["parse_rules"] = _parse_inline_parse_rules(args.parse_rules)
            if args.parse_rules_file is not None:
                scrape_kwargs["parse_rules_file"] = args.parse_rules_file
            if args.network_urls is not None:
                scrape_kwargs["network_urls"] = split_csv(args.network_urls)
            if args.markdown_source_preference is not None:
                scrape_kwargs["markdown_source_preference"] = split_csv(args.markdown_source_preference)
            emit_result(client.scrape(args.url, **scrape_kwargs))
        elif args.command == "scrape-serp":
            from .serp_guard import WEBSITE_NAME_PLATFORMS

            platform_domains = frozenset(WEBSITE_NAME_PLATFORMS.values())
            pages = []
            unresolved_goto = []
            ordered = split.get("ordered_targets") or (
                [{"kind": "goto", **w} for w in serp_wrapped]
                + [{"kind": "direct", "rank": None, "url": u} for u in serp_direct]
            )
            for target_item in ordered:
                if target_item.get("kind") == "goto":
                    wrapped = {k: v for k, v in target_item.items() if k != "kind"}
                    if not args.resolve_goto:
                        unresolved_goto.append(wrapped)
                        continue
                    if not wrapped.get("target"):
                        unresolved_goto.append({
                            **wrapped,
                            "error": "no breadcrumb host, domain, or allowlisted website_name to resolve",
                        })
                        continue
                    wrapped_domain = (wrapped.get("domain") or "").lower().rstrip(".").removeprefix("www.")
                    is_platform_domain = any(
                        wrapped_domain == pd or wrapped_domain.endswith("." + pd)
                        for pd in platform_domains
                    )
                    allow_root = (
                        wrapped.get("resolution_basis") == "breadcrumb"
                        and isinstance(wrapped.get("target"), str)
                        and wrapped["target"].startswith(("http://", "https://"))
                        and not wrapped.get("path_hint")
                        and not is_platform_domain
                    )
                    try:
                        resolved = client.resolve_url(
                            wrapped["target"],
                            path_hint=wrapped.get("path_hint"),
                            title=wrapped.get("title"),
                            scrape=True,
                            formats=split_csv(args.formats),
                            only_main_content=not args.full_page,
                            max_age_ms=args.max_age_ms,
                            country=args.country,
                            require_candidate=True,
                            allow_homepage_shortcircuit=allow_root,
                        )
                        res_meta = {
                            k: resolved.get(k)
                            for k in ("resolution_method", "base_url", "path_hint")
                        }
                        if resolved.get("map_error"):
                            res_meta["map_error"] = resolved["map_error"]
                        if resolved.get("search_error"):
                            res_meta["search_error"] = resolved["search_error"]
                        pages.append({
                            "rank": wrapped.get("rank"),
                            "url": resolved.get("resolved_url"),
                            "goto_resolved": True,
                            "resolution": res_meta,
                            "resolution_basis": wrapped.get("resolution_basis"),
                            "response": resolved.get("scraped") or resolved,
                        })
                    except (ApiError, SafetyError) as exc:
                        partial = getattr(exc, "resolved_result", None)
                        if isinstance(partial, dict) and partial.get("resolved_url"):
                            err_res_meta = {
                                k: partial.get(k)
                                for k in ("resolution_method", "base_url", "path_hint", "map_error", "search_error")
                                if partial.get(k) is not None
                            }
                            resolved_err_page: dict[str, Any] = {
                                "rank": wrapped.get("rank"),
                                "url": partial["resolved_url"],
                                "goto_resolved": True,
                                "resolution": err_res_meta,
                                "resolution_basis": wrapped.get("resolution_basis"),
                                "error": str(exc),
                            }
                            provider_err = getattr(exc, "response", None)
                            if provider_err is not None:
                                resolved_err_page["provider_error"] = provider_err
                            pages.append(resolved_err_page)
                        else:
                            err_entry: dict[str, Any] = {**wrapped, "error": str(exc)}
                            provider_err = getattr(exc, "response", None)
                            if provider_err is not None:
                                err_entry["provider_error"] = provider_err
                            unresolved_goto.append(err_entry)
                else:
                    target = target_item["url"]
                    item_rank = target_item.get("rank")
                    try:
                        pages.append({
                            "rank": item_rank,
                            "url": target,
                            "response": client.scrape(
                                target,
                                formats=split_csv(args.formats),
                                only_main_content=not args.full_page,
                                max_age_ms=args.max_age_ms,
                                country=args.country,
                            ),
                        })
                    except (ApiError, SafetyError) as exc:
                        err_page: dict[str, Any] = {"rank": item_rank, "url": target, "error": str(exc)}
                        provider_err = getattr(exc, "response", None)
                        if provider_err is not None:
                            err_page["provider_error"] = provider_err
                        pages.append(err_page)
            emit_result({
                "success": any("response" in page for page in pages),
                "pages": pages,
                "needs_resolve": unresolved_goto,
            })
        elif args.command == "map":
            emit_result(
                client.map_site(
                    args.url,
                    limit=args.limit,
                    search=args.search,
                    sitemap=args.sitemap,
                    include_subdomains=args.include_subdomains,
                )
            )
        elif args.command == "search":
            search_kwargs: dict[str, Any] = {
                "limit": args.limit,
                "country": args.country,
                "location": args.location,
                "scrape_results": args.scrape_results,
                "include_domains": split_csv(args.include_domains) or None,
                "exclude_domains": split_csv(args.exclude_domains) or None,
                "tbs": args.tbs,
                "categories": split_csv(args.categories) or None,
                "highlights": args.highlights,
            }
            if args.date_from is not None:
                search_kwargs["date_from"] = args.date_from
            if args.date_to is not None:
                search_kwargs["date_to"] = args.date_to
            if args.sources is not None:
                search_kwargs["sources"] = split_csv(args.sources)
            with warnings.catch_warnings(record=True) as search_notices:
                warnings.simplefilter("always", DeprecationWarning)
                search_result = client.search(args.query, **search_kwargs)
            for notice in search_notices:
                if issubclass(notice.category, DeprecationWarning):
                    print(f"lfc search: notice: {notice.message}", file=sys.stderr)
            emit_result(search_result)
        elif args.command == "resolve":
            emit_result(
                client.resolve_url(
                    args.target,
                    path_hint=args.path_hint,
                    title=args.title,
                    keyword=args.keyword,
                    limit=args.limit,
                    scrape=args.scrape,
                    formats=split_csv(args.formats),
                    only_main_content=not args.full_page,
                    max_age_ms=args.max_age_ms,
                    country=args.country,
                    require_candidate=args.require_candidate,
                )
            )
        elif args.command == "crawl-preview":
            emit_result(
                client.crawl_params_preview(
                    args.url,
                    args.prompt,
                    confirm=args.confirm,
                    dry_run=args.dry_run,
                )
            )
        elif args.command == "crawl":
            kwargs = {
                "limit": args.limit,
                "max_depth": args.max_depth,
                "include_paths": split_csv(args.include_paths),
                "exclude_paths": split_csv(args.exclude_paths),
            }
            emit_result(client.crawl(args.url, confirm=args.confirm, **kwargs))
        elif args.command == "crawl-status":
            emit_result(client.crawl_status(args.job_id))
        elif args.command == "crawl-cancel":
            emit_result(client.crawl_cancel(args.job_id, confirm=args.confirm, dry_run=args.dry_run))
        elif args.command == "crawl-errors":
            emit_result(client.crawl_errors(args.job_id, dry_run=args.dry_run))
        elif args.command == "crawl-active":
            emit_result(client.crawl_active(dry_run=args.dry_run))
        elif args.command == "batch-scrape":
            if args.batch_action == "start":
                emit_result(
                    client.batch_scrape(
                        split_csv(args.urls),
                        urls_file=args.urls_file,
                        formats=split_csv(args.formats),
                        only_main_content=not args.full_page,
                        max_age_ms=args.max_age_ms,
                        country=args.country,
                        max_urls=args.max_urls,
                        max_concurrency=args.max_concurrency,
                        ignore_invalid_urls=args.ignore_invalid_urls,
                        confirm=args.confirm,
                        dry_run=args.dry_run,
                    )
                )
            elif args.batch_action == "status":
                emit_result(client.batch_scrape_status(args.job_id, dry_run=args.dry_run))
            elif args.batch_action == "cancel":
                emit_result(client.batch_scrape_cancel(args.job_id, confirm=args.confirm, dry_run=args.dry_run))
            elif args.batch_action == "errors":
                emit_result(client.batch_scrape_errors(args.job_id, dry_run=args.dry_run))
        elif args.command == "developer":
            emit_result(
                client.developer_search(
                    args.query,
                    limit=args.limit,
                    scrape=args.scrape,
                    formats=split_csv(args.formats),
                    country=args.country,
                    confirm=args.confirm,
                    dry_run=args.dry_run,
                )
            )
        elif args.command == "research":
            emit_result(
                client.research_search(
                    args.query,
                    limit=args.limit,
                    scrape=args.scrape,
                    formats=split_csv(args.formats),
                    country=args.country,
                    mode=args.mode,
                    authors=split_csv(args.authors),
                    categories=split_csv(args.categories),
                    date_from=args.date_from,
                    date_to=args.date_to,
                    paper_id=args.paper_id,
                    seed_ids=split_csv(args.seed_ids),
                    intent=args.intent,
                    relation_mode=args.relation_mode,
                    question=args.question,
                    rerank=args.rerank,
                    confirm=args.confirm,
                    dry_run=args.dry_run,
                )
            )
        elif args.command == "gov":
            gov_cites_live: list[str] = []
            for raw_cite in args.cites or []:
                gov_cites_live.extend(split_csv(raw_cite))
            emit_result(
                client.gov_search(
                    args.query,
                    limit=args.limit,
                    jurisdiction=args.jurisdiction,
                    court=args.court,
                    court_type=args.court_type,
                    cites=gov_cites_live or None,
                    domain=args.domain,
                    sources=split_csv(args.sources) or None,
                    method=args.method,
                    scrape=args.scrape,
                    formats=split_csv(args.formats),
                    country=args.country,
                    confirm=args.confirm,
                    dry_run=args.dry_run,
                )
            )
        elif args.command == "parse":
            emit_result(
                client.parse_file(
                    args.file,
                    formats=split_csv(args.formats),
                    only_main_content=not args.full_page,
                    query=args.query,
                    include_tags=split_csv(args.include_tags),
                    exclude_tags=split_csv(args.exclude_tags),
                    timeout_ms=args.timeout_ms,
                    confirm=args.confirm,
                    dry_run=args.dry_run,
                )
            )
        elif args.command == "agent":
            emit_result(
                client.agent_start(
                    args.prompt,
                    urls=split_csv(args.urls),
                    model=args.model,
                    max_credits=args.max_credits,
                    schema=_parse_inline_schema(args.schema),
                    schema_file=args.schema_file,
                    strict_constrain_to_urls=args.strict_urls,
                    confirm=args.confirm,
                    dry_run=args.dry_run,
                )
            )
        elif args.command == "agent-status":
            if args.cancel:
                emit_result(client.agent_cancel(args.job_id, confirm=args.confirm, dry_run=args.dry_run))
            else:
                emit_result(client.agent_status(args.job_id))
        elif args.command == "interact":
            emit_result(
                client.interact(
                    args.scrape_id,
                    prompt=args.prompt,
                    code=args.code,
                    language=args.language,
                    timeout=args.timeout,
                    stop=args.stop,
                    confirm=args.confirm,
                    dry_run=args.dry_run,
                )
            )
        elif args.command == "monitor":
            emit_result(
                client.monitor(
                    args.monitor_action,
                    confirm=args.confirm,
                    dry_run=args.dry_run,
                    **_monitor_kwargs(args),
                )
            )
        elif args.command == "search-feedback":
            emit_result(
                client.search_feedback(
                    args.search_id,
                    rating=args.rating,
                    valuable_sources=_parse_valuable_sources(args.valuable_sources),
                    missing_content=_parse_missing_content(args.missing_content),
                    query_suggestions=args.query_suggestions,
                    dry_run=args.dry_run,
                )
            )
        elif args.command == "feedback":
            emit_result(
                client.endpoint_feedback(
                    args.endpoint,
                    args.job_id,
                    rating=args.rating,
                    issues=split_csv(args.issues) or None,
                    tags=split_csv(args.tags) or None,
                    note=args.note,
                    objective=args.objective,
                    url=args.url,
                    page_numbers=_parse_page_numbers(args.page_numbers),
                    valuable_sources=_parse_valuable_sources(args.valuable_sources),
                    missing_content=_parse_missing_content(args.missing_content),
                    query_suggestions=args.query_suggestions,
                    external_request_id=args.external_request_id,
                    dry_run=args.dry_run,
                )
            )
        else:
            raise SafetyError(f"unknown command {args.command}")
        return 2 if capture_failed else 0
    except ApiError as exc:
        failure: dict[str, Any] = {
            "success": False,
            "error": str(exc),
            "requestMayHaveCompleted": exc.request_may_have_completed,
            "response": exc.response,
        }
        resolved_partial = getattr(exc, "resolved_result", None)
        if isinstance(resolved_partial, dict) and resolved_partial.get("resolved_url"):
            failure["resolved_result"] = resolved_partial
        if exc.response is not None and args.command in {
            "team-usage", "activity", "scrape", "scrape-serp", "map", "search", "resolve",
            "crawl-preview", "crawl", "crawl-status", "crawl-cancel", "crawl-errors", "crawl-active",
            "batch-scrape", "developer", "research", "gov", "parse", "agent", "agent-status",
            "interact", "monitor", "search-feedback", "feedback",
        }:
            emit_result(failure)
        else: emit(failure)
        return 2
    except (CredentialError, SafetyError) as exc:
        failure = {"success": False, "error": str(exc), "command": args.command}
        verdict = getattr(exc, "verdict", None)
        if isinstance(verdict, dict):
            failure["serp_provenance"] = verdict
        emit(failure)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
