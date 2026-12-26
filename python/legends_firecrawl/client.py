"""Credential-safe direct Firecrawl API client for house consumers.

The official ``firecrawl`` CLI remains the human/agent spine. This module is a
small compatibility surface for products such as Legends Packet that need a
Python API without installing a vendor SDK or an MCP server.
"""

from __future__ import annotations

import http.client
import ipaddress
import json
import math
import os
import re
import socket
import sys
import warnings
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlparse
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener
from uuid import uuid4


DEFAULT_API_ROOT = "https://api.firecrawl.dev"
ALLOWED_API_HOSTS = frozenset({"api.firecrawl.dev"})
MAX_RESPONSE_BYTES = 50 * 1024 * 1024
MAX_ERROR_BYTES = 4 * 1024 * 1024
MAX_PARSE_BYTES = 50 * 1024 * 1024
JOB_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{12,128}$")
RESOURCE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{3,128}$")
_MACOS_SYSTEM_SYMLINKS = {Path("/var"), Path("/tmp"), Path("/etc")}
SCRAPE_ALLOWED_FORMATS = frozenset({
    "markdown",
    "html",
    "rawHtml",
    "links",
    "images",
    "summary",
    "branding",
    "emails",
    "phoneNumbers",
})
SCRAPE_MARKDOWN_SOURCE_PREFERENCES = frozenset({"html-conversion", "markdown-direct"})
MAX_PARSE_RULES_DEPTH = 5
MAX_PARSE_RULES_FIELDS = 100
MAX_PARSE_RULES_BYTES = 256 * 1024
MAX_NETWORK_URL_PATTERNS = 10
MAX_NETWORK_URL_PATTERN_LEN = 2048
NETWORK_URL_PREFIXES = ("http://", "https://", "*://")
PARSE_ALLOWED_FORMATS = frozenset({"markdown", "html", "rawHtml", "links", "images", "summary", "json", "attributes"})
PARSE_CONTENT_TYPES = {
    ".html": "text/html",
    ".htm": "text/html",
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".doc": "application/msword",
    ".odt": "application/vnd.oasis.opendocument.text",
    ".rtf": "application/rtf",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xls": "application/vnd.ms-excel",
}
PARSE_SUPPORTED_EXTENSIONS = frozenset(PARSE_CONTENT_TYPES)
DEFAULT_AGENT_MODEL = "spark-2"
AGENT_MODELS = frozenset({"spark-2", "spark-1-mini", "spark-1-pro"})
DEPRECATED_AGENT_MODELS = frozenset({"spark-1-mini", "spark-1-pro"})
MAX_AGENT_CREDITS = 500
INTERACT_LANGUAGES = frozenset({"node", "python", "bash"})
MONITOR_ACTIONS = frozenset({"create", "list", "get", "update", "delete", "run", "checks", "check"})
MONITOR_MUTATING_ACTIONS = frozenset({"create", "update", "delete", "run"})
MONITOR_SEARCH_WINDOWS = frozenset({"5m", "15m", "1h", "6h", "24h", "7d"})
MONITOR_PAGE_STATUSES = frozenset({"same", "new", "changed", "removed", "error"})
SEARCH_FEEDBACK_RATINGS = frozenset({"good", "bad", "partial"})
SEARCH_FEEDBACK_OPT_OUT_ENVS = ("FIRECRAWL_NO_SEARCH_FEEDBACK", "FIRECRAWL_DISABLE_SEARCH_FEEDBACK")
FEEDBACK_OPT_OUT_ENVS = ("FIRECRAWL_NO_FEEDBACK", "FIRECRAWL_DISABLE_FEEDBACK", *SEARCH_FEEDBACK_OPT_OUT_ENVS)
FEEDBACK_ENDPOINTS = frozenset({"search", "scrape", "parse", "map", "jobs"})
FEEDBACK_TAG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,79}$")
FEEDBACK_JOB_HANDLE_PATTERN = re.compile(r"^job_[0-9a-f]{16,32}$")
ACTIVITY_ENDPOINTS = frozenset({
    "alexandria",
    "scrape",
    "crawl",
    "batch_scrape",
    "search",
    "extract",
    "llmstxt",
    "deep_research",
    "map",
    "agent",
    "browser",
    "interact",
})
MAX_ACTIVITY_LIMIT = 100
RESEARCH_MODES = frozenset({"papers", "inspect", "related", "read"})
RESEARCH_DEPRECATED_MODES = {"github": "developer"}
RESEARCH_RELATION_MODES = frozenset({"similar", "citers", "references"})
SEARCH_CATEGORIES = frozenset({"research", "pdf", "developer", "gov"})
SEARCH_EXCLUSIVE_CATEGORIES = frozenset({"gov", "developer"})
SEARCH_DEPRECATED_CATEGORIES = {"github": "developer"}
SEARCH_SOURCES = frozenset({"web", "news", "images", "papers"})
SEARCH_ISO_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MAX_SEARCH_DOMAINS = 50
SEARCH_DOMAIN_PATTERN = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$")
SEARCH_TBS_PATTERN = re.compile(r"^[A-Za-z0-9_:,./-]{1,128}$")
LOCAL_ENGINE_KEY_ENV = "FIRECRAWL_LOCAL_API_KEY"
MAX_BATCH_SCRAPE_URLS = 100
DEFAULT_BATCH_SCRAPE_MAX_URLS = 25
MAX_BATCH_SCRAPE_CONCURRENCY = 20
MAX_CRAWL_PARAMS_PROMPT_LEN = 10_000
GOV_COURT_TYPES = frozenset({
    "federal-supreme",
    "federal-appellate",
    "federal-district",
    "federal-bankruptcy",
    "federal-special",
    "military",
    "state-supreme",
    "state-appellate",
    "state-trial",
    "state-special",
    "state-attorney-general",
})
GOV_SOURCES = frozenset({"web", "gov"})
GOV_MAX_CITES = 32
TEAM_USAGE_VIEWS = frozenset({"all", "historical", "queue-status", "token-usage", "token-usage-historical"})


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _ssl_context():
    """Return a certifi-backed SSL context when certifi is importable."""
    try:
        import certifi
        import ssl

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return None


def urlopen(request: Request, timeout: float = 90):
    """Open request with redirects and ambient proxy overrides disabled."""
    handlers: list[Any] = [ProxyHandler({}), _NoRedirect()]
    ctx = _ssl_context()
    if ctx is not None:
        handlers.insert(1, HTTPSHandler(context=ctx))
    return build_opener(*handlers).open(request, timeout=timeout)


class CredentialError(RuntimeError):
    """Raised when the house API key is unavailable."""


class ApiError(RuntimeError):
    """Provider failure with complete received response, when available."""
    def __init__(self, message, *, response=None, request_may_have_completed=True):
        super().__init__(message)
        self.response = response
        self.request_may_have_completed = request_may_have_completed


class SafetyError(ValueError):
    """Raised before HTTP when a target or scope violates house bounds."""


@dataclass(frozen=True)
class Credentials:
    api_key: str
    source: str


def _windows_user_environment(name: str) -> str | None:
    if os.name != "nt":
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, _ = winreg.QueryValueEx(key, name)
    except (ImportError, FileNotFoundError, OSError):
        return None
    return value if isinstance(value, str) and value else None


def _safe_local_path(value: str | Path) -> Path:
    """Refuse symlinks and Windows reparse points across leaf and non-system parents."""
    p = Path(value).expanduser().absolute()
    for idx, part in enumerate((p, *p.parents)):
        if idx > 0 and sys.platform == "darwin" and part in _MACOS_SYSTEM_SYMLINKS:
            continue
        if part.is_symlink() or getattr(part, "is_junction", lambda: False)():
            raise SafetyError("Refusing to access symlink or junction path.")
        try:
            st = part.lstat()
            if getattr(st, "st_reparse_tag", 0) == 0xA0000003 or (
                getattr(st, "st_file_attributes", 0) & 0x400
            ):
                raise SafetyError("Refusing to access reparse-point path.")
        except OSError:
            pass
    return p


def _clean_api_key(raw: str, source_label: str = "FIRECRAWL_API_KEY") -> str:
    cleaned = raw.strip()
    if not cleaned:
        raise CredentialError(f"{source_label} is empty.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise CredentialError(f"{source_label} contains invalid control characters.")
    return cleaned


def read_api_key_file(path: str | Path) -> str:
    p = _safe_local_path(path)
    if not p.exists() or not p.is_file():
        raise CredentialError("FIRECRAWL_API_KEY_FILE does not exist or is not a regular file.")
    if p.stat().st_size > 65536:
        raise SafetyError("FIRECRAWL_API_KEY_FILE exceeds maximum size limit.")
    return _clean_api_key(p.read_text(encoding="utf-8"), "FIRECRAWL_API_KEY_FILE")


def load_credentials() -> Credentials:
    value = os.environ.get("FIRECRAWL_API_KEY")
    if value and value.strip():
        return Credentials(_clean_api_key(value, "FIRECRAWL_API_KEY"), "process-env")
    key_file = os.environ.get("FIRECRAWL_API_KEY_FILE")
    if key_file:
        return Credentials(read_api_key_file(key_file), "key-file")
    if not os.environ.get("FIRECRAWL_DISABLE_USER_ENV"):
        value = _windows_user_environment("FIRECRAWL_API_KEY")
        if value and value.strip():
            return Credentials(_clean_api_key(value, "FIRECRAWL_API_KEY"), "user-env")
    raise CredentialError(
        "FIRECRAWL_API_KEY is unavailable at process or Windows user scope. "
        "Configure FIRECRAWL_API_KEY in your environment, "
        "then run python -m legends_firecrawl doctor."
    )


def credential_status() -> dict[str, Any]:
    try:
        credentials = load_credentials()
    except CredentialError:
        return {"present": False, "source": "missing", "length": 0}
    return {"present": True, "source": credentials.source, "length": len(credentials.api_key)}


def _is_public_ip(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if not (
        address.is_global
        and not address.is_loopback
        and not address.is_private
        and not address.is_link_local
        and not address.is_reserved
        and not address.is_multicast
        and not address.is_unspecified
    ):
        return False
    for attr in ("ipv4_mapped", "sixtofour"):
        inner = getattr(address, attr, None)
        if inner is not None and not _is_public_ip(inner):
            return False
    teredo = getattr(address, "teredo", None)
    if teredo is not None:
        if any(not _is_public_ip(ep) for ep in teredo if ep is not None):
            return False
    return True


_UNICODE_DOTS_RE = re.compile(r"[\u3002\uff0e\uff61]")
_DNS_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def _api_root_shape_error(label: str) -> str:
    if label == "--local-engine":
        return f"{label} must be a loopback engine root such as http://127.0.0.1:3002 without embedded credentials."
    return f"{label} must be an HTTPS API root without embedded credentials."


def _parse_url_strict(raw: str, *, label: str = "URL"):
    if any(ord(ch) <= 32 or ord(ch) == 127 for ch in raw):
        raise SafetyError(f"{label} contains whitespace or control characters.")
    if "://" not in raw:
        if label == "URL":
            raise SafetyError("Only public HTTP(S) URLs are supported.")
        raise SafetyError(_api_root_shape_error(label))
    after_scheme = raw.split("://", 1)[1]
    authority = re.split(r"[/?#]", after_scheme, maxsplit=1)[0]
    if "\\" in authority:
        raise SafetyError(f"Backslashes in {label} authority are forbidden.")
    if "@" in authority:
        if label == "URL":
            raise SafetyError("Credentials embedded in URLs are forbidden.")
        raise SafetyError(_api_root_shape_error(label))
    try:
        parsed = urlparse(raw)
        _ = parsed.port
    except ValueError:
        raise SafetyError(f"Malformed {label}.") from None
    return parsed


def api_root(*, allow_custom: bool = False) -> str:
    root = os.environ.get("FIRECRAWL_API_URL", DEFAULT_API_ROOT).strip().rstrip("/")
    if not root:
        raise SafetyError("FIRECRAWL_API_URL must be an HTTPS API root without embedded credentials.")
    parsed = _parse_url_strict(root, label="FIRECRAWL_API_URL")
    if parsed.scheme != "https" or not parsed.hostname or parsed.params or parsed.query or parsed.fragment:
        raise SafetyError(
            "FIRECRAWL_API_URL must be an HTTPS API root without embedded credentials, params, query, or fragment. "
            "For a Firecrawl Local engine on loopback, pass --local-engine http://127.0.0.1:<port> instead "
            "(FIRECRAWL_API_URL is never used for loopback engines)."
        )
    ascii_host = parsed.hostname.lower().rstrip(".")
    custom_allowed = allow_custom or os.environ.get("FIRECRAWL_ALLOW_CUSTOM_API_URL") == "1"
    if ascii_host not in ALLOWED_API_HOSTS:
        if not custom_allowed:
            raise SafetyError(
                "FIRECRAWL_API_URL host is not in the default allowlist (api.firecrawl.dev). "
                "Pass --allow-custom-api-url or set FIRECRAWL_ALLOW_CUSTOM_API_URL=1 for a verified self-hosted HTTPS endpoint."
            )
        validate_public_url(root)
    return root


def local_engine_root(value: str) -> str:
    """Validate an explicit Firecrawl Local engine root (loopback IP literal only).

    This is a separate path from ``api_root``: it is only reached through an explicit
    ``--local-engine`` flag or ``FirecrawlClient(local_engine=...)`` argument and is never
    read from ``FIRECRAWL_API_URL`` or any other environment variable. Only literal
    loopback addresses (``127.0.0.0/8`` or ``[::1]``) with an explicit port are accepted,
    so no DNS lookup or rebinding can redirect it, and the public-host guard on every
    scrape/crawl target URL still applies.
    """
    raw = (value or "").strip()
    if not raw:
        raise SafetyError("--local-engine requires a loopback URL such as http://127.0.0.1:3002.")
    raw = raw.rstrip("/")
    parsed = _parse_url_strict(raw, label="--local-engine")
    if parsed.scheme not in {"http", "https"}:
        raise SafetyError("--local-engine must use http:// or https://.")
    if parsed.params or parsed.query or parsed.fragment or parsed.path not in {"", "/"}:
        raise SafetyError("--local-engine must be a bare loopback root (no path, params, query, or fragment).")
    host = (parsed.hostname or "").strip()
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        raise SafetyError(
            "--local-engine host must be a literal loopback IP (127.0.0.1 or [::1]); "
            "hostnames such as localhost are refused so DNS cannot redirect the engine."
        ) from None
    mapped = getattr(address, "ipv4_mapped", None)
    if getattr(address, "scope_id", None):
        raise SafetyError("--local-engine must not include an IPv6 zone/scope id.")
    if not address.is_loopback or mapped is not None:
        raise SafetyError("--local-engine is loopback-only (127.0.0.0/8 or [::1]).")
    if parsed.port is None or not 1 <= parsed.port <= 65535:
        raise SafetyError("--local-engine requires an explicit port, for example http://127.0.0.1:3002.")
    netloc = f"[{address.compressed}]:{parsed.port}" if address.version == 6 else f"{address.compressed}:{parsed.port}"
    return f"{parsed.scheme}://{netloc}"


def load_local_engine_credentials() -> Credentials:
    """Credentials for a Firecrawl Local engine.

    The cloud ``FIRECRAWL_API_KEY`` is never sent to a local engine (any local process could
    be listening on the port). An optional ``FIRECRAWL_LOCAL_API_KEY`` is used when the local
    engine is configured with ``USE_DB_AUTHENTICATION``; otherwise no Authorization header is sent.
    """
    value = os.environ.get(LOCAL_ENGINE_KEY_ENV)
    if value and value.strip():
        return Credentials(_clean_api_key(value, LOCAL_ENGINE_KEY_ENV), "local-engine-env")
    return Credentials("", "local-engine-none")


def validate_public_url(value: str, *, resolve_dns: bool = True) -> str:
    raw = value.strip()
    if not raw:
        raise SafetyError("URL is required.")
    parsed = _parse_url_strict(raw, label="URL")
    if parsed.scheme not in {"http", "https"}:
        raise SafetyError("Only public HTTP(S) URLs are supported.")
    if not parsed.hostname:
        raise SafetyError("URL must include a hostname.")
    raw_host = _UNICODE_DOTS_RE.sub(".", parsed.hostname)
    host = raw_host.lower().rstrip(".")
    if any(ord(ch) > 127 for ch in host):
        raw_labels = host.split(".")
        if any(not lbl for lbl in raw_labels):
            raise SafetyError("Numeric or single-label hostnames are forbidden.")
        try:
            host = ".".join(lbl.encode("idna").decode("ascii") for lbl in raw_labels)
        except UnicodeError:
            raise SafetyError("URL hostname contains invalid internationalized domain characters.") from None
    if (
        host in {"localhost", "localhost.localdomain"}
        or host.endswith((".local", ".localhost", ".internal", ".home.arpa"))
    ):
        raise SafetyError("Local hosts are outside the Kit's public-web boundary.")
    if host in {"google.com", "www.google.com"} and parsed.path.lower().rstrip("/") in {"/goto", "/url"}:
        raise SafetyError(
            "Opaque Google redirect wrapper URLs (/goto or /url) cannot be scraped directly. "
            "Pass the resolved target domain or use 'lfc resolve <domain> --path-hint ...' first."
        )
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None:
        if not _is_public_ip(address):
            raise SafetyError("Private, loopback, reserved, and link-local IP targets are forbidden.")
        return raw
    labels = host.split(".")
    if len(labels) < 2 or any(
        not lbl or lbl.isdigit() or re.fullmatch(r"0x[0-9a-f]+", lbl) for lbl in labels
    ):
        raise SafetyError("Numeric or single-label hostnames are forbidden.")
    if any(not _DNS_LABEL_RE.fullmatch(lbl) for lbl in labels):
        raise SafetyError("URL hostname contains invalid DNS label characters.")
    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host, None)
        except OSError:
            infos = []
        for info in infos:
            sockaddr = info[4]
            if not sockaddr:
                continue
            ip_text = str(sockaddr[0]).split("%", 1)[0]
            try:
                resolved_ip = ipaddress.ip_address(ip_text)
            except ValueError:
                continue
            if not _is_public_ip(resolved_ip):
                raise SafetyError("Hostname resolves to a non-public IP address.")
    return raw


def _kit_root() -> Path | None:
    configured = os.environ.get("LEGENDS_FIRECRAWL_HOME")
    if configured:
        return Path(configured).expanduser()
    source_root = Path(__file__).resolve().parents[2]
    marker = source_root / ".legends-module"
    if marker.is_file() and marker.read_text(encoding="utf-8").strip() == "legends-firecrawl":
        return source_root
    return None


def ledger_path() -> Path:
    configured = os.environ.get("LEGENDS_FIRECRAWL_LEDGER")
    if configured:
        return Path(configured).expanduser()
    root = _kit_root()
    if root is not None:
        return root / "var" / "usage-ledger.jsonl"
    state_root = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / ".local" / "state"))
    return state_root / "Legends" / "Firecrawl" / "usage-ledger.jsonl"


def _credit_number(value: Any) -> float | int | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0:
        return value
    return None


def _answer_credit_breakdown(response: dict[str, Any]) -> dict[str, Any] | None:
    """Return the Ultra Search ``answer.credits`` block (top-level or under ``data``), if any."""
    candidates: list[Any] = [response.get("answer")]
    data = response.get("data")
    if isinstance(data, dict):
        candidates.append(data.get("answer"))
    for answer in candidates:
        if isinstance(answer, dict) and isinstance(answer.get("credits"), dict):
            return answer["credits"]
    return None


def _answer_surcharge(response: dict[str, Any]) -> float | int | None:
    """Provider surcharge billed on top of base search credits (upper bound: provider + uncertain + pending)."""
    credits = _answer_credit_breakdown(response)
    if credits is None:
        return None
    parts = [_credit_number(credits.get(key)) for key in ("provider", "uncertain", "pending")]
    present = [part for part in parts if part is not None]
    if not present:
        return None
    return sum(present)


def _extract_credit_signal(response: dict[str, Any]) -> float | int | None:
    credit_keys = ("creditsUsed", "credits_used", "costCredits", "cost_credits", "creditsCost", "credits_cost")
    containers: list[Any] = [response, response.get("metadata")]
    data = response.get("data")
    if isinstance(data, dict):
        containers.append(data)
        containers.append(data.get("metadata"))
    base: float | int | None = None
    for container in containers:
        if not isinstance(container, dict):
            continue
        for key in credit_keys:
            value = _credit_number(container.get(key))
            if value is not None:
                base = value
                break
        if base is not None:
            break
    breakdown = _answer_credit_breakdown(response)
    if base is None and breakdown is not None:
        base = _credit_number(breakdown.get("search"))
    surcharge = _answer_surcharge(response)
    if surcharge is None:
        return base
    return (base or 0) + surcharge


def _normalize_ledger_route(route: str) -> str:
    route_clean = route.split("?", 1)[0]
    route_clean = re.sub(r"^/v2/scrape/[^/]+/interact$", "/v2/scrape/{id}/interact", route_clean)
    route_clean = re.sub(r"^/v2/monitor/[^/]+/checks/[^/]+$", "/v2/monitor/{id}/checks/{checkId}", route_clean)
    route_clean = re.sub(r"^/v2/monitor/[^/]+/checks$", "/v2/monitor/{id}/checks", route_clean)
    route_clean = re.sub(r"^/v2/monitor/[^/]+/run$", "/v2/monitor/{id}/run", route_clean)
    route_clean = re.sub(r"^/v2/monitor/[^/]+$", "/v2/monitor/{id}", route_clean)
    route_clean = re.sub(r"^/v2/crawl/[^/]+/errors$", "/v2/crawl/{id}/errors", route_clean)
    route_clean = re.sub(r"^/v2/crawl/(?!active$|params-preview$)[^/]+$", "/v2/crawl/{id}", route_clean)
    route_clean = re.sub(r"^/v2/batch/scrape/[^/]+/errors$", "/v2/batch/scrape/{id}/errors", route_clean)
    route_clean = re.sub(r"^/v2/batch/scrape/[^/]+$", "/v2/batch/scrape/{id}", route_clean)
    route_clean = re.sub(r"^/v2/agent/[^/]+$", "/v2/agent/{id}", route_clean)
    route_clean = re.sub(r"^/v2/search/[^/]+/feedback$", "/v2/search/{id}/feedback", route_clean)
    route_clean = re.sub(
        r"^/v2/search/research/papers/[^/]+(/similar)?$",
        r"/v2/search/research/papers/{id}\1",
        route_clean,
    )
    return route_clean


def _append_ledger(
    route: str,
    response: dict[str, Any],
    *,
    consumer: str,
    requested_scope: dict[str, Any] | None = None,
    engine: str = "cloud",
) -> None:
    target = _safe_local_path(ledger_path())
    target.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "route": _normalize_ledger_route(route),
        "consumer": consumer,
        "success": bool(response.get("success", True)),
        "credits_reported": _extract_credit_signal(response),
        "requested_scope": requested_scope or {},
    }
    surcharge = _answer_surcharge(response)
    if surcharge is not None:
        row["credits_answer_surcharge"] = surcharge
    if engine != "cloud":
        row["engine"] = engine
    with target.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, separators=(",", ":"), ensure_ascii=False) + "\n")


def load_routes() -> dict[str, Any]:
    return json.loads(Path(__file__).with_name("routes.json").read_text(encoding="utf-8"))


def route_for(operation: str) -> dict[str, Any]:
    needle = operation.strip().lower()
    for route in load_routes()["routes"]:
        if route["name"] == needle or needle in route.get("aliases", []):
            return route
    raise SafetyError(f"Unknown first-class operation '{operation}'. Run 'lfc routes'.")


def estimate(operation: str, *, limit: int | None = None, formats: list[str] | None = None) -> dict[str, Any]:
    route = route_for(operation)
    default_scope = dict(route.get("default_scope") or {})
    if limit is not None:
        if type(limit) is not int or limit < 1:
            raise SafetyError("limit must be positive")
        default_scope["limit"] = limit
    if formats:
        default_scope["formats"] = formats
    page_ceiling = 0
    if route["name"] in {"scrape", "parse"}:
        page_ceiling = 1
    elif route["name"] in {"map", "search", "developer", "research", "gov", "resolve", "crawl"}:
        page_ceiling = int(default_scope.get("limit") or 0)
    elif route["name"] == "batch-scrape":
        page_ceiling = int(default_scope.get("limit") or default_scope.get("max_urls") or 0)
    estimated_credits: int | None
    if not route["charged"]:
        estimated_credits = 0
    elif isinstance(default_scope.get("estimated_credits"), int):
        estimated_credits = int(default_scope["estimated_credits"])
    else:
        estimated_credits = None
    return {
        "operation": route["name"],
        "charged": route["charged"],
        "estimate_only": True,
        "requested_scope": default_scope,
        "page_or_result_ceiling": page_ceiling,
        "max_api_requests": (3 if default_scope.get("scrape") else 2) if route["name"] == "resolve" else 1,
        "estimated_credits": estimated_credits,
        "note": (
            "Firecrawl billing varies by endpoint, formats, proxy, parsing, and current plan. "
            "The Kit reports bounded scope and actual provider-reported credits when returned; "
            "it does not invent a dollar estimate."
        ),
    }


def _validate_resource_id(value: str, label: str) -> str:
    cleaned = (value or "").strip()
    if not RESOURCE_ID_PATTERN.fullmatch(cleaned):
        raise SafetyError(f"{label} format is invalid")
    return cleaned


def _validate_paper_id(value: str) -> str:
    cleaned = (value or "").strip()
    if not cleaned or len(cleaned) > 200 or ".." in cleaned or any(ord(ch) < 32 or ch.isspace() for ch in cleaned):
        raise SafetyError("paper id format is invalid")
    return cleaned


def _encode_multipart(
    file_field: str,
    filename: str,
    content_type: str,
    file_bytes: bytes,
    fields: dict[str, str],
) -> tuple[bytes, str]:
    boundary = f"legendsfc{uuid4().hex}"
    while (
        boundary.encode("ascii") in file_bytes
        or any(boundary in str(k) or boundary in str(v) for k, v in fields.items())
    ):
        boundary = f"legendsfc{uuid4().hex}"
    safe_field = "".join(ch for ch in file_field if ord(ch) >= 32 and ch not in {'"', "\\"})
    safe_ct = "".join(ch for ch in content_type if ord(ch) >= 32 and ch not in {"\r", "\n"})
    safe_name = "".join(
        "_" if ch in {"\\", "/", '"'} else ch
        for ch in filename
        if ord(ch) >= 32 and ord(ch) != 127
    )
    chunks: list[bytes] = []
    chunks.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{safe_field}"; filename="{safe_name}"\r\n'
            f"Content-Type: {safe_ct}\r\n\r\n"
        ).encode("utf-8")
    )
    chunks.append(file_bytes)
    chunks.append(b"\r\n")
    for key, val in fields.items():
        safe_key = "".join(ch for ch in key if ord(ch) >= 32 and ch not in {'"', "\\"})
        chunks.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{safe_key}"\r\n\r\n'
                f"{val}\r\n"
            ).encode("utf-8")
        )
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def is_search_feedback_disabled_locally() -> bool:
    truthy = {"1", "true", "yes", "on"}
    return any(os.environ.get(name, "").strip().lower() in truthy for name in SEARCH_FEEDBACK_OPT_OUT_ENVS)


def is_feedback_disabled_locally() -> bool:
    truthy = {"1", "true", "yes", "on"}
    return any(os.environ.get(name, "").strip().lower() in truthy for name in FEEDBACK_OPT_OUT_ENVS)


def load_parse_rules_file(path: str | Path) -> dict[str, Any]:
    """Load a JSON parse-rules mapping from a regular non-symlink local file."""
    target = _safe_local_path(path)
    if not target.exists() or not target.is_file():
        raise SafetyError(f"Parse rules file does not exist or is not a regular file: {target.name}")
    try:
        if target.stat().st_size > MAX_PARSE_RULES_BYTES:
            raise SafetyError(f"Parse rules file exceeds maximum size limit ({MAX_PARSE_RULES_BYTES} bytes)")
        loaded = json.loads(target.read_text(encoding="utf-8-sig"))
    except SafetyError:
        raise
    except (OSError, ValueError) as exc:
        raise SafetyError(f"Cannot read parse rules file {target.name}: {exc.__class__.__name__}") from None
    if not isinstance(loaded, dict):
        raise SafetyError("parse rules must be a JSON object mapping field names to selector rules")
    return loaded


def _validate_parse_rules(rules: Any, *, depth: int = 1, counter: list[int] | None = None) -> dict[str, Any]:
    """Validate declarative CSS parse rules (up to 5 nesting levels and 100 total fields)."""
    if counter is None:
        counter = [0]
    if depth > MAX_PARSE_RULES_DEPTH:
        raise SafetyError(f"parse rules exceed maximum nesting depth of {MAX_PARSE_RULES_DEPTH}")
    if not isinstance(rules, dict) or not rules:
        raise SafetyError("parse rules must be a non-empty JSON object")
    cleaned: dict[str, Any] = {}
    for raw_key, raw_val in rules.items():
        if not isinstance(raw_key, str) or not raw_key.strip() or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_key):
            raise SafetyError("parse rule field names must be non-empty strings without control characters")
        key = raw_key.strip()
        counter[0] += 1
        if counter[0] > MAX_PARSE_RULES_FIELDS:
            raise SafetyError(f"parse rules exceed maximum of {MAX_PARSE_RULES_FIELDS} total fields")
        if isinstance(raw_val, str):
            sel = raw_val.strip()
            if not sel or any(ord(ch) < 32 or ord(ch) == 127 for ch in sel):
                raise SafetyError(f"parse rule '{key}' selector must be a non-empty string")
            cleaned[key] = sel
        elif isinstance(raw_val, dict):
            unknown_keys = set(raw_val) - {"selector", "type", "output"}
            if unknown_keys:
                raise SafetyError(
                    f"parse rule '{key}' contains unsupported keys: {', '.join(sorted(unknown_keys))}"
                )
            selector = raw_val.get("selector")
            if not isinstance(selector, str) or not selector.strip() or any(ord(ch) < 32 or ord(ch) == 127 for ch in selector):
                raise SafetyError(f"parse rule '{key}' requires a non-empty string 'selector'")
            rule_obj: dict[str, Any] = {"selector": selector.strip()}
            if "type" in raw_val and raw_val["type"] is not None:
                rule_type = raw_val["type"]
                if rule_type not in {"item", "list"}:
                    raise SafetyError(f"parse rule '{key}' type must be 'item' or 'list'")
                rule_obj["type"] = rule_type
            if "output" in raw_val and raw_val["output"] is not None:
                output_val = raw_val["output"]
                if isinstance(output_val, str):
                    out_clean = output_val.strip()
                    if not out_clean or any(ord(ch) < 32 or ord(ch) == 127 for ch in out_clean):
                        raise SafetyError(f"parse rule '{key}' output must be a non-empty string or nested rules object")
                    rule_obj["output"] = out_clean
                elif isinstance(output_val, dict):
                    rule_obj["output"] = _validate_parse_rules(output_val, depth=depth + 1, counter=counter)
                else:
                    raise SafetyError(f"parse rule '{key}' output must be a string or nested rules object")
            cleaned[key] = rule_obj
        else:
            raise SafetyError(f"parse rule '{key}' must be a CSS selector string or rule object")
    return cleaned


_RESERVED_LOCAL_TLDS = frozenset(
    {"local", "localhost", "internal", "arpa", "localdomain", "lan", "home", "corp", "intranet"}
)
_NETWORK_TLD_RE = re.compile(r"^(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})$")
_NETWORK_LABEL_RE = re.compile(r"^[a-z0-9*](?:[a-z0-9-*]{0,61}[a-z0-9*])?$")


def _validate_network_url_patterns(urls: Any) -> list[str]:
    """Validate 1..10 network capture URL glob patterns."""
    if not isinstance(urls, list) or not urls:
        raise SafetyError("network format requires a non-empty list of 1 to 10 URL patterns")
    if len(urls) > MAX_NETWORK_URL_PATTERNS:
        raise SafetyError(f"network format accepts at most {MAX_NETWORK_URL_PATTERNS} URL patterns")
    cleaned: list[str] = []
    for raw in urls:
        if not isinstance(raw, str) or not raw.strip():
            raise SafetyError("network URL patterns must be non-empty strings")
        pat = raw.strip()
        if len(pat) > MAX_NETWORK_URL_PATTERN_LEN:
            raise SafetyError(f"network URL pattern exceeds {MAX_NETWORK_URL_PATTERN_LEN} characters")
        if any(ord(ch) <= 32 or ord(ch) == 127 for ch in pat):
            raise SafetyError("network URL patterns must not contain whitespace or control characters")
        if not pat.startswith(NETWORK_URL_PREFIXES):
            raise SafetyError("network URL patterns must start with http://, https://, or *://")
        after_scheme = pat.split("://", 1)[1]
        authority = _UNICODE_DOTS_RE.sub(".", re.split(r"[/?#]", after_scheme, maxsplit=1)[0]).strip()
        if not authority:
            raise SafetyError("network URL pattern must include a non-empty host")
        if "@" in authority or "\\" in authority:
            raise SafetyError("network URL pattern authority must not contain credentials or backslashes")
        if authority.startswith("["):
            close_idx = authority.find("]")
            if close_idx <= 1:
                raise SafetyError("network URL pattern has a malformed IPv6 literal")
            ipv6_str = authority[1:close_idx]
            tail = authority[close_idx + 1 :]
            if "*" in ipv6_str:
                raise SafetyError("network URL pattern IPv6 literals cannot contain wildcards")
            if tail:
                if not tail.startswith(":"):
                    raise SafetyError("network URL pattern has a malformed IPv6 port")
                port_str = tail[1:]
                if not re.fullmatch(r"[1-9]\d{0,4}", port_str) or int(port_str) > 65535:
                    raise SafetyError("network URL pattern port must be between 1 and 65535")
            try:
                addr = ipaddress.IPv6Address(ipv6_str)
            except ValueError:
                raise SafetyError("network URL pattern has an invalid IPv6 address") from None
            if getattr(addr, "scope_id", None) is not None or not _is_public_ip(addr):
                raise SafetyError("network URL patterns cannot target private, loopback, or link-local IP addresses")
        else:
            host_part = authority.lower()
            if ":" in host_part:
                host_part, port_str = host_part.rsplit(":", 1)
                if ":" in host_part:
                    raise SafetyError("network URL pattern has an unbracketed IPv6 or malformed port")
                if not re.fullmatch(r"[1-9]\d{0,4}", port_str) or int(port_str) > 65535:
                    raise SafetyError("network URL pattern port must be between 1 and 65535")
            if host_part.endswith(".."):
                raise SafetyError("network URL pattern host contains empty labels")
            host_part = host_part.rstrip(".")
            if not host_part:
                raise SafetyError("network URL pattern must include a non-empty host")
            if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", host_part):
                octets = host_part.split(".")
                if any(len(o) > 1 and o.startswith("0") for o in octets):
                    raise SafetyError("network URL pattern IPv4 octets must not have leading zeros")
                try:
                    addr4 = ipaddress.IPv4Address(host_part)
                except ValueError:
                    raise SafetyError("network URL pattern has an invalid IPv4 address") from None
                if not _is_public_ip(addr4):
                    raise SafetyError("network URL patterns cannot target private, loopback, or link-local IP addresses")
            else:
                labels = host_part.split(".")
                if len(labels) < 2 or not all(labels):
                    raise SafetyError("network URL pattern host must be a valid public domain or public IP")
                tld = labels[-1]
                if not _NETWORK_TLD_RE.fullmatch(tld):
                    raise SafetyError("network URL pattern host must end with a valid public TLD")
                if tld in _RESERVED_LOCAL_TLDS or host_part in {"localhost", "localhost.localdomain"}:
                    raise SafetyError("network URL patterns cannot target local or internal hosts")
                for lbl in labels[:-1]:
                    if not _NETWORK_LABEL_RE.fullmatch(lbl):
                        raise SafetyError("network URL pattern host contains invalid characters")
        cleaned.append(pat)
    return cleaned


def _validate_markdown_source_preference(prefs: Any) -> list[str]:
    if not isinstance(prefs, list) or not prefs:
        raise SafetyError("markdown sourcePreference must be a non-empty list of preference names")
    cleaned: list[str] = []
    for raw in prefs:
        if not isinstance(raw, str):
            raise SafetyError("markdown sourcePreference entries must be strings")
        val = raw.strip()
        if val not in SCRAPE_MARKDOWN_SOURCE_PREFERENCES:
            raise SafetyError(
                f"markdown sourcePreference entries must be among: {', '.join(sorted(SCRAPE_MARKDOWN_SOURCE_PREFERENCES))}"
            )
        if val in cleaned:
            raise SafetyError(f"markdown sourcePreference contains duplicate entry '{val}'")
        cleaned.append(val)
    return cleaned


def normalize_scrape_formats(
    formats: list[str | dict[str, Any]] | None = None,
    *,
    links_include_text: bool = False,
    parse_rules: dict[str, Any] | None = None,
    parse_rules_file: str | Path | None = None,
    network_urls: list[str] | None = None,
    markdown_source_preference: list[str] | None = None,
) -> list[str | dict[str, Any]]:
    """Validate and normalize /v2/scrape formats (string names and typed deterministic objects)."""
    if parse_rules is not None and parse_rules_file is not None:
        raise SafetyError("--parse-rules and --parse-rules-file are mutually exclusive; pass only one.")
    resolved_parse_rules = load_parse_rules_file(parse_rules_file) if parse_rules_file is not None else parse_rules
    raw_formats: list[str | dict[str, Any]] = list(formats) if formats else ["markdown"]
    normalized: list[str | dict[str, Any]] = []
    seen_types: set[str] = set()
    for item in raw_formats:
        if isinstance(item, str):
            name = item.strip()
            if name not in SCRAPE_ALLOWED_FORMATS:
                raise SafetyError(f"Unsupported default-safe scrape formats: {name}")
            if name not in seen_types:
                normalized.append(name)
                seen_types.add(name)
        elif isinstance(item, dict):
            fmt_type = item.get("type")
            if not isinstance(fmt_type, str) or not fmt_type.strip():
                raise SafetyError("Typed scrape format object requires a string 'type' field.")
            fmt_type = fmt_type.strip()
            if fmt_type in seen_types:
                raise SafetyError(f"Duplicate scrape format '{fmt_type}'; specify each format type at most once.")
            if fmt_type == "markdown":
                unknown_keys = set(item) - {"type", "includeLinks", "includeImages", "sourcePreference"}
                if unknown_keys:
                    raise SafetyError(f"Unsupported markdown format keys: {', '.join(sorted(unknown_keys))}")
                obj: dict[str, Any] = {"type": "markdown"}
                for bool_key in ("includeLinks", "includeImages"):
                    if bool_key in item and item[bool_key] is not None:
                        if not isinstance(item[bool_key], bool):
                            raise SafetyError(f"markdown format '{bool_key}' must be a boolean")
                        obj[bool_key] = item[bool_key]
                if "sourcePreference" in item and item["sourcePreference"] is not None:
                    obj["sourcePreference"] = _validate_markdown_source_preference(item["sourcePreference"])
                normalized.append(obj if len(obj) > 1 else "markdown")
                seen_types.add("markdown")
            elif fmt_type == "links":
                unknown_keys = set(item) - {"type", "includeText"}
                if unknown_keys:
                    raise SafetyError(f"Unsupported links format keys: {', '.join(sorted(unknown_keys))}")
                obj = {"type": "links"}
                if "includeText" in item and item["includeText"] is not None:
                    if not isinstance(item["includeText"], bool):
                        raise SafetyError("links format 'includeText' must be a boolean")
                    obj["includeText"] = item["includeText"]
                normalized.append(obj if len(obj) > 1 else "links")
                seen_types.add("links")
            elif fmt_type == "parse":
                unknown_keys = set(item) - {"type", "rules"}
                if unknown_keys:
                    raise SafetyError(f"Unsupported parse format keys: {', '.join(sorted(unknown_keys))}")
                if "rules" not in item:
                    raise SafetyError("parse format object requires 'rules'")
                normalized.append({"type": "parse", "rules": _validate_parse_rules(item["rules"])})
                seen_types.add("parse")
            elif fmt_type == "network":
                unknown_keys = set(item) - {"type", "urls"}
                if unknown_keys:
                    raise SafetyError(f"Unsupported network format keys: {', '.join(sorted(unknown_keys))}")
                if "urls" not in item:
                    raise SafetyError("network format object requires 'urls'")
                normalized.append({"type": "network", "urls": _validate_network_url_patterns(item["urls"])})
                seen_types.add("network")
            elif fmt_type in SCRAPE_ALLOWED_FORMATS:
                unknown_keys = set(item) - {"type"}
                if unknown_keys:
                    raise SafetyError(f"Unsupported {fmt_type} format keys: {', '.join(sorted(unknown_keys))}")
                if fmt_type not in seen_types:
                    normalized.append(fmt_type)
                    seen_types.add(fmt_type)
            else:
                raise SafetyError(f"Unsupported default-safe scrape formats: {fmt_type}")
        else:
            raise SafetyError("Scrape formats entries must be format names or typed format objects.")

    if links_include_text:
        upgraded = False
        for idx, entry in enumerate(normalized):
            if entry == "links":
                normalized[idx] = {"type": "links", "includeText": True}
                upgraded = True
                break
            if isinstance(entry, dict) and entry.get("type") == "links":
                normalized[idx] = {**entry, "includeText": True}
                upgraded = True
                break
        if not upgraded:
            normalized.append({"type": "links", "includeText": True})

    if markdown_source_preference is not None:
        prefs = _validate_markdown_source_preference(markdown_source_preference)
        upgraded = False
        for idx, entry in enumerate(normalized):
            if entry == "markdown":
                normalized[idx] = {"type": "markdown", "sourcePreference": prefs}
                upgraded = True
                break
            if isinstance(entry, dict) and entry.get("type") == "markdown":
                normalized[idx] = {**entry, "sourcePreference": prefs}
                upgraded = True
                break
        if not upgraded:
            normalized.append({"type": "markdown", "sourcePreference": prefs})

    if resolved_parse_rules is not None:
        if any(isinstance(entry, dict) and entry.get("type") == "parse" for entry in normalized):
            raise SafetyError("parse format was provided twice; pass rules once via formats or --parse-rules.")
        normalized.append({"type": "parse", "rules": _validate_parse_rules(resolved_parse_rules)})

    if network_urls is not None:
        if any(isinstance(entry, dict) and entry.get("type") == "network" for entry in normalized):
            raise SafetyError("network format was provided twice; pass URL patterns once via formats or --network-urls.")
        normalized.append({"type": "network", "urls": _validate_network_url_patterns(network_urls)})

    return normalized


def _format_scope_labels(formats: list[str | dict[str, Any]]) -> list[str]:
    return [entry if isinstance(entry, str) else str(entry.get("type", "unknown")) for entry in formats]


def _error_detail(raw: bytes) -> str:
    text = raw.decode("utf-8", errors="replace")[:1000]
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return text or "no response body"
    if isinstance(payload, dict):
        return str(payload.get("error") or payload.get("message") or payload.get("code") or "request rejected")
    return "request rejected"


def _normalize_search_domains(values: list[str] | None, label: str) -> list[str]:
    if not values:
        return []
    if isinstance(values, str):
        values = [values]
    cleaned: list[str] = []
    for raw in values:
        if not isinstance(raw, str):
            raise SafetyError(f"{label} entries must be hostnames")
        host = _UNICODE_DOTS_RE.sub(".", raw.strip()).lower().rstrip(".")
        if not host:
            continue
        if "://" in host or any(ch in host for ch in "/?#@:\\") or any(ord(ch) <= 32 or ord(ch) == 127 for ch in host):
            raise SafetyError(f"{label} takes bare hostnames such as example.com, not URLs: {raw!r}")
        if any(ord(ch) > 127 for ch in host):
            try:
                host = ".".join(lbl.encode("idna").decode("ascii") for lbl in host.split("."))
            except UnicodeError:
                raise SafetyError(f"{label} hostname is not a valid internationalized domain: {raw!r}") from None
        if len(host) > 253 or not SEARCH_DOMAIN_PATTERN.fullmatch(host):
            raise SafetyError(f"{label} hostname is invalid: {raw!r}")
        if host not in cleaned:
            cleaned.append(host)
    if len(cleaned) > MAX_SEARCH_DOMAINS:
        raise SafetyError(f"{label} accepts at most {MAX_SEARCH_DOMAINS} hostnames")
    return cleaned


def _validate_iso_date(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise SafetyError(f"{label} must be an ISO date string (YYYY-MM-DD)")
    cleaned = value.strip()
    if not SEARCH_ISO_DATE_PATTERN.fullmatch(cleaned):
        raise SafetyError(f"{label} must use YYYY-MM-DD format: {value!r}")
    try:
        date.fromisoformat(cleaned)
    except ValueError:
        raise SafetyError(f"{label} is not a valid calendar date: {value!r}") from None
    return cleaned


def normalize_search_filters(
    *,
    include_domains: list[str] | None = None,
    exclude_domains: list[str] | None = None,
    tbs: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    categories: list[str] | None = None,
    highlights: bool | None = None,
) -> dict[str, Any]:
    """Validate optional /v2/search filters and return the camelCase payload fragment.

    - ``includeDomains`` and ``excludeDomains`` are mutually exclusive in house policy.
    - ``categories`` accepts research/pdf/developer/gov; the removed ``github`` category
      (upstream HTTP 400) is rewritten to ``developer`` with a DeprecationWarning, and neither
      ``developer`` nor ``gov`` can be combined with other categories.
    - ``tbs`` is a time-based filter such as ``qdr:d`` / ``qdr:w`` or a ``cdr:1,cd_min:...`` range.
    - ``date`` (``date_from`` / ``date_to``, ISO ``YYYY-MM-DD``) is mutually exclusive with ``tbs``.
    - ``highlights`` is only sent when explicitly set (``None`` keeps the upstream default).
    """
    fragment: dict[str, Any] = {}
    include = _normalize_search_domains(include_domains, "include-domains")
    exclude = _normalize_search_domains(exclude_domains, "exclude-domains")
    if include and exclude:
        raise SafetyError("include-domains and exclude-domains are mutually exclusive; pass only one.")
    if include:
        fragment["includeDomains"] = include
    if exclude:
        fragment["excludeDomains"] = exclude
    tbs_clean = ""
    if tbs is not None:
        if not isinstance(tbs, str):
            raise SafetyError("tbs must be a string time filter such as qdr:d")
        tbs_clean = tbs.strip()
        if tbs_clean:
            if not SEARCH_TBS_PATTERN.fullmatch(tbs_clean):
                raise SafetyError("tbs must be a time filter such as qdr:h, qdr:d, qdr:w, qdr:m, qdr:y or cdr:1,cd_min:MM/DD/YYYY,cd_max:MM/DD/YYYY")
            fragment["tbs"] = tbs_clean
    date_obj: dict[str, str] = {}
    if date_from is not None:
        date_obj["from"] = _validate_iso_date(date_from, "date_from (--from)")
    if date_to is not None:
        date_obj["to"] = _validate_iso_date(date_to, "date_to (--to)")
    if date_obj:
        if tbs_clean:
            raise SafetyError("search date (--from/--to) and --tbs are mutually exclusive; pass only one.")
        if "from" in date_obj and "to" in date_obj and date_obj["from"] > date_obj["to"]:
            raise SafetyError("search date --from must be on or before --to.")
        fragment["date"] = date_obj
    if categories:
        if isinstance(categories, str):
            categories = [categories]
        selected: list[str] = []
        for raw in categories:
            if not isinstance(raw, str):
                raise SafetyError("categories entries must be strings")
            name = raw.strip().lower()
            if not name:
                continue
            if name in SEARCH_DEPRECATED_CATEGORIES:
                replacement = SEARCH_DEPRECATED_CATEGORIES[name]
                warnings.warn(
                    f"search category '{name}' was removed upstream (HTTP 400); using '{replacement}' instead. "
                    "Use --include-domains github.com to keep plain web results from github.com.",
                    DeprecationWarning,
                    stacklevel=3,
                )
                name = replacement
            if name not in SEARCH_CATEGORIES:
                raise SafetyError(f"search categories must be among: {', '.join(sorted(SEARCH_CATEGORIES))}")
            if name not in selected:
                selected.append(name)
        for exclusive in ("gov", "developer"):
            if exclusive in selected and len(selected) > 1:
                raise SafetyError(f"search category '{exclusive}' cannot be combined with other categories.")
        if selected:
            fragment["categories"] = selected
    if highlights is not None:
        if not isinstance(highlights, bool):
            raise SafetyError("highlights must be true or false")
        fragment["highlights"] = highlights
    return fragment


class FirecrawlClient:
    """Bounded Firecrawl v2 API client."""

    def __init__(
        self,
        credentials: Credentials | None = None,
        *,
        timeout: int = 90,
        consumer: str = "python",
        allow_custom_api_url: bool = False,
        local_engine: str | None = None,
    ):
        if local_engine is not None and allow_custom_api_url:
            raise SafetyError("--local-engine and --allow-custom-api-url are mutually exclusive.")
        self.local_engine = local_engine_root(local_engine) if local_engine is not None else None
        if self.local_engine is not None:
            if credentials is not None and credentials.source in {"process-env", "key-file", "user-env"}:
                raise SafetyError("Cloud Firecrawl credentials are never sent to a local engine; omit them or use FIRECRAWL_LOCAL_API_KEY.")
            self.credentials = credentials or load_local_engine_credentials()
        else:
            self.credentials = credentials or load_credentials()
        self.timeout = timeout
        self.consumer = consumer
        self.allow_custom_api_url = allow_custom_api_url

    @property
    def engine(self) -> str:
        return "local" if self.local_engine is not None else "cloud"

    def _root(self) -> str:
        if self.local_engine is not None:
            return self.local_engine
        return api_root(allow_custom=self.allow_custom_api_url)

    def request(
        self,
        path: str,
        *,
        method: str = "GET",
        payload: dict[str, Any] | None = None,
        raw_body: bytes | None = None,
        content_type: str | None = None,
        extra_headers: dict[str, str] | None = None,
        log_usage: bool = False,
        requested_scope: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        from . import __version__
        normalized = "/" + path.strip().lstrip("/")
        if any(ord(ch) <= 32 or ord(ch) == 127 for ch in normalized):
            raise SafetyError("API path contains whitespace or control characters.")
        if self.local_engine is not None and not (self.credentials.api_key or "").strip():
            api_key = ""
        else:
            api_key = _clean_api_key(
                self.credentials.api_key,
                LOCAL_ENGINE_KEY_ENV if self.local_engine is not None else "FIRECRAWL_API_KEY",
            )
        if raw_body is not None:
            body = raw_body
            resolved_ct = content_type or "application/octet-stream"
        else:
            body = None if payload is None else json.dumps(payload, separators=(",", ":")).encode("utf-8")
            resolved_ct = content_type or "application/json"
        headers = {
            "Content-Type": resolved_ct,
            "User-Agent": f"legends-firecrawl/{__version__}",
        }
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        if extra_headers:
            for k, v in extra_headers.items():
                if k.lower() not in {"authorization", "user-agent"}:
                    if any(ord(ch) < 32 or ord(ch) == 127 for ch in str(k) + str(v)):
                        raise SafetyError("HTTP header contains invalid control characters.")
                    headers[k] = v
        request = Request(
            self._root() + normalized,
            data=body,
            method=method.upper(),
            headers=headers,
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:  # nosec B310 - fixed HTTPS root or explicit loopback engine
                raw_bytes = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw_bytes) > MAX_RESPONSE_BYTES:
                raise ApiError(f"Firecrawl response exceeds maximum size limit for {normalized}")
            raw = raw_bytes.decode("utf-8")
            result = json.loads(raw)
        except HTTPError as exc:
            raw = exc.read(MAX_ERROR_BYTES + 1)[:MAX_ERROR_BYTES].decode("utf-8", errors="replace")
            try: received = json.loads(raw)
            except json.JSONDecodeError: received = {"raw_text":raw}
            raise ApiError(f"Firecrawl returned HTTP {exc.code} for {normalized}", response=received) from exc
        except URLError as exc:
            raise ApiError(f"Could not reach Firecrawl for {normalized}: {exc.reason}") from exc
        except (TimeoutError, http.client.HTTPException, OSError) as exc:
            raise ApiError(
                f"Transport failure while reading Firecrawl response for {normalized}: {exc}",
                request_may_have_completed=True,
            ) from exc
        except UnicodeDecodeError as exc:
            raise ApiError(
                f"Firecrawl returned non-UTF-8 response for {normalized}",
                response={"raw_text": raw_bytes[:1000].decode("utf-8", errors="replace")},
            ) from exc
        except json.JSONDecodeError as exc:
            raise ApiError(f"Firecrawl returned invalid JSON for {normalized}", response={"raw_text":raw}) from exc
        if not isinstance(result, dict):
            raise ApiError(f"Firecrawl returned an unexpected response for {normalized}", response={"provider_response":result})
        if result.get("success") is False:
            raise ApiError(f"Firecrawl rejected {normalized}", response=result)
        if log_usage:
            _append_ledger(
                _normalize_ledger_route(normalized),
                result,
                consumer=self.consumer,
                requested_scope=requested_scope,
                engine=self.engine,
            )
        return result

    def credit_usage(self) -> dict[str, Any]:
        return self.request("/v2/team/credit-usage")

    @staticmethod
    def team_usage_preview(view: str = "all", *, by_api_key: bool = False) -> dict[str, Any]:
        norm_view = (view or "all").strip().lower()
        if norm_view not in TEAM_USAGE_VIEWS:
            raise SafetyError(f"team-usage view must be one of: {', '.join(sorted(TEAM_USAGE_VIEWS))}")
        hist_path = (
            "/v2/team/credit-usage/historical?byApiKey=true"
            if by_api_key
            else "/v2/team/credit-usage/historical"
        )
        queue_path = "/v2/team/queue-status"
        token_path = "/v2/team/token-usage"
        token_hist_path = (
            "/v2/team/token-usage/historical?byApiKey=true"
            if by_api_key
            else "/v2/team/token-usage/historical"
        )
        if norm_view == "historical":
            endpoints = [hist_path]
        elif norm_view == "queue-status":
            endpoints = [queue_path]
        elif norm_view == "token-usage":
            endpoints = [token_path]
        elif norm_view == "token-usage-historical":
            endpoints = [token_hist_path]
        else:
            endpoints = [hist_path, queue_path]
        return {
            "operation": "team-usage",
            "view": norm_view,
            "dry_run": True,
            "requires_confirm": False,
            "charged": False,
            "method": "GET",
            "path": endpoints[0] if len(endpoints) == 1 else None,
            "endpoints": endpoints,
            "by_api_key": bool(by_api_key),
            "estimated_credits": 0,
            "note": "No HTTP request was made. Team usage, token usage, and queue telemetry endpoints are free and read-only.",
        }

    def team_credit_usage_historical(self, *, by_api_key: bool = False) -> dict[str, Any]:
        path = (
            "/v2/team/credit-usage/historical?byApiKey=true"
            if by_api_key
            else "/v2/team/credit-usage/historical"
        )
        return self.request(path, method="GET")

    def team_queue_status(self) -> dict[str, Any]:
        return self.request("/v2/team/queue-status", method="GET")

    def team_token_usage(self) -> dict[str, Any]:
        return self.request("/v2/team/token-usage", method="GET")

    def team_token_usage_historical(self, *, by_api_key: bool = False) -> dict[str, Any]:
        path = (
            "/v2/team/token-usage/historical?byApiKey=true"
            if by_api_key
            else "/v2/team/token-usage/historical"
        )
        return self.request(path, method="GET")

    def team_usage(
        self,
        *,
        view: str = "all",
        by_api_key: bool = False,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        plan = self.team_usage_preview(view, by_api_key=by_api_key)
        if dry_run:
            return plan
        if plan["view"] == "historical":
            return self.team_credit_usage_historical(by_api_key=by_api_key)
        if plan["view"] == "queue-status":
            return self.team_queue_status()
        if plan["view"] == "token-usage":
            return self.team_token_usage()
        if plan["view"] == "token-usage-historical":
            return self.team_token_usage_historical(by_api_key=by_api_key)
        historical = self.team_credit_usage_historical(by_api_key=by_api_key)
        queue = self.team_queue_status()
        return {
            "success": True,
            "credit_usage_historical": historical,
            "queue_status": queue,
        }

    @staticmethod
    def team_activity_preview(
        *,
        endpoint: str | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        params: list[tuple[str, str]] = []
        clean_endpoint: str | None = None
        if endpoint is not None:
            if not isinstance(endpoint, str):
                raise SafetyError("activity endpoint must be a string")
            norm_ep = endpoint.strip().lower()
            if norm_ep:
                if norm_ep not in ACTIVITY_ENDPOINTS:
                    raise SafetyError(
                        f"activity endpoint must be one of: {', '.join(sorted(ACTIVITY_ENDPOINTS))}"
                    )
                clean_endpoint = norm_ep
                params.append(("endpoint", norm_ep))
        if limit is not None:
            if type(limit) is not int or not 1 <= limit <= MAX_ACTIVITY_LIMIT:
                raise SafetyError(f"activity limit must be an integer between 1 and {MAX_ACTIVITY_LIMIT}")
            params.append(("limit", str(limit)))
        clean_cursor: str | None = None
        if cursor is not None:
            if not isinstance(cursor, str):
                raise SafetyError("activity cursor must be a string")
            cur = cursor.strip()
            if cur:
                if len(cur) > 512 or any(ord(ch) <= 32 or ord(ch) == 127 for ch in cur):
                    raise SafetyError("activity cursor contains invalid characters or exceeds 512 characters")
                clean_cursor = cur
                params.append(("cursor", cur))
        path = f"/v2/team/activity?{urlencode(params)}" if params else "/v2/team/activity"
        return {
            "operation": "activity",
            "dry_run": True,
            "requires_confirm": False,
            "charged": False,
            "method": "GET",
            "path": path,
            "endpoint": clean_endpoint,
            "limit": limit,
            "cursor": clean_cursor,
            "estimated_credits": 0,
            "note": "No HTTP request was made. Team activity (last 24h) is free and read-only.",
        }

    def team_activity(
        self,
        *,
        endpoint: str | None = None,
        limit: int | None = None,
        cursor: str | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        plan = self.team_activity_preview(endpoint=endpoint, limit=limit, cursor=cursor)
        if dry_run:
            return plan
        return self.request(plan["path"], method="GET")

    def scrape(
        self,
        url: str,
        *,
        formats: list[str | dict[str, Any]] | None = None,
        only_main_content: bool = True,
        max_age_ms: int = 86_400_000,
        country: str = "US",
        links_include_text: bool = False,
        parse_rules: dict[str, Any] | None = None,
        parse_rules_file: str | Path | None = None,
        network_urls: list[str] | None = None,
        markdown_source_preference: list[str] | None = None,
    ) -> dict[str, Any]:
        target = validate_public_url(url)
        selected = normalize_scrape_formats(
            formats,
            links_include_text=links_include_text,
            parse_rules=parse_rules,
            parse_rules_file=parse_rules_file,
            network_urls=network_urls,
            markdown_source_preference=markdown_source_preference,
        )
        if type(max_age_ms) is not int or not 0 <= max_age_ms <= 604_800_000:
            raise SafetyError("max_age_ms must be between 0 and seven days")
        payload = {
            "url": target,
            "formats": selected,
            "onlyMainContent": only_main_content,
            "onlyCleanContent": True,
            "maxAge": max_age_ms,
            "location": {"country": country.upper(), "languages": ["en-US"]},
            "removeBase64Images": True,
            "blockAds": True,
            "storeInCache": False,
        }
        return self.request(
            "/v2/scrape",
            method="POST",
            payload=payload,
            log_usage=True,
            requested_scope={
                "pages": 1,
                "formats": _format_scope_labels(selected),
                "max_age_ms": max_age_ms,
            },
        )

    def map_site(
        self,
        url: str,
        *,
        limit: int = 100,
        search: str | None = None,
        sitemap: str = "include",
        include_subdomains: bool = False,
    ) -> dict[str, Any]:
        target = validate_public_url(url)
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise SafetyError("map limit must be between 1 and 1000")
        if sitemap not in {"only", "include", "skip"}:
            raise SafetyError("sitemap must be only, include, or skip")
        payload: dict[str, Any] = {
            "url": target,
            "limit": limit,
            "sitemap": sitemap,
            "includeSubdomains": include_subdomains,
            "ignoreQueryParameters": True,
        }
        if search:
            payload["search"] = search
        return self.request(
            "/v2/map",
            method="POST",
            payload=payload,
            log_usage=True,
            requested_scope={"limit": limit, "include_subdomains": include_subdomains},
        )

    def search(
        self,
        query: str,
        *,
        limit: int = 5,
        country: str = "US",
        location: str | None = None,
        scrape_results: bool = False,
        include_domains: list[str] | None = None,
        exclude_domains: list[str] | None = None,
        tbs: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        categories: list[str] | None = None,
        highlights: bool | None = None,
        sources: list[str] | None = None,
    ) -> dict[str, Any]:
        needle = query.strip()
        if not needle:
            raise SafetyError("search query is required")
        if type(limit) is not int or not 1 <= limit <= 20:
            raise SafetyError("house search limit must be between 1 and 20")
        selected_sources: list[str] = ["web"]
        if sources is not None:
            raw_sources = [sources] if isinstance(sources, str) else list(sources)
            cleaned_sources: list[str] = []
            for entry in raw_sources:
                if not isinstance(entry, str):
                    raise SafetyError("search sources entries must be strings")
                src = entry.strip().lower()
                if not src:
                    continue
                if src not in SEARCH_SOURCES:
                    raise SafetyError(
                        f"search sources must be among: {', '.join(sorted(SEARCH_SOURCES))}"
                    )
                if src not in cleaned_sources:
                    cleaned_sources.append(src)
            if not cleaned_sources:
                raise SafetyError("search sources must include at least one valid source")
            selected_sources = cleaned_sources
        payload: dict[str, Any] = {
            "query": needle,
            "limit": limit,
            "sources": selected_sources,
            "country": country.upper(),
        }
        if location:
            payload["location"] = location
        if scrape_results:
            payload["scrapeOptions"] = {"formats": ["markdown"], "onlyMainContent": True}
        filters = normalize_search_filters(
            include_domains=include_domains,
            exclude_domains=exclude_domains,
            tbs=tbs,
            date_from=date_from,
            date_to=date_to,
            categories=categories,
            highlights=highlights,
        )
        payload.update(filters)
        scope: dict[str, Any] = {"limit": limit, "scrape_results": scrape_results}
        if selected_sources != ["web"]:
            scope["sources"] = selected_sources
        if filters:
            scope["filters"] = {
                key: (len(value) if key in {"includeDomains", "excludeDomains"} else value)
                for key, value in filters.items()
            }
        return self.request(
            "/v2/search",
            method="POST",
            payload=payload,
            log_usage=True,
            requested_scope=scope,
        )

    @staticmethod
    def _parse_domain_or_breadcrumb(raw_target: str, path_hint: str | None = None) -> tuple[str, str, str | None]:
        cleaned = (raw_target or "").strip()
        if not cleaned:
            raise SafetyError("Target domain or URL is required.")
        split_parts = [seg.strip() for seg in re.split(r"\s*(?:\u203a|\u00bb|\ufffd|>)\s*", cleaned) if seg.strip()]
        first = split_parts[0] if split_parts else cleaned
        extracted_hint = (
            (path_hint.strip().rstrip(".\u2026").strip() or None)
            if isinstance(path_hint, str) and path_hint.strip()
            else None
        )
        if not extracted_hint and len(split_parts) > 1:
            for seg in reversed(split_parts[1:]):
                cand = seg.strip().rstrip(".\u2026").strip()
                if cand and cand not in {"...", "\u2026"}:
                    extracted_hint = cand
                    break
        if "://" not in first:
            first = "https://" + first.lstrip("/")
        validated = validate_public_url(first)
        parsed = urlparse(validated)
        host = (parsed.hostname or "").lower().rstrip(".")
        base_url = f"{parsed.scheme}://{host}"
        if not extracted_hint and parsed.path and parsed.path not in {"", "/"}:
            segs = [s.strip().rstrip(".\u2026").strip() for s in parsed.path.split("/") if s.strip().rstrip(".\u2026").strip()]
            if segs:
                extracted_hint = segs[-1]
        return base_url, host.removeprefix("www."), extracted_hint

    @staticmethod
    def _extract_candidate_urls(
        payload: dict[str, Any],
        expected_domain: str,
        *,
        include_subdomains: bool = False,
    ) -> list[str]:
        urls: list[str] = []
        sources = []
        for key in ("links", "data", "results"):
            val = payload.get(key)
            if isinstance(val, list):
                sources.extend(val)
            elif isinstance(val, dict):
                for subkey in ("web", "links", "results"):
                    if isinstance(val.get(subkey), list):
                        sources.extend(val[subkey])
        for entry in sources:
            u = entry if isinstance(entry, str) else (entry.get("url") if isinstance(entry, dict) else None)
            if not isinstance(u, str) or not u.startswith(("http://", "https://")):
                continue
            try:
                u_clean = validate_public_url(u, resolve_dns=False)
                host = (urlparse(u_clean).hostname or "").lower().rstrip(".").removeprefix("www.")
            except (SafetyError, ValueError):
                continue
            if host == expected_domain or (include_subdomains and host.endswith("." + expected_domain)):
                if u_clean not in urls:
                    urls.append(u_clean)
        return urls

    @staticmethod
    def _score_candidate_url(url: str, *, path_hint: str | None, title: str | None, keyword: str | None) -> int:
        parsed = urlparse(url)
        path_lower = (parsed.path or "/").lower()
        score = 0
        has_hint = bool(path_hint and path_hint.strip())
        if has_hint and path_lower not in {"", "/"}:
            score += 5
        if has_hint and path_hint is not None:
            hint_clean = path_hint.lower().strip().rstrip(".\u2026")
            hint_slug = re.sub(r"[^a-z0-9]+", "-", hint_clean).strip("-")
            hint_trimmed = hint_clean.strip("/")
            path_trimmed = path_lower.strip("/")
            if hint_clean and hint_clean in path_lower:
                score += 100
                if title and hint_trimmed and path_trimmed.startswith(hint_trimmed + "/"):
                    score += 20
            elif hint_slug and hint_slug in path_lower:
                score += 90
            else:
                for tok in re.findall(r"[a-z0-9]{3,}", hint_clean):
                    if tok in path_lower:
                        score += 15
        for text in (title, keyword):
            if text:
                for tok in re.findall(r"[a-z0-9]{3,}", text.lower()):
                    if tok in path_lower:
                        score += 8
        return score

    @staticmethod
    def _is_root_homepage_url(url: str) -> bool:
        parsed = urlparse(url)
        return (parsed.path or "/").strip("/") == "" and not parsed.query

    def resolve_url(
        self,
        domain_or_url: str,
        *,
        path_hint: str | None = None,
        title: str | None = None,
        keyword: str | None = None,
        limit: int = 25,
        scrape: bool = False,
        formats: list[str] | None = None,
        only_main_content: bool = True,
        max_age_ms: int = 86_400_000,
        country: str = "US",
        require_candidate: bool = False,
        allow_homepage_shortcircuit: bool = False,
    ) -> dict[str, Any]:
        """Resolve an exact inner URL from a domain + breadcrumb slug/title hint and optionally scrape it."""
        if type(limit) is not int or not 1 <= limit <= 200:
            raise SafetyError("resolve limit must be between 1 and 200")
        selected_formats = formats or ["markdown"]
        if scrape:
            unknown = [item for item in selected_formats if item not in SCRAPE_ALLOWED_FORMATS]
            if unknown:
                raise SafetyError(f"Unsupported default-safe scrape formats: {', '.join(unknown)}")
            if type(max_age_ms) is not int or not 0 <= max_age_ms <= 604_800_000:
                raise SafetyError("max_age_ms must be between 0 and seven days")
        base_url, root_domain, effective_hint = self._parse_domain_or_breadcrumb(domain_or_url, path_hint)
        if allow_homepage_shortcircuit and effective_hint is None:
            result: dict[str, Any] = {
                "success": True,
                "domain": root_domain,
                "base_url": base_url,
                "resolved_url": base_url,
                "resolution_method": "breadcrumb_root",
                "path_hint": None,
                "title": title,
                "candidates": [base_url],
            }
            if scrape:
                try:
                    result["scraped"] = self.scrape(
                        base_url,
                        formats=selected_formats,
                        only_main_content=only_main_content,
                        max_age_ms=max_age_ms,
                        country=country,
                    )
                except (ApiError, SafetyError) as exc:
                    exc.resolved_result = dict(result)
                    raise
            return result

        search_term = effective_hint or title or keyword
        map_resp: dict[str, Any] | None = None
        map_error: str | None = None
        map_error_response: Any = None
        try:
            map_resp = self.map_site(base_url, limit=limit, search=search_term)
            candidates = self._extract_candidate_urls(map_resp, root_domain)
        except ApiError as exc:
            map_resp = None
            map_error = str(exc)
            map_error_response = exc.response
            candidates = []
        method_used = "map"

        scored = sorted(
            candidates,
            key=lambda u: self._score_candidate_url(u, path_hint=effective_hint, title=title, keyword=keyword),
            reverse=True,
        )
        best_score = (
            self._score_candidate_url(scored[0], path_hint=effective_hint, title=title, keyword=keyword)
            if scored
            else 0
        )

        is_reddit_sub_hint = bool(
            root_domain == "reddit.com"
            and effective_hint
            and re.fullmatch(r"r/[a-z0-9_]+", effective_hint.strip(), re.I)
            and title
        )
        subreddit_container_only = bool(
            is_reddit_sub_hint
            and scored
            and not any(
                (urlparse(u).path or "").lower().strip("/").startswith(effective_hint.lower().strip("/") + "/")
                for u in scored
            )
        )

        search_error: str | None = None
        search_error_response: Any = None
        if (not scored or (search_term and best_score < 15) or subreddit_container_only) and (
            title or effective_hint or keyword
        ):
            query_parts = [f"site:{root_domain}"]
            if title:
                query_parts.append(title)
            elif effective_hint:
                query_parts.append(effective_hint.replace("-", " "))
            elif keyword:
                query_parts.append(keyword)
            try:
                search_resp = self.search(
                    " ".join(query_parts),
                    limit=min(5, limit),
                    country=country,
                    scrape_results=False,
                )
                search_candidates = self._extract_candidate_urls(search_resp, root_domain)
            except ApiError as exc:
                search_candidates = []
                search_error = str(exc)
                search_error_response = exc.response
            for sc in search_candidates:
                if sc not in candidates:
                    candidates.append(sc)
            if search_candidates:
                scored = sorted(
                    candidates,
                    key=lambda u: self._score_candidate_url(u, path_hint=effective_hint, title=title, keyword=keyword),
                    reverse=True,
                )
                method_used = "map+search" if map_resp else "search"

        effective_scored = scored
        if require_candidate:
            effective_scored = [u for u in scored if not self._is_root_homepage_url(u)]
            if is_reddit_sub_hint and effective_hint:
                sub_prefix = effective_hint.lower().strip("/") + "/"
                effective_scored = [
                    u for u in effective_scored if (urlparse(u).path or "").lower().strip("/").startswith(sub_prefix)
                ]

        if not effective_scored and map_error and search_error:
            raise ApiError(
                f"Both /v2/map and /v2/search failed for {root_domain}: "
                f"map=({map_error}); search=({search_error})",
                response={"map": map_error_response, "search": search_error_response},
            )
        if require_candidate and not effective_scored:
            detail_parts: list[str] = []
            if map_error:
                detail_parts.append(f"map failed: {map_error}")
            if search_error:
                detail_parts.append(f"search failed: {search_error}")
            elif title or effective_hint or keyword:
                detail_parts.append("search returned no matching candidates")
            detail = f" ({'; '.join(detail_parts)})" if detail_parts else ""
            raise SafetyError(
                f"Could not resolve an inner URL on {root_domain}"
                f"{f' for hint {effective_hint!r}' if effective_hint else ''}{detail}; "
                "refusing to substitute the site homepage."
            )
        if not effective_scored and map_error and not (title or effective_hint or keyword):
            raise ApiError(map_error, response=map_error_response)

        resolved_url = effective_scored[0] if effective_scored else base_url
        result = {
            "success": True,
            "domain": root_domain,
            "base_url": base_url,
            "resolved_url": resolved_url,
            "resolution_method": method_used,
            "path_hint": effective_hint,
            "title": title,
            "candidates": effective_scored[:10],
        }
        if map_error:
            result["map_error"] = map_error
        if search_error:
            result["search_error"] = search_error
        if scrape:
            try:
                result["scraped"] = self.scrape(
                    resolved_url,
                    formats=selected_formats,
                    only_main_content=only_main_content,
                    max_age_ms=max_age_ms,
                    country=country,
                )
            except (ApiError, SafetyError) as exc:
                exc.resolved_result = dict(result)
                raise
        return result

    @staticmethod
    def crawl_preview(
        url: str,
        *,
        limit: int = 25,
        max_depth: int = 2,
        include_paths: list[str] | None = None,
        exclude_paths: list[str] | None = None,
    ) -> dict[str, Any]:
        target = validate_public_url(url)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise SafetyError("house crawl limit must be between 1 and 100")
        if type(max_depth) is not int or not 0 <= max_depth <= 5:
            raise SafetyError("house crawl depth must be between 0 and 5")
        return {
            "operation": "crawl",
            "dry_run": True,
            "requires_confirm": True,
            "url": target,
            "limit": limit,
            "max_depth": max_depth,
            "include_paths": include_paths or [],
            "exclude_paths": exclude_paths or [],
            "estimated_credits": None,
            "note": "No HTTP request was made. Review scope and re-run crawl with --confirm.",
        }

    def crawl(
        self,
        url: str,
        *,
        confirm: bool = False,
        limit: int = 25,
        max_depth: int = 2,
        include_paths: list[str] | None = None,
        exclude_paths: list[str] | None = None,
    ) -> dict[str, Any]:
        preview = self.crawl_preview(
            url,
            limit=limit,
            max_depth=max_depth,
            include_paths=include_paths,
            exclude_paths=exclude_paths,
        )
        if not confirm:
            raise SafetyError("crawl is multi-page and requires --confirm after reviewing crawl-preview")
        payload = {
            "url": preview["url"],
            "limit": limit,
            "maxDiscoveryDepth": max_depth,
            "includePaths": include_paths or [],
            "excludePaths": exclude_paths or [],
            "ignoreQueryParameters": True,
            "crawlEntireDomain": False,
            "allowExternalLinks": False,
            "allowSubdomains": False,
            "scrapeOptions": {
                "formats": ["markdown"],
                "onlyMainContent": True,
                "onlyCleanContent": True,
                "removeBase64Images": True,
                "blockAds": True,
                "storeInCache": False,
            },
        }
        return self.request(
            "/v2/crawl",
            method="POST",
            payload=payload,
            log_usage=True,
            requested_scope={"limit": limit, "max_depth": max_depth},
        )

    def crawl_status(self, job_id: str) -> dict[str, Any]:
        value = job_id.strip()
        if not JOB_ID_PATTERN.fullmatch(value):
            raise SafetyError("crawl job id format is invalid")
        return self.request(f"/v2/crawl/{value}")

    @staticmethod
    def crawl_params_preview_plan(url: str, prompt: str) -> dict[str, Any]:
        target = validate_public_url(url)
        needle = (prompt or "").strip()
        if not needle:
            raise SafetyError("crawl params-preview prompt is required")
        if len(needle) > MAX_CRAWL_PARAMS_PROMPT_LEN:
            raise SafetyError(f"crawl params-preview prompt exceeds {MAX_CRAWL_PARAMS_PROMPT_LEN} characters")
        return {
            "operation": "crawl-preview",
            "mode": "params-preview",
            "dry_run": True,
            "requires_confirm": True,
            "method": "POST",
            "path": "/v2/crawl/params-preview",
            "url": target,
            "prompt": needle,
            "payload": {"url": target, "prompt": needle},
            "estimated_credits": 0,
            "note": (
                "No HTTP request was made. Re-run crawl-preview --prompt with --confirm "
                "to generate crawl parameters via POST /v2/crawl/params-preview."
            ),
        }

    def crawl_params_preview(
        self,
        url: str,
        prompt: str,
        *,
        confirm: bool = False,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        plan = self.crawl_params_preview_plan(url, prompt)
        if dry_run:
            return plan
        if not confirm:
            raise SafetyError(
                "crawl-preview --prompt calls POST /v2/crawl/params-preview and requires --confirm (or pass --dry-run to preview)"
            )
        return self.request("/v2/crawl/params-preview", method="POST", payload=plan["payload"], log_usage=False)

    @staticmethod
    def crawl_cancel_preview(job_id: str) -> dict[str, Any]:
        value = (job_id or "").strip()
        if not JOB_ID_PATTERN.fullmatch(value):
            raise SafetyError("crawl job id format is invalid")
        return {
            "operation": "crawl-cancel",
            "dry_run": True,
            "requires_confirm": True,
            "method": "DELETE",
            "path": f"/v2/crawl/{value}",
            "job_id": value,
            "estimated_credits": 0,
            "note": "No HTTP request was made. Re-run crawl-cancel with --confirm to cancel the active crawl job.",
        }

    def crawl_cancel(self, job_id: str, *, confirm: bool = False, dry_run: bool = False) -> dict[str, Any]:
        plan = self.crawl_cancel_preview(job_id)
        if dry_run:
            return plan
        if not confirm:
            raise SafetyError("cancelling a crawl job requires --confirm (or pass --dry-run to preview)")
        return self.request(plan["path"], method="DELETE")

    def crawl_errors(self, job_id: str, *, dry_run: bool = False) -> dict[str, Any]:
        value = (job_id or "").strip()
        if not JOB_ID_PATTERN.fullmatch(value):
            raise SafetyError("crawl job id format is invalid")
        if dry_run:
            return {
                "operation": "crawl-errors",
                "dry_run": True,
                "requires_confirm": False,
                "method": "GET",
                "path": f"/v2/crawl/{value}/errors",
                "job_id": value,
                "estimated_credits": 0,
            }
        return self.request(f"/v2/crawl/{value}/errors")

    def crawl_active(self, *, dry_run: bool = False) -> dict[str, Any]:
        if dry_run:
            return {
                "operation": "crawl-active",
                "dry_run": True,
                "requires_confirm": False,
                "method": "GET",
                "path": "/v2/crawl/active",
                "estimated_credits": 0,
            }
        return self.request("/v2/crawl/active")

    @staticmethod
    def _load_urls_file(urls_file: str | Path) -> list[str]:
        target = _safe_local_path(urls_file)
        if not target.exists() or not target.is_file():
            raise SafetyError(f"Batch URLs file does not exist or is not a regular file: {target.name}")
        try:
            if target.stat().st_size > 2 * 1024 * 1024:
                raise SafetyError("Batch URLs file exceeds maximum size limit (2 MB)")
            content = target.read_text(encoding="utf-8-sig")
        except SafetyError:
            raise
        except (OSError, UnicodeDecodeError) as exc:
            raise SafetyError(f"Cannot read batch URLs file {target.name}: {exc.__class__.__name__}") from None
        lines: list[str] = []
        for raw_line in content.splitlines():
            cleaned = raw_line.strip()
            if cleaned and not cleaned.startswith("#"):
                lines.append(cleaned)
        return lines

    @classmethod
    def batch_scrape_preview(
        cls,
        urls: list[str] | None = None,
        *,
        urls_file: str | Path | None = None,
        formats: list[str] | None = None,
        only_main_content: bool = True,
        max_age_ms: int = 86_400_000,
        country: str = "US",
        max_urls: int = DEFAULT_BATCH_SCRAPE_MAX_URLS,
        max_concurrency: int | None = None,
        ignore_invalid_urls: bool = False,
    ) -> dict[str, Any]:
        if type(max_urls) is not int or not 1 <= max_urls <= MAX_BATCH_SCRAPE_URLS:
            raise SafetyError(f"batch-scrape max_urls must be an integer between 1 and {MAX_BATCH_SCRAPE_URLS}")
        raw_urls: list[str] = []
        for u in urls or []:
            if isinstance(u, str) and u.strip():
                raw_urls.append(u.strip())
        if urls_file is not None:
            raw_urls.extend(cls._load_urls_file(urls_file))
        deduped_raw: list[str] = []
        for u in raw_urls:
            if u not in deduped_raw:
                deduped_raw.append(u)
        if not deduped_raw:
            raise SafetyError("batch-scrape requires at least one public URL via --urls or --urls-file")
        if len(deduped_raw) > max_urls:
            raise SafetyError(
                f"batch-scrape URL count ({len(deduped_raw)}) exceeds spend cap --max-urls ({max_urls}); "
                f"raise --max-urls (up to {MAX_BATCH_SCRAPE_URLS}) or split the batch"
            )
        validated_urls = [validate_public_url(u) for u in deduped_raw]
        selected = formats or ["markdown"]
        unknown = [item for item in selected if item not in SCRAPE_ALLOWED_FORMATS]
        if unknown:
            raise SafetyError(f"Unsupported default-safe scrape formats: {', '.join(unknown)}")
        if type(max_age_ms) is not int or not 0 <= max_age_ms <= 604_800_000:
            raise SafetyError("max_age_ms must be between 0 and seven days")
        if max_concurrency is not None and (
            type(max_concurrency) is not int or not 1 <= max_concurrency <= MAX_BATCH_SCRAPE_CONCURRENCY
        ):
            raise SafetyError(
                f"batch-scrape max_concurrency must be an integer between 1 and {MAX_BATCH_SCRAPE_CONCURRENCY}"
            )
        payload: dict[str, Any] = {
            "urls": validated_urls,
            "formats": selected,
            "onlyMainContent": only_main_content,
            "onlyCleanContent": True,
            "maxAge": max_age_ms,
            "location": {"country": country.upper(), "languages": ["en-US"]},
            "removeBase64Images": True,
            "blockAds": True,
            "storeInCache": False,
            "ignoreInvalidURLs": bool(ignore_invalid_urls),
        }
        if max_concurrency is not None:
            payload["maxConcurrency"] = max_concurrency
        return {
            "operation": "batch-scrape",
            "action": "start",
            "dry_run": True,
            "requires_confirm": True,
            "method": "POST",
            "path": "/v2/batch/scrape",
            "url_count": len(validated_urls),
            "max_urls_cap": max_urls,
            "urls": validated_urls,
            "payload": payload,
            "estimated_credits": len(validated_urls),
            "note": (
                "No HTTP request was made. Review URL count, formats, and --max-urls spend cap, "
                "then re-run batch-scrape start with --confirm."
            ),
        }

    def batch_scrape(
        self,
        urls: list[str] | None = None,
        *,
        urls_file: str | Path | None = None,
        formats: list[str] | None = None,
        only_main_content: bool = True,
        max_age_ms: int = 86_400_000,
        country: str = "US",
        max_urls: int = DEFAULT_BATCH_SCRAPE_MAX_URLS,
        max_concurrency: int | None = None,
        ignore_invalid_urls: bool = False,
        confirm: bool = False,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        plan = self.batch_scrape_preview(
            urls,
            urls_file=urls_file,
            formats=formats,
            only_main_content=only_main_content,
            max_age_ms=max_age_ms,
            country=country,
            max_urls=max_urls,
            max_concurrency=max_concurrency,
            ignore_invalid_urls=ignore_invalid_urls,
        )
        if dry_run:
            return plan
        if not confirm:
            raise SafetyError(
                f"batch-scrape scrapes {plan['url_count']} URLs and requires --confirm (or pass --dry-run to preview)"
            )
        return self.request(
            "/v2/batch/scrape",
            method="POST",
            payload=plan["payload"],
            log_usage=True,
            requested_scope={
                "url_count": plan["url_count"],
                "max_urls": max_urls,
                "formats": plan["payload"]["formats"],
            },
        )

    def batch_scrape_status(self, job_id: str, *, dry_run: bool = False) -> dict[str, Any]:
        value = (job_id or "").strip()
        if not JOB_ID_PATTERN.fullmatch(value):
            raise SafetyError("batch-scrape job id format is invalid")
        if dry_run:
            return {
                "operation": "batch-scrape",
                "action": "status",
                "dry_run": True,
                "requires_confirm": False,
                "method": "GET",
                "path": f"/v2/batch/scrape/{value}",
                "job_id": value,
                "estimated_credits": 0,
            }
        return self.request(f"/v2/batch/scrape/{value}")

    def batch_scrape_cancel(self, job_id: str, *, confirm: bool = False, dry_run: bool = False) -> dict[str, Any]:
        value = (job_id or "").strip()
        if not JOB_ID_PATTERN.fullmatch(value):
            raise SafetyError("batch-scrape job id format is invalid")
        if dry_run:
            return {
                "operation": "batch-scrape",
                "action": "cancel",
                "dry_run": True,
                "requires_confirm": True,
                "method": "DELETE",
                "path": f"/v2/batch/scrape/{value}",
                "job_id": value,
                "estimated_credits": 0,
                "note": "No HTTP request was made. Re-run batch-scrape cancel with --confirm to cancel the job.",
            }
        if not confirm:
            raise SafetyError("cancelling a batch-scrape job requires --confirm (or pass --dry-run to preview)")
        return self.request(f"/v2/batch/scrape/{value}", method="DELETE")

    def batch_scrape_errors(self, job_id: str, *, dry_run: bool = False) -> dict[str, Any]:
        value = (job_id or "").strip()
        if not JOB_ID_PATTERN.fullmatch(value):
            raise SafetyError("batch-scrape job id format is invalid")
        if dry_run:
            return {
                "operation": "batch-scrape",
                "action": "errors",
                "dry_run": True,
                "requires_confirm": False,
                "method": "GET",
                "path": f"/v2/batch/scrape/{value}/errors",
                "job_id": value,
                "estimated_credits": 0,
            }
        return self.request(f"/v2/batch/scrape/{value}/errors")

    @staticmethod
    def _canonical_url_from_paper_id(prefix: str, raw_id: str) -> str | None:
        scheme = (prefix or "").strip().lower()
        clean_id = (raw_id or "").strip()
        if clean_id.lower().startswith(f"{scheme}:"):
            clean_id = clean_id.split(":", 1)[1].strip()
        if (
            not clean_id
            or ".." in clean_id
            or "@" in clean_id
            or "://" in clean_id
            or any(ch.isspace() or ord(ch) < 32 for ch in clean_id)
        ):
            return None
        if scheme == "arxiv":
            return f"https://arxiv.org/abs/{clean_id}"
        if scheme in {"pubmed", "pmid"}:
            return f"https://pubmed.ncbi.nlm.nih.gov/{clean_id}/"
        if scheme == "biorxiv":
            return f"https://www.biorxiv.org/content/{clean_id}"
        if scheme == "medrxiv":
            return f"https://www.medrxiv.org/content/{clean_id}"
        if scheme == "doi":
            return f"https://doi.org/{clean_id}"
        return None

    @classmethod
    def _derive_result_item_url(cls, item: dict[str, Any]) -> str | None:
        direct = item.get("url") or item.get("readmeUrl") or item.get("pdfUrl")
        if isinstance(direct, str) and direct.strip().startswith(("http://", "https://")):
            return direct.strip()
        primary_id = item.get("primaryId")
        if isinstance(primary_id, str) and ":" in primary_id:
            prefix, raw_id = primary_id.split(":", 1)
            derived = cls._canonical_url_from_paper_id(prefix, raw_id)
            if derived:
                return derived
        ids = item.get("ids")
        if isinstance(ids, dict):
            lowered_ids = {str(k).strip().lower(): v for k, v in ids.items()}
            for key in ("arxiv", "pubmed", "pmid", "biorxiv", "medrxiv", "doi"):
                val = lowered_ids.get(key)
                raw_val: str | None = None
                if isinstance(val, str) and val.strip():
                    raw_val = val.strip()
                elif isinstance(val, (list, tuple)):
                    for elem in val:
                        if isinstance(elem, str) and elem.strip():
                            raw_val = elem.strip()
                            break
                if raw_val:
                    derived = cls._canonical_url_from_paper_id(key, raw_val)
                    if derived:
                        return derived
        return None

    def _scrape_result_urls(
        self,
        results: list[Any],
        *,
        limit: int,
        formats: list[str] | None,
        country: str,
    ) -> list[dict[str, Any]]:
        urls: list[str] = []
        for item in results:
            if not isinstance(item, dict):
                continue
            cand = self._derive_result_item_url(item)
            if not cand:
                continue
            try:
                validated = validate_public_url(cand, resolve_dns=False)
            except SafetyError:
                continue
            if validated not in urls:
                urls.append(validated)
            if len(urls) >= limit:
                break
        scraped: list[dict[str, Any]] = []
        for target in urls:
            try:
                scraped.append({
                    "url": target,
                    "response": self.scrape(target, formats=formats or ["markdown"], country=country),
                })
            except (ApiError, SafetyError) as exc:
                scraped.append({"url": target, "error": str(exc)})
        return scraped

    @staticmethod
    def developer_preview(
        query: str,
        *,
        limit: int = 10,
        scrape: bool = False,
        formats: list[str] | None = None,
    ) -> dict[str, Any]:
        needle = (query or "").strip()
        if not needle:
            raise SafetyError("developer search query is required")
        max_limit = 20 if scrape else 100
        if type(limit) is not int or not 1 <= limit <= max_limit:
            raise SafetyError(f"developer search limit must be between 1 and {max_limit}")
        selected = formats or ["markdown"]
        if scrape:
            unknown = [item for item in selected if item not in SCRAPE_ALLOWED_FORMATS]
            if unknown:
                raise SafetyError(f"Unsupported default-safe scrape formats: {', '.join(unknown)}")
        params = urlencode([("query", needle), ("k", str(limit)), ("integration", "cli")])
        return {
            "operation": "developer",
            "dry_run": True,
            "requires_confirm": True,
            "method": "GET",
            "path": f"/v2/search/developer?{params}",
            "query": needle,
            "limit": limit,
            "scrape": scrape,
            "formats": selected if scrape else [],
            "estimated_credits": None,
            "note": "No HTTP request was made. Review scope and re-run developer with --confirm.",
        }

    def developer_search(
        self,
        query: str,
        *,
        limit: int = 10,
        scrape: bool = False,
        formats: list[str] | None = None,
        country: str = "US",
        confirm: bool = False,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        plan = self.developer_preview(query, limit=limit, scrape=scrape, formats=formats)
        if dry_run:
            return plan
        if not confirm:
            raise SafetyError("developer search requires --confirm (or pass --dry-run to preview)")
        response = self.request(
            plan["path"],
            method="GET",
            log_usage=True,
            requested_scope={"limit": limit, "scrape": scrape},
        )
        if scrape:
            items_for_scrape: list[Any] | None = None
            if isinstance(response.get("results"), list):
                items_for_scrape = response["results"]
            elif isinstance(response.get("data"), dict) and isinstance(response["data"].get("results"), list):
                items_for_scrape = response["data"]["results"]
            elif isinstance(response.get("paper"), dict):
                items_for_scrape = [response["paper"]]
            elif any(k in response for k in ("primaryId", "ids", "url", "pdfUrl", "readmeUrl")):
                items_for_scrape = [response]
            if items_for_scrape is not None:
                response = {
                    **response,
                    "scraped_results": self._scrape_result_urls(
                        items_for_scrape, limit=limit, formats=formats, country=country
                    ),
                }
        return response

    @staticmethod
    def research_preview(
        query: str = "",
        *,
        limit: int = 10,
        scrape: bool = False,
        formats: list[str] | None = None,
        mode: str = "papers",
        authors: list[str] | None = None,
        categories: list[str] | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        paper_id: str | None = None,
        seed_ids: list[str] | None = None,
        intent: str | None = None,
        relation_mode: str | None = None,
        question: str | None = None,
        rerank: bool = False,
    ) -> dict[str, Any]:
        norm_mode = (mode or "papers").strip().lower()
        accepted_modes = RESEARCH_MODES | frozenset(RESEARCH_DEPRECATED_MODES)
        if norm_mode not in accepted_modes:
            raise SafetyError(f"research mode must be one of: {', '.join(sorted(RESEARCH_MODES))}")
        max_limit = 20 if scrape else 100
        if type(limit) is not int or not 1 <= limit <= max_limit:
            raise SafetyError(f"research limit must be between 1 and {max_limit}")
        selected = formats or ["markdown"]
        if scrape:
            unknown = [item for item in selected if item not in SCRAPE_ALLOWED_FORMATS]
            if unknown:
                raise SafetyError(f"Unsupported default-safe scrape formats: {', '.join(unknown)}")
        pairs: list[tuple[str, str]] = []
        base = "/v2/search/research"
        deprecation_warning: str | None = None
        effective_mode = norm_mode
        if norm_mode == "papers":
            needle = (query or "").strip()
            if not needle:
                raise SafetyError("research query is required")
            pairs.append(("query", needle))
            pairs.append(("k", str(limit)))
            for author in authors or []:
                if author.strip():
                    pairs.append(("authors", author.strip()))
            for cat in categories or []:
                if cat.strip():
                    pairs.append(("categories", cat.strip()))
            if date_from:
                pairs.append(("from", date_from.strip()))
            if date_to:
                pairs.append(("to", date_to.strip()))
            endpoint = f"{base}/papers"
        elif norm_mode == "inspect":
            pid = _validate_paper_id(paper_id or query)
            endpoint = f"{base}/papers/{quote(pid, safe='')}"
        elif norm_mode == "read":
            pid = _validate_paper_id(paper_id or query)
            q = (question or "").strip()
            if not q:
                raise SafetyError("research read mode requires --question")
            pairs.append(("query", q))
            pairs.append(("k", str(limit)))
            endpoint = f"{base}/papers/{quote(pid, safe='')}"
        elif norm_mode == "related":
            seeds = [_validate_paper_id(s) for s in (seed_ids or ([paper_id] if paper_id else ([query] if query else [])))]
            if not seeds:
                raise SafetyError("research related mode requires at least one seed paper id")
            intent_clean = (intent or "").strip()
            if not intent_clean:
                raise SafetyError("research related mode requires --intent")
            pairs.append(("intent", intent_clean))
            if relation_mode:
                rm = relation_mode.strip().lower()
                if rm not in RESEARCH_RELATION_MODES:
                    raise SafetyError("relation mode must be similar, citers, or references")
                pairs.append(("mode", rm))
            pairs.append(("k", str(limit)))
            if rerank:
                pairs.append(("rerank", "true"))
            for anchor in seeds[1:]:
                pairs.append(("anchor", anchor))
            endpoint = f"{base}/papers/{quote(seeds[0], safe='')}/similar"
        else:  # deprecated alias: github -> developer
            needle = (query or "").strip()
            if not needle:
                raise SafetyError("research github query is required")
            pairs.append(("query", needle))
            pairs.append(("k", str(limit)))
            endpoint = "/v2/search/developer"
            effective_mode = "developer"
            deprecation_warning = (
                "research --mode github is deprecated because Firecrawl removed /v2/search/research/github; "
                "transparently redirected to GET /v2/search/developer (use 'lfc developer' directly)."
            )
        pairs.append(("integration", "cli"))
        full_path = f"{endpoint}?{urlencode(pairs)}"
        plan: dict[str, Any] = {
            "operation": "research",
            "mode": effective_mode,
            "dry_run": True,
            "requires_confirm": True,
            "method": "GET",
            "path": full_path,
            "query": (query or "").strip(),
            "limit": limit,
            "scrape": scrape,
            "formats": selected if scrape else [],
            "estimated_credits": None,
            "note": "No HTTP request was made. Review scope and re-run research with --confirm.",
        }
        if deprecation_warning:
            plan["requested_mode"] = norm_mode
            plan["deprecated_mode"] = True
            plan["deprecation_warning"] = deprecation_warning
            plan["warning"] = deprecation_warning
        return plan

    def research_search(
        self,
        query: str = "",
        *,
        limit: int = 10,
        scrape: bool = False,
        formats: list[str] | None = None,
        country: str = "US",
        mode: str = "papers",
        authors: list[str] | None = None,
        categories: list[str] | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        paper_id: str | None = None,
        seed_ids: list[str] | None = None,
        intent: str | None = None,
        relation_mode: str | None = None,
        question: str | None = None,
        rerank: bool = False,
        confirm: bool = False,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        plan = self.research_preview(
            query,
            limit=limit,
            scrape=scrape,
            formats=formats,
            mode=mode,
            authors=authors,
            categories=categories,
            date_from=date_from,
            date_to=date_to,
            paper_id=paper_id,
            seed_ids=seed_ids,
            intent=intent,
            relation_mode=relation_mode,
            question=question,
            rerank=rerank,
        )
        if plan.get("deprecation_warning"):
            warnings.warn(plan["deprecation_warning"], DeprecationWarning, stacklevel=2)
        if dry_run:
            return plan
        if not confirm:
            raise SafetyError("research search requires --confirm (or pass --dry-run to preview)")
        response = self.request(
            plan["path"],
            method="GET",
            log_usage=True,
            requested_scope={"mode": plan["mode"], "limit": limit, "scrape": scrape},
        )
        if plan.get("deprecation_warning"):
            response = {
                **response,
                "deprecation_warning": plan["deprecation_warning"],
                "redirected_from": f"research:{plan.get('requested_mode', 'github')}",
                "redirected_to": "/v2/search/developer",
            }
        if scrape:
            items_for_scrape: list[Any] | None = None
            if isinstance(response.get("results"), list):
                items_for_scrape = response["results"]
            elif isinstance(response.get("data"), dict) and isinstance(response["data"].get("results"), list):
                items_for_scrape = response["data"]["results"]
            elif isinstance(response.get("paper"), dict):
                items_for_scrape = [response["paper"]]
            elif any(k in response for k in ("primaryId", "ids", "url", "pdfUrl", "readmeUrl")):
                items_for_scrape = [response]
            if items_for_scrape is not None:
                response = {
                    **response,
                    "scraped_results": self._scrape_result_urls(
                        items_for_scrape, limit=limit, formats=formats, country=country
                    ),
                }
        return response

    @staticmethod
    def gov_preview(
        query: str,
        *,
        limit: int = 10,
        jurisdiction: str | None = None,
        court: str | None = None,
        court_type: str | None = None,
        cites: list[str] | None = None,
        domain: str | None = None,
        sources: list[str] | None = None,
        method: str = "GET",
        scrape: bool = False,
        formats: list[str] | None = None,
    ) -> dict[str, Any]:
        needle = (query or "").strip()
        if not needle:
            raise SafetyError("gov search query is required")
        norm_method = (method or "GET").strip().upper()
        if norm_method not in {"GET", "POST"}:
            raise SafetyError("gov search method must be GET or POST")
        max_limit = 20 if scrape else 100
        if type(limit) is not int or not 1 <= limit <= max_limit:
            raise SafetyError(f"gov search limit must be between 1 and {max_limit}")
        selected = formats or ["markdown"]
        if scrape:
            unknown = [item for item in selected if item not in SCRAPE_ALLOWED_FORMATS]
            if unknown:
                raise SafetyError(f"Unsupported default-safe scrape formats: {', '.join(unknown)}")
        clean_jurisdiction = jurisdiction.strip() if isinstance(jurisdiction, str) and jurisdiction.strip() else None
        clean_court = court.strip() if isinstance(court, str) and court.strip() else None
        clean_court_type = court_type.strip().lower() if isinstance(court_type, str) and court_type.strip() else None
        if clean_court_type and clean_court_type not in GOV_COURT_TYPES:
            raise SafetyError(f"gov court_type must be one of: {', '.join(sorted(GOV_COURT_TYPES))}")
        clean_cites = [c.strip() for c in (cites or []) if isinstance(c, str) and c.strip()]
        if len(clean_cites) > GOV_MAX_CITES:
            raise SafetyError(f"gov cites cannot exceed {GOV_MAX_CITES} entries")
        clean_domain = domain.strip().lower().rstrip(".") if isinstance(domain, str) and domain.strip() else None
        clean_sources = [s.strip().lower() for s in (sources or []) if isinstance(s, str) and s.strip()]
        bad_sources = [s for s in clean_sources if s not in GOV_SOURCES]
        if bad_sources:
            raise SafetyError(f"gov sources must be chosen from: {', '.join(sorted(GOV_SOURCES))}")

        payload: dict[str, Any] | None = None
        if norm_method == "POST":
            payload = {"query": needle, "k": limit}
            if clean_jurisdiction:
                payload["jurisdiction"] = clean_jurisdiction
            if clean_court:
                payload["court"] = clean_court
            if clean_court_type:
                payload["courtType"] = clean_court_type
            if clean_cites:
                payload["cites"] = clean_cites
            if clean_domain:
                payload["domain"] = clean_domain
            if clean_sources:
                payload["sources"] = clean_sources
            full_path = "/v2/search/gov"
        else:
            pairs: list[tuple[str, str]] = [("query", needle), ("k", str(limit))]
            if clean_jurisdiction:
                pairs.append(("jurisdiction", clean_jurisdiction))
            if clean_court:
                pairs.append(("court", clean_court))
            if clean_court_type:
                pairs.append(("courtType", clean_court_type))
            for cite in clean_cites:
                pairs.append(("cites", cite))
            if clean_domain:
                pairs.append(("domain", clean_domain))
            for src in clean_sources:
                pairs.append(("sources", src))
            full_path = f"/v2/search/gov?{urlencode(pairs)}"

        return {
            "operation": "gov",
            "dry_run": True,
            "requires_confirm": True,
            "method": norm_method,
            "path": full_path,
            "payload": payload,
            "query": needle,
            "limit": limit,
            "scrape": scrape,
            "formats": selected if scrape else [],
            "estimated_credits": None,
            "note": "No HTTP request was made. Review scope and re-run gov with --confirm.",
        }

    def gov_search(
        self,
        query: str,
        *,
        limit: int = 10,
        jurisdiction: str | None = None,
        court: str | None = None,
        court_type: str | None = None,
        cites: list[str] | None = None,
        domain: str | None = None,
        sources: list[str] | None = None,
        method: str = "GET",
        scrape: bool = False,
        formats: list[str] | None = None,
        country: str = "US",
        confirm: bool = False,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        plan = self.gov_preview(
            query,
            limit=limit,
            jurisdiction=jurisdiction,
            court=court,
            court_type=court_type,
            cites=cites,
            domain=domain,
            sources=sources,
            method=method,
            scrape=scrape,
            formats=formats,
        )
        if dry_run:
            return plan
        if not confirm:
            raise SafetyError("gov search requires --confirm (or pass --dry-run to preview)")
        response = self.request(
            plan["path"],
            method=plan["method"],
            payload=plan["payload"],
            log_usage=True,
            requested_scope={"limit": limit, "scrape": scrape, "method": plan["method"]},
        )
        if scrape:
            items_for_scrape: list[Any] | None = None
            if isinstance(response.get("results"), list):
                items_for_scrape = response["results"]
            elif isinstance(response.get("data"), list):
                items_for_scrape = response["data"]
            elif isinstance(response.get("data"), dict):
                data = response["data"]
                combined: list[Any] = []
                for key in ("gov", "web", "results"):
                    val = data.get(key)
                    if isinstance(val, list):
                        combined.extend(val)
                items_for_scrape = combined
            if items_for_scrape is not None:
                response = {
                    **response,
                    "scraped_results": self._scrape_result_urls(
                        items_for_scrape, limit=limit, formats=formats, country=country
                    ),
                }
        return response

    @staticmethod
    def parse_preview(
        file_path: str | Path,
        *,
        formats: list[str] | None = None,
        only_main_content: bool = True,
        query: str | None = None,
        include_tags: list[str] | None = None,
        exclude_tags: list[str] | None = None,
        timeout_ms: int | None = None,
    ) -> dict[str, Any]:
        target = _safe_local_path(file_path)
        if not target.exists() or not target.is_file():
            raise SafetyError(f"Parse target does not exist or is not a regular file: {target.name}")
        ext = target.suffix.lower()
        if ext not in PARSE_SUPPORTED_EXTENSIONS:
            raise SafetyError(
                f"Unsupported file type '{ext or '(none)'}'. Supported: {', '.join(sorted(PARSE_SUPPORTED_EXTENSIONS))}"
            )
        size = target.stat().st_size
        if size > MAX_PARSE_BYTES:
            raise SafetyError(f"File exceeds maximum /v2/parse upload size ({MAX_PARSE_BYTES} bytes)")
        selected = list(formats) if formats else ["markdown"]
        unknown = [item for item in selected if item not in PARSE_ALLOWED_FORMATS]
        if unknown:
            raise SafetyError(f"Unsupported parse formats: {', '.join(unknown)}")
        if timeout_ms is not None and (type(timeout_ms) is not int or not 1000 <= timeout_ms <= 300_000):
            raise SafetyError("parse timeout_ms must be between 1000 and 300000")
        api_formats: list[Any] = list(selected)
        if query and query.strip():
            api_formats.append({"type": "query", "prompt": query.strip()})
        options_payload: dict[str, Any] = {
            "formats": api_formats,
            "integration": "cli",
            "onlyMainContent": only_main_content,
        }
        if include_tags:
            options_payload["includeTags"] = include_tags
        if exclude_tags:
            options_payload["excludeTags"] = exclude_tags
        if timeout_ms is not None:
            options_payload["timeout"] = timeout_ms
        return {
            "operation": "parse",
            "dry_run": True,
            "requires_confirm": True,
            "method": "POST",
            "path": "/v2/parse",
            "file": str(target),
            "filename": target.name,
            "content_type": PARSE_CONTENT_TYPES[ext],
            "bytes": size,
            "options": options_payload,
            "estimated_credits": 1,
            "note": "No HTTP request was made. Review file scope and re-run parse with --confirm.",
        }

    def parse_file(
        self,
        file_path: str | Path,
        *,
        formats: list[str] | None = None,
        only_main_content: bool = True,
        query: str | None = None,
        include_tags: list[str] | None = None,
        exclude_tags: list[str] | None = None,
        timeout_ms: int | None = None,
        confirm: bool = False,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        plan = self.parse_preview(
            file_path,
            formats=formats,
            only_main_content=only_main_content,
            query=query,
            include_tags=include_tags,
            exclude_tags=exclude_tags,
            timeout_ms=timeout_ms,
        )
        if dry_run:
            return plan
        if not confirm:
            raise SafetyError("parse uploads a local file and requires --confirm (or pass --dry-run to preview)")
        target = _safe_local_path(plan["file"])
        if not target.exists() or not target.is_file():
            raise SafetyError(f"Parse target does not exist or is not a regular file: {target.name}")
        file_bytes = target.read_bytes()
        if len(file_bytes) > MAX_PARSE_BYTES:
            raise SafetyError(f"File exceeds maximum /v2/parse upload size ({MAX_PARSE_BYTES} bytes)")
        body, content_type = _encode_multipart(
            "file",
            plan["filename"],
            plan["content_type"],
            file_bytes,
            {"options": json.dumps(plan["options"], separators=(",", ":"))},
        )
        return self.request(
            "/v2/parse",
            method="POST",
            raw_body=body,
            content_type=content_type,
            log_usage=True,
            requested_scope={"pages": 1, "bytes": plan["bytes"], "formats": plan["options"]["formats"]},
        )

    @staticmethod
    def agent_preview(
        prompt: str,
        *,
        urls: list[str] | None = None,
        model: str = DEFAULT_AGENT_MODEL,
        max_credits: int = 25,
        schema: dict[str, Any] | None = None,
        schema_file: str | Path | None = None,
        strict_constrain_to_urls: bool = False,
    ) -> dict[str, Any]:
        needle = (prompt or "").strip()
        if not needle:
            raise SafetyError("agent prompt is required")
        if model not in AGENT_MODELS:
            raise SafetyError(f"agent model must be one of: {', '.join(sorted(AGENT_MODELS))}")
        if type(max_credits) is not int or not 1 <= max_credits <= MAX_AGENT_CREDITS:
            raise SafetyError(f"agent max_credits must be an integer between 1 and {MAX_AGENT_CREDITS}")
        validated_urls: list[str] = []
        for u in urls or []:
            validated_urls.append(validate_public_url(u))
        resolved_schema = schema
        if schema_file is not None:
            sp = _safe_local_path(schema_file)
            if not sp.is_file():
                raise SafetyError(f"Schema file not found: {sp.name}")
            if sp.stat().st_size > 2 * 1024 * 1024:
                raise SafetyError("Schema file exceeds maximum size limit (2 MB)")
            try:
                loaded = json.loads(sp.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise SafetyError(f"Invalid JSON in schema file: {exc}") from None
            if not isinstance(loaded, dict):
                raise SafetyError("Agent schema must be a JSON object")
            resolved_schema = loaded
        elif resolved_schema is not None and not isinstance(resolved_schema, dict):
            raise SafetyError("Agent schema must be a JSON object")
        payload: dict[str, Any] = {
            "prompt": needle,
            "integration": "cli",
            "model": model,
            "maxCredits": max_credits,
        }
        if validated_urls:
            payload["urls"] = validated_urls
        if resolved_schema is not None:
            payload["schema"] = resolved_schema
        if strict_constrain_to_urls:
            payload["strictConstrainToURLs"] = True
        plan: dict[str, Any] = {
            "operation": "agent",
            "dry_run": True,
            "requires_confirm": True,
            "method": "POST",
            "path": "/v2/agent",
            "payload": payload,
            "max_credits_cap": max_credits,
            "estimated_credits": None,
            "note": "No HTTP request was made. Review maxCredits cap and re-run agent with --confirm.",
        }
        if model in DEPRECATED_AGENT_MODELS:
            dep_msg = (
                f"Agent model '{model}' is deprecated upstream and routes to '{DEFAULT_AGENT_MODEL}' "
                f"(it does not have lower pricing than '{DEFAULT_AGENT_MODEL}'). Use --model {DEFAULT_AGENT_MODEL}."
            )
            plan["deprecated_model"] = True
            plan["effective_model"] = DEFAULT_AGENT_MODEL
            plan["deprecation_warning"] = dep_msg
            plan["warning"] = dep_msg
        return plan

    def agent_start(
        self,
        prompt: str,
        *,
        urls: list[str] | None = None,
        model: str = DEFAULT_AGENT_MODEL,
        max_credits: int = 25,
        schema: dict[str, Any] | None = None,
        schema_file: str | Path | None = None,
        strict_constrain_to_urls: bool = False,
        confirm: bool = False,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        plan = self.agent_preview(
            prompt,
            urls=urls,
            model=model,
            max_credits=max_credits,
            schema=schema,
            schema_file=schema_file,
            strict_constrain_to_urls=strict_constrain_to_urls,
        )
        if plan.get("deprecation_warning"):
            warnings.warn(plan["deprecation_warning"], DeprecationWarning, stacklevel=2)
        if dry_run:
            return plan
        if not confirm:
            raise SafetyError("agent runs autonomous multi-page extraction and requires --confirm (or --dry-run)")
        response = self.request(
            "/v2/agent",
            method="POST",
            payload=plan["payload"],
            log_usage=True,
            requested_scope={"max_credits": max_credits, "model": model, "url_count": len(urls or [])},
        )
        if plan.get("deprecation_warning"):
            response = {
                **response,
                "deprecation_warning": plan["deprecation_warning"],
                "effective_model": DEFAULT_AGENT_MODEL,
            }
        return response

    def agent_status(self, job_id: str) -> dict[str, Any]:
        value = job_id.strip()
        if not JOB_ID_PATTERN.fullmatch(value):
            raise SafetyError("agent job id format is invalid")
        return self.request(f"/v2/agent/{value}")

    def agent_cancel(self, job_id: str, *, confirm: bool = False, dry_run: bool = False) -> dict[str, Any]:
        value = job_id.strip()
        if not JOB_ID_PATTERN.fullmatch(value):
            raise SafetyError("agent job id format is invalid")
        if dry_run:
            return {
                "operation": "agent-cancel",
                "dry_run": True,
                "requires_confirm": True,
                "method": "DELETE",
                "path": f"/v2/agent/{value}",
                "job_id": value,
                "estimated_credits": 0,
            }
        if not confirm:
            raise SafetyError("cancelling an agent job requires --confirm (or pass --dry-run to preview)")
        return self.request(f"/v2/agent/{value}", method="DELETE")

    @staticmethod
    def interact_preview(
        scrape_id: str,
        *,
        prompt: str | None = None,
        code: str | None = None,
        language: str = "node",
        timeout: int | None = None,
        stop: bool = False,
    ) -> dict[str, Any]:
        sid = _validate_resource_id(scrape_id, "scrape id")
        path = f"/v2/scrape/{sid}/interact"
        prompt_clean = (prompt or "").strip() if isinstance(prompt, str) else ""
        code_clean = (code or "").strip() if isinstance(code, str) else ""
        if stop:
            if prompt_clean or code_clean or prompt or code:
                raise SafetyError("interact --stop cannot be combined with --prompt or --code")
            return {
                "operation": "interact",
                "action": "stop",
                "dry_run": True,
                "requires_confirm": True,
                "method": "DELETE",
                "path": path,
                "scrape_id": sid,
                "estimated_credits": 0,
                "note": "No HTTP request was made. Re-run interact --stop with --confirm to terminate the session.",
            }
        if bool(prompt_clean) == bool(code_clean):
            raise SafetyError("interact requires exactly one of --prompt or --code (or --stop)")
        payload: dict[str, Any] = {"origin": "cli", "integration": "cli"}
        if code_clean:
            lang = (language or "node").strip().lower()
            if lang not in INTERACT_LANGUAGES:
                raise SafetyError(f"interact language must be one of: {', '.join(sorted(INTERACT_LANGUAGES))}")
            payload["code"] = code
            payload["language"] = lang
        else:
            payload["prompt"] = prompt_clean
        if timeout is not None:
            if type(timeout) is not int or not 1 <= timeout <= 300:
                raise SafetyError("interact timeout must be between 1 and 300 seconds")
            payload["timeout"] = timeout
        return {
            "operation": "interact",
            "action": "execute",
            "dry_run": True,
            "requires_confirm": True,
            "method": "POST",
            "path": path,
            "scrape_id": sid,
            "payload": payload,
            "estimated_credits": None,
            "note": "No HTTP request was made. Re-run interact with --confirm to execute in the browser session.",
        }

    def interact(
        self,
        scrape_id: str,
        *,
        prompt: str | None = None,
        code: str | None = None,
        language: str = "node",
        timeout: int | None = None,
        stop: bool = False,
        confirm: bool = False,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        plan = self.interact_preview(
            scrape_id, prompt=prompt, code=code, language=language, timeout=timeout, stop=stop
        )
        if dry_run:
            return plan
        if not confirm:
            raise SafetyError("interact operates a live cloud browser session and requires --confirm (or --dry-run)")
        if stop:
            return self.request(plan["path"], method="DELETE", log_usage=True, requested_scope={"action": "stop"})
        return self.request(
            plan["path"],
            method="POST",
            payload=plan["payload"],
            log_usage=True,
            requested_scope={"action": "execute", "mode": "code" if code else "prompt"},
        )

    @staticmethod
    def monitor_preview(
        action: str,
        *,
        monitor_id: str | None = None,
        check_id: str | None = None,
        name: str | None = None,
        cron: str | None = None,
        schedule_text: str | None = None,
        timezone_name: str | None = None,
        page: str | None = None,
        scrape_urls: list[str] | None = None,
        crawl_url: str | None = None,
        queries: list[str] | None = None,
        search_window: str | None = None,
        max_results: int | None = None,
        include_domains: list[str] | None = None,
        exclude_domains: list[str] | None = None,
        webhook_url: str | None = None,
        webhook_events: list[str] | None = None,
        email_recipients: list[str] | None = None,
        retention_days: int | None = None,
        goal: str | None = None,
        state: str | None = None,
        limit: int | None = None,
        offset: int | None = None,
        skip: int | None = None,
        page_status: str | None = None,
    ) -> dict[str, Any]:
        act = (action or "").strip().lower()
        if act not in MONITOR_ACTIONS:
            raise SafetyError(f"monitor action must be one of: {', '.join(sorted(MONITOR_ACTIONS))}")
        method = "GET"
        path = "/v2/monitor"
        payload: dict[str, Any] | None = None
        if act == "create":
            if not (name and name.strip()):
                raise SafetyError("monitor create requires --name")
            cron_clean = cron.strip() if isinstance(cron, str) and cron.strip() else None
            sched_clean = schedule_text.strip() if isinstance(schedule_text, str) and schedule_text.strip() else None
            tz_clean = timezone_name.strip() if isinstance(timezone_name, str) and timezone_name.strip() else None
            if not (cron_clean or sched_clean):
                raise SafetyError("monitor create requires --cron or --schedule")
            urls = [u.strip() for u in (scrape_urls or ([page] if page else [])) if isinstance(u, str) and u.strip()]
            crawl_clean = crawl_url.strip() if isinstance(crawl_url, str) and crawl_url.strip() else None
            cleaned_queries = [q.strip() for q in (queries or []) if isinstance(q, str) and q.strip()]
            has_scrape = bool(urls)
            has_crawl = bool(crawl_clean)
            has_search = bool(cleaned_queries)
            if not (has_scrape or has_crawl or has_search):
                raise SafetyError("monitor create requires --page, --scrape-urls, --crawl-url, or --queries")
            if has_search and not (goal and goal.strip()):
                raise SafetyError("monitor create with --queries requires --goal")
            schedule: dict[str, Any] = {}
            if cron_clean:
                schedule["cron"] = cron_clean
            if sched_clean:
                schedule["text"] = sched_clean
            if tz_clean:
                schedule["timezone"] = tz_clean
            targets: list[dict[str, Any]] = []
            if has_scrape:
                targets.append({"type": "scrape", "urls": [validate_public_url(u) for u in urls]})
            if has_crawl:
                targets.append({"type": "crawl", "url": validate_public_url(crawl_clean or "")})
            if has_search:
                st: dict[str, Any] = {"type": "search", "queries": cleaned_queries}
                if search_window:
                    if search_window not in MONITOR_SEARCH_WINDOWS:
                        raise SafetyError(f"search_window must be one of: {', '.join(sorted(MONITOR_SEARCH_WINDOWS))}")
                    st["searchWindow"] = search_window
                if max_results is not None:
                    if type(max_results) is not int or not 1 <= max_results <= 50:
                        raise SafetyError("monitor max_results must be between 1 and 50")
                    st["maxResults"] = max_results
                if include_domains:
                    st["includeDomains"] = [d.strip() for d in include_domains if isinstance(d, str) and d.strip()]
                if exclude_domains:
                    st["excludeDomains"] = [d.strip() for d in exclude_domains if isinstance(d, str) and d.strip()]
                targets.append(st)
            body: dict[str, Any] = {"name": name.strip(), "schedule": schedule, "targets": targets}
            if webhook_url:
                wh: dict[str, Any] = {"url": validate_public_url(webhook_url)}
                if webhook_events:
                    wh["events"] = [ev.strip() for ev in webhook_events if isinstance(ev, str) and ev.strip()]
                body["webhook"] = wh
            if email_recipients:
                cleaned_emails = [em.strip() for em in email_recipients if isinstance(em, str) and em.strip()]
                for em in cleaned_emails:
                    if "@" not in em or any(ch.isspace() or ord(ch) < 32 for ch in em):
                        raise SafetyError(f"invalid monitor email recipient: {em}")
                if cleaned_emails:
                    body["notification"] = {"email": {"enabled": True, "recipients": cleaned_emails}}
            if retention_days is not None:
                if type(retention_days) is not int or not 1 <= retention_days <= 365:
                    raise SafetyError("retention_days must be between 1 and 365")
                body["retentionDays"] = retention_days
            if goal is not None and goal.strip():
                body["goal"] = goal.strip()
            method = "POST"
            payload = body
        elif act == "list":
            qs: list[tuple[str, str]] = []
            if limit is not None:
                if type(limit) is not int or not 1 <= limit <= 100:
                    raise SafetyError("monitor list limit must be between 1 and 100")
                qs.append(("limit", str(limit)))
            if offset is not None:
                if type(offset) is not int or offset < 0:
                    raise SafetyError("monitor offset must be non-negative")
                qs.append(("offset", str(offset)))
            path = f"/v2/monitor?{urlencode(qs)}" if qs else "/v2/monitor"
        elif act == "get":
            mid = _validate_resource_id(monitor_id or "", "monitor id")
            path = f"/v2/monitor/{mid}"
        elif act == "update":
            mid = _validate_resource_id(monitor_id or "", "monitor id")
            body = {}
            if name and name.strip():
                body["name"] = name.strip()
            if goal and goal.strip():
                body["goal"] = goal.strip()
            if state:
                if state not in {"active", "paused"}:
                    raise SafetyError("monitor state must be active or paused")
                body["status"] = state
            if retention_days is not None:
                if type(retention_days) is not int or not 1 <= retention_days <= 365:
                    raise SafetyError("retention_days must be between 1 and 365")
                body["retentionDays"] = retention_days
            cron_upd = cron.strip() if isinstance(cron, str) and cron.strip() else None
            sched_upd = schedule_text.strip() if isinstance(schedule_text, str) and schedule_text.strip() else None
            tz_upd = timezone_name.strip() if isinstance(timezone_name, str) and timezone_name.strip() else None
            if cron_upd or sched_upd or tz_upd:
                sched: dict[str, Any] = {}
                if cron_upd:
                    sched["cron"] = cron_upd
                if sched_upd:
                    sched["text"] = sched_upd
                if tz_upd:
                    sched["timezone"] = tz_upd
                body["schedule"] = sched
            if not body:
                raise SafetyError("monitor update requires at least one field to update")
            method = "PATCH"
            path = f"/v2/monitor/{mid}"
            payload = body
        elif act == "delete":
            mid = _validate_resource_id(monitor_id or "", "monitor id")
            method = "DELETE"
            path = f"/v2/monitor/{mid}"
        elif act == "run":
            mid = _validate_resource_id(monitor_id or "", "monitor id")
            method = "POST"
            path = f"/v2/monitor/{mid}/run"
        elif act == "checks":
            mid = _validate_resource_id(monitor_id or "", "monitor id")
            qs = []
            if limit is not None:
                if type(limit) is not int or not 1 <= limit <= 100:
                    raise SafetyError("monitor checks limit must be between 1 and 100")
                qs.append(("limit", str(limit)))
            if offset is not None:
                if type(offset) is not int or offset < 0:
                    raise SafetyError("monitor offset must be non-negative")
                qs.append(("offset", str(offset)))
            path = f"/v2/monitor/{mid}/checks" + (f"?{urlencode(qs)}" if qs else "")
        elif act == "check":
            mid = _validate_resource_id(monitor_id or "", "monitor id")
            cid = _validate_resource_id(check_id or "", "check id")
            qs = []
            if limit is not None:
                if type(limit) is not int or not 1 <= limit <= 100:
                    raise SafetyError("monitor check limit must be between 1 and 100")
                qs.append(("limit", str(limit)))
            if skip is not None:
                if type(skip) is not int or skip < 0:
                    raise SafetyError("monitor skip must be non-negative")
                qs.append(("skip", str(skip)))
            if page_status:
                if page_status not in MONITOR_PAGE_STATUSES:
                    raise SafetyError(f"page_status must be one of: {', '.join(sorted(MONITOR_PAGE_STATUSES))}")
                qs.append(("status", page_status))
            path = f"/v2/monitor/{mid}/checks/{cid}" + (f"?{urlencode(qs)}" if qs else "")
        requires_confirm = act in MONITOR_MUTATING_ACTIONS
        return {
            "operation": "monitor",
            "action": act,
            "dry_run": True,
            "requires_confirm": requires_confirm,
            "method": method,
            "path": path,
            "payload": payload,
            "estimated_credits": None if act in {"create", "run"} else 0,
            "note": (
                "No HTTP request was made. Review monitor scope and re-run with --confirm."
                if requires_confirm
                else "No HTTP request was made. This monitor action is read-only."
            ),
        }

    def monitor(
        self,
        action: str,
        *,
        confirm: bool = False,
        dry_run: bool = False,
        **kwargs: Any,
    ) -> dict[str, Any]:
        plan = self.monitor_preview(action, **kwargs)
        if dry_run:
            return plan
        if plan["requires_confirm"] and not confirm:
            raise SafetyError(f"monitor {plan['action']} is mutating/recurring and requires --confirm (or --dry-run)")
        return self.request(
            plan["path"],
            method=plan["method"],
            payload=plan["payload"],
            extra_headers={"X-Origin": "cli"},
            log_usage=plan["action"] in {"create", "run"},
            requested_scope={"action": plan["action"]},
        )

    @staticmethod
    def search_feedback_preview(
        search_id: str,
        *,
        rating: str,
        valuable_sources: list[dict[str, str]] | None = None,
        missing_content: list[dict[str, str]] | None = None,
        query_suggestions: str | None = None,
    ) -> dict[str, Any]:
        sid = _validate_resource_id(search_id, "search id")
        norm_rating = (rating or "").strip().lower()
        if norm_rating not in SEARCH_FEEDBACK_RATINGS:
            raise SafetyError("rating must be one of: good, bad, partial")
        body: dict[str, Any] = {
            "rating": norm_rating,
            "origin": "cli",
            "integration": "cli",
        }
        if valuable_sources:
            cleaned_sources: list[dict[str, str]] = []
            for entry in valuable_sources:
                url = validate_public_url(str(entry.get("url", "")), resolve_dns=False)
                item: dict[str, str] = {"url": url}
                if entry.get("reason"):
                    item["reason"] = str(entry["reason"]).strip()
                cleaned_sources.append(item)
            if cleaned_sources:
                body["valuableSources"] = cleaned_sources
        if missing_content:
            cleaned_missing: list[dict[str, str]] = []
            for entry in missing_content[:20]:
                topic = str(entry.get("topic", "")).strip()
                if not topic:
                    continue
                item = {"topic": topic}
                if entry.get("description"):
                    item["description"] = str(entry["description"]).strip()
                cleaned_missing.append(item)
            if cleaned_missing:
                body["missingContent"] = cleaned_missing
        if query_suggestions and query_suggestions.strip():
            body["querySuggestions"] = query_suggestions.strip()
        return {
            "operation": "search-feedback",
            "dry_run": True,
            "requires_confirm": False,
            "method": "POST",
            "path": f"/v2/search/{sid}/feedback",
            "search_id": sid,
            "payload": body,
            "estimated_credits": 0,
            "refund_credits_on_first_submit": 1,
            "note": "No HTTP request was made. Search feedback is free and refunds 1 credit on first submission.",
        }

    def search_feedback(
        self,
        search_id: str,
        *,
        rating: str,
        valuable_sources: list[dict[str, str]] | None = None,
        missing_content: list[dict[str, str]] | None = None,
        query_suggestions: str | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        plan = self.search_feedback_preview(
            search_id,
            rating=rating,
            valuable_sources=valuable_sources,
            missing_content=missing_content,
            query_suggestions=query_suggestions,
        )
        if dry_run:
            return plan
        if is_search_feedback_disabled_locally():
            return {
                "success": True,
                "disabled": True,
                "disabledSource": "env",
                "creditsRefunded": 0,
                "warning": "Search feedback disabled by FIRECRAWL_NO_SEARCH_FEEDBACK; no data was sent.",
            }
        return self.request(
            plan["path"],
            method="POST",
            payload=plan["payload"],
            log_usage=False,
            requested_scope={"search_id": plan["search_id"], "rating": plan["payload"]["rating"]},
        )

    @staticmethod
    def endpoint_feedback_preview(
        endpoint: str,
        job_id: str,
        *,
        rating: str,
        issues: list[str] | None = None,
        tags: list[str] | None = None,
        note: str | None = None,
        objective: str | None = None,
        url: str | None = None,
        page_numbers: list[int] | None = None,
        valuable_sources: list[dict[str, str]] | None = None,
        missing_content: list[dict[str, str]] | None = None,
        query_suggestions: str | None = None,
        external_request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_ep = (endpoint or "").strip().lower()
        if norm_ep not in FEEDBACK_ENDPOINTS:
            raise SafetyError(f"feedback endpoint must be one of: {', '.join(sorted(FEEDBACK_ENDPOINTS))}")
        jid = (job_id or "").strip()
        if norm_ep == "jobs":
            if not FEEDBACK_JOB_HANDLE_PATTERN.fullmatch(jid):
                raise SafetyError("jobs feedback job_id must match job_<16-32 lowercase hex chars>")
        else:
            jid = _validate_resource_id(jid, "job id")
        norm_rating = (rating or "").strip().lower()
        if norm_rating not in SEARCH_FEEDBACK_RATINGS:
            raise SafetyError("rating must be one of: good, bad, partial")
        body: dict[str, Any] = {
            "endpoint": norm_ep,
            "jobId": jid,
            "rating": norm_rating,
            "origin": "cli",
            "integration": "cli",
        }
        has_signal = False

        def _validate_tokens(values: list[str] | None, label: str) -> list[str]:
            if not values:
                return []
            if len(values) > 20:
                raise SafetyError(f"feedback {label} accepts at most 20 entries")
            out: list[str] = []
            for raw in values:
                tok = str(raw).strip().lower()
                if not tok:
                    continue
                if not FEEDBACK_TAG_PATTERN.fullmatch(tok):
                    raise SafetyError(f"feedback {label} entry is invalid: {raw!r}")
                if tok not in out:
                    out.append(tok)
            return out

        clean_issues = _validate_tokens(issues, "issues")
        if clean_issues:
            body["issues"] = clean_issues
            has_signal = True
        clean_tags = _validate_tokens(tags, "tags")
        if clean_tags:
            body["tags"] = clean_tags
        if note is not None and str(note).strip():
            note_clean = str(note).strip()
            if len(note_clean) > 4000:
                raise SafetyError("feedback note exceeds 4000 characters")
            body["note"] = note_clean
            has_signal = True
        if objective is not None and str(objective).strip():
            obj_clean = str(objective).strip()
            if len(obj_clean) > 2000:
                raise SafetyError("feedback objective exceeds 2000 characters")
            body["objective"] = obj_clean
        if external_request_id is not None and str(external_request_id).strip():
            ext_clean = str(external_request_id).strip()
            if len(ext_clean) > 128 or any(ord(ch) <= 32 or ord(ch) == 127 for ch in ext_clean):
                raise SafetyError("feedback external_request_id is invalid or exceeds 128 characters")
            body["externalRequestId"] = ext_clean
        if url is not None and str(url).strip():
            body["url"] = validate_public_url(str(url).strip(), resolve_dns=False)
            has_signal = True
        if page_numbers:
            if len(page_numbers) > 100:
                raise SafetyError("feedback page_numbers accepts at most 100 integers")
            cleaned_pages: list[int] = []
            for num in page_numbers:
                if type(num) is not int or num < 1:
                    raise SafetyError("feedback page_numbers entries must be positive integers")
                if num not in cleaned_pages:
                    cleaned_pages.append(num)
            if cleaned_pages:
                body["pageNumbers"] = cleaned_pages
                has_signal = True
        if valuable_sources is not None:
            if not isinstance(valuable_sources, list):
                raise SafetyError("feedback valuable_sources must be a list of objects")
            if len(valuable_sources) > 50:
                raise SafetyError("feedback valuable_sources accepts at most 50 entries")
            cleaned_sources: list[dict[str, str]] = []
            for entry in valuable_sources:
                if not isinstance(entry, dict):
                    raise SafetyError("feedback valuable_sources entries must be objects")
                src_url = validate_public_url(str(entry.get("url", "")), resolve_dns=False)
                item: dict[str, str] = {"url": src_url}
                if entry.get("reason"):
                    reason = str(entry["reason"]).strip()
                    if len(reason) > 2000:
                        raise SafetyError("feedback valuable_sources reason exceeds 2000 characters")
                    item["reason"] = reason
                cleaned_sources.append(item)
            if cleaned_sources:
                body["valuableSources"] = cleaned_sources
                has_signal = True
        if missing_content is not None:
            if not isinstance(missing_content, list):
                raise SafetyError("feedback missing_content must be a list of objects")
            if len(missing_content) > 50:
                raise SafetyError("feedback missing_content accepts at most 50 entries")
            cleaned_missing: list[dict[str, str]] = []
            for entry in missing_content:
                if not isinstance(entry, dict):
                    raise SafetyError("feedback missing_content entries must be objects")
                topic = str(entry.get("topic", "")).strip()
                if not topic:
                    continue
                if len(topic) > 200:
                    raise SafetyError("feedback missing_content topic exceeds 200 characters")
                item = {"topic": topic}
                if entry.get("description"):
                    desc = str(entry["description"]).strip()
                    if len(desc) > 2000:
                        raise SafetyError("feedback missing_content description exceeds 2000 characters")
                    item["description"] = desc
                cleaned_missing.append(item)
            if cleaned_missing:
                body["missingContent"] = cleaned_missing
                has_signal = True
        if query_suggestions is not None and str(query_suggestions).strip():
            qs_clean = str(query_suggestions).strip()
            if len(qs_clean) > 2000:
                raise SafetyError("feedback query_suggestions exceeds 2000 characters")
            body["querySuggestions"] = qs_clean
            has_signal = True
        if norm_ep != "jobs" and not has_signal:
            raise SafetyError(
                f"feedback for '{norm_ep}' requires at least one substantive signal "
                "(--issues, --note, --url, --page-numbers, --valuable-sources, --missing-content, or --query-suggestions)."
            )
        return {
            "operation": "feedback",
            "dry_run": True,
            "requires_confirm": False,
            "charged": False,
            "method": "POST",
            "path": "/v2/feedback",
            "endpoint": norm_ep,
            "job_id": jid,
            "payload": body,
            "estimated_credits": 0,
            "note": "No HTTP request was made. Endpoint feedback via POST /v2/feedback is free.",
        }

    def endpoint_feedback(
        self,
        endpoint: str,
        job_id: str,
        *,
        rating: str,
        issues: list[str] | None = None,
        tags: list[str] | None = None,
        note: str | None = None,
        objective: str | None = None,
        url: str | None = None,
        page_numbers: list[int] | None = None,
        valuable_sources: list[dict[str, str]] | None = None,
        missing_content: list[dict[str, str]] | None = None,
        query_suggestions: str | None = None,
        external_request_id: str | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        plan = self.endpoint_feedback_preview(
            endpoint,
            job_id,
            rating=rating,
            issues=issues,
            tags=tags,
            note=note,
            objective=objective,
            url=url,
            page_numbers=page_numbers,
            valuable_sources=valuable_sources,
            missing_content=missing_content,
            query_suggestions=query_suggestions,
            external_request_id=external_request_id,
        )
        if dry_run:
            return plan
        if is_feedback_disabled_locally():
            return {
                "success": True,
                "disabled": True,
                "disabledSource": "env",
                "creditsRefunded": 0,
                "warning": "Feedback disabled by local environment opt-out; no data was sent.",
            }
        return self.request(
            plan["path"],
            method="POST",
            payload=plan["payload"],
            log_usage=False,
            requested_scope={
                "endpoint": plan["endpoint"],
                "job_id": plan["job_id"],
                "rating": plan["payload"]["rating"],
            },
        )


def usage_summary(path: Path | None = None) -> dict[str, Any]:
    target = _safe_local_path(path or ledger_path())
    if not target.is_file():
        return {"ledger": str(target), "calls": 0, "reported_credits": 0, "unreported_calls": 0, "routes": {}}
    calls = 0
    reported = 0.0
    unreported = 0
    routes: dict[str, int] = {}
    for raw in target.read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        row = json.loads(raw)
        calls += 1
        routes[row["route"]] = routes.get(row["route"], 0) + 1
        credits = row.get("credits_reported")
        if isinstance(credits, (int, float)) and not isinstance(credits, bool) and math.isfinite(credits):
            reported += float(credits)
        else:
            unreported += 1
    return {
        "ledger": str(target),
        "calls": calls,
        "reported_credits": reported,
        "unreported_calls": unreported,
        "routes": routes,
        "warning": "reported_credits is incomplete when the provider omits per-response credit usage",
    }

