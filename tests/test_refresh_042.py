"""Hermetic tests for 0.4.2: developer exclusivity, ISO search dates, deterministic scrape formats, activity, feedback, vendor blocklist."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import warnings
from pathlib import Path

import pytest

from legends_firecrawl import cli, client

ROOT = Path(__file__).resolve().parents[1]


class FakeResp:
    def __init__(self, payload: dict):
        self._data = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, _n: int = -1) -> bytes:
        return self._data


def capture_requests(monkeypatch: pytest.MonkeyPatch, payload: dict | None = None) -> list:
    seen: list = []

    def fake_urlopen(request, timeout=90):
        seen.append(request)
        return FakeResp(payload or {"success": True, "data": {"web": []}, "creditsUsed": 2})

    monkeypatch.setattr(client, "urlopen", fake_urlopen)
    return seen


def runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **kw) -> client.FirecrawlClient:
    monkeypatch.setenv("LEGENDS_FIRECRAWL_LEDGER", str(tmp_path / "ledger.jsonl"))
    monkeypatch.delenv("FIRECRAWL_API_URL", raising=False)
    return client.FirecrawlClient(client.Credentials("fc-test-key", "test"), consumer="test", **kw)


def body(request) -> dict:
    return json.loads(request.data.decode("utf-8"))


def run_cli(*args: str, env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "python")
    env.pop("FIRECRAWL_API_KEY", None)
    env["FIRECRAWL_DISABLE_USER_ENV"] = "1"
    env.update(env_extra or {})
    return subprocess.run(
        [sys.executable, "-m", "legends_firecrawl.cli", *args],
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


# --- 1. developer category exclusivity ------------------------------------


@pytest.mark.parametrize(
    "cats",
    [
        ["developer", "pdf"],
        ["developer", "research"],
        ["developer", "gov"],
        ["gov", "developer"],
    ],
)
def test_search_developer_category_cannot_combine(cats):
    with pytest.raises(client.SafetyError, match="cannot be combined"):
        client.normalize_search_filters(categories=cats)


def test_search_github_rewrite_combined_with_pdf_is_rejected():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        with pytest.raises(client.SafetyError, match="developer"):
            client.normalize_search_filters(categories=["github", "pdf"])
    assert any(issubclass(w.category, DeprecationWarning) for w in caught)


def test_search_developer_alone_passes():
    assert client.normalize_search_filters(categories=["developer"]) == {"categories": ["developer"]}


# --- 2. ISO search dates & sources ----------------------------------------


def test_search_iso_date_range_and_sources_payload(monkeypatch, tmp_path):
    seen = capture_requests(monkeypatch)
    runtime(tmp_path, monkeypatch).search(
        "llm inference benchmarks",
        date_from="2026-01-01",
        date_to="2026-12-26",
        sources=["web", "papers"],
    )
    sent = body(seen[0])
    assert sent["date"] == {"from": "2026-01-01", "to": "2026-12-26"}
    assert sent["sources"] == ["web", "papers"]
    assert "tbs" not in sent
    assert "lane" not in sent
    assert "enrichment" not in sent
    row = json.loads((tmp_path / "ledger.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert row["requested_scope"]["sources"] == ["web", "papers"]
    assert row["requested_scope"]["filters"]["date"] == {"from": "2026-01-01", "to": "2026-12-26"}


def test_search_iso_date_single_bound_and_equal_bounds():
    assert client.normalize_search_filters(date_from="2026-06-01") == {"date": {"from": "2026-06-01"}}
    assert client.normalize_search_filters(date_to="2026-06-30") == {"date": {"to": "2026-06-30"}}
    assert client.normalize_search_filters(date_from="2026-06-15", date_to="2026-06-15") == {
        "date": {"from": "2026-06-15", "to": "2026-06-15"}
    }


def test_search_iso_date_validation_and_tbs_exclusivity():
    with pytest.raises(client.SafetyError, match="mutually exclusive"):
        client.normalize_search_filters(tbs="qdr:w", date_from="2026-01-01")
    with pytest.raises(client.SafetyError, match="mutually exclusive"):
        client.normalize_search_filters(tbs="qdr:w", date_to="2026-12-01")
    with pytest.raises(client.SafetyError, match="on or before"):
        client.normalize_search_filters(date_from="2026-12-31", date_to="2026-01-01")
    for bad in ("2026-02-30", "01/01/2026", "2026-1-1", "not-a-date", 20260101):
        with pytest.raises(client.SafetyError):
            client.normalize_search_filters(date_from=bad)  # type: ignore[arg-type]


def test_search_sources_rejects_unapproved(monkeypatch, tmp_path):
    instance = runtime(tmp_path, monkeypatch)
    monkeypatch.setattr(instance, "request", lambda *a, **k: pytest.fail("HTTP must not run"))
    for bad_sources in (["alexandria"], ["invalid"], [""]):
        with pytest.raises(client.SafetyError, match="sources"):
            instance.search("test", sources=bad_sources)


def test_cli_search_iso_dates_and_sources_reach_client(monkeypatch, tmp_path):
    monkeypatch.setenv("LEGENDS_FIRECRAWL_CAPTURE_ROOT", str(tmp_path))
    seen = {}

    class Stub:
        def __init__(self, **kw):
            pass

        def search(self, query, **kw):
            seen["query"] = query
            seen["kw"] = kw
            return {"success": True, "data": {"web": [], "papers": []}}

    monkeypatch.setattr(cli, "FirecrawlClient", Stub)
    code = cli.main([
        "search", "transformers", "--from", "2025-01-01", "--to", "2026-01-01",
        "--sources", "web,papers", "--no-save",
    ])
    assert code == 0
    assert seen["kw"]["date_from"] == "2025-01-01"
    assert seen["kw"]["date_to"] == "2026-01-01"
    assert seen["kw"]["sources"] == ["web", "papers"]


# --- 3. deterministic /v2/scrape formats ----------------------------------


def test_scrape_emails_phone_numbers_and_typed_formats(monkeypatch, tmp_path):
    seen = capture_requests(monkeypatch, {"success": True, "data": {"markdown": "# Hi", "emails": ["a@example.com"]}})
    monkeypatch.setattr(client, "validate_public_url", lambda v, **kw: v)
    rules = {
        "title": "h1",
        "items": {
            "selector": ".card",
            "type": "list",
            "output": {"name": "h2", "href": "a@href"},
        },
    }
    runtime(tmp_path, monkeypatch).scrape(
        "https://example.com",
        formats=["markdown", "links", "emails", "phoneNumbers"],
        links_include_text=True,
        parse_rules=rules,
        network_urls=["https://api.example.com/v1/*", "*://cdn.example.com/data.json"],
        markdown_source_preference=["markdown-direct", "html-conversion"],
    )
    sent = body(seen[0])
    assert sent["formats"] == [
        {"type": "markdown", "sourcePreference": ["markdown-direct", "html-conversion"]},
        {"type": "links", "includeText": True},
        "emails",
        "phoneNumbers",
        {"type": "parse", "rules": rules},
        {"type": "network", "urls": ["https://api.example.com/v1/*", "*://cdn.example.com/data.json"]},
    ]
    row = json.loads((tmp_path / "ledger.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert row["requested_scope"]["formats"] == ["markdown", "links", "emails", "phoneNumbers", "parse", "network"]
    assert "api.example.com" not in json.dumps(row)
    assert ".card" not in json.dumps(row)


def test_scrape_parse_rules_validation_and_file_symlink_refusal(tmp_path):
    rules_file = tmp_path / "rules.json"
    rules_file.write_text(json.dumps({"heading": "h1", "price": ".price"}), encoding="utf-8")
    loaded = client.normalize_scrape_formats(["markdown"], parse_rules_file=rules_file)
    assert loaded == ["markdown", {"type": "parse", "rules": {"heading": "h1", "price": ".price"}}]

    with pytest.raises(client.SafetyError, match="mutually exclusive"):
        client.normalize_scrape_formats(parse_rules={"a": "h1"}, parse_rules_file=rules_file)

    link_file = tmp_path / "rules_link.json"
    try:
        link_file.symlink_to(rules_file)
    except OSError:
        pass
    else:
        with pytest.raises(client.SafetyError, match="symlink"):
            client.normalize_scrape_formats(parse_rules_file=link_file)

    # Nesting depth > 5 refused.
    deep: dict = {"leaf": "span"}
    for _ in range(5):
        deep = {"wrap": {"selector": "div", "output": deep}}
    with pytest.raises(client.SafetyError, match="nesting depth"):
        client.normalize_scrape_formats(parse_rules=deep)

    # > 100 fields refused.
    too_many = {f"f{i}": "p" for i in range(client.MAX_PARSE_RULES_FIELDS + 1)}
    with pytest.raises(client.SafetyError, match="100"):
        client.normalize_scrape_formats(parse_rules=too_many)

    # Unsupported rule keys / empty rules refused.
    with pytest.raises(client.SafetyError):
        client.normalize_scrape_formats(parse_rules={})
    with pytest.raises(client.SafetyError, match="unsupported keys"):
        client.normalize_scrape_formats(parse_rules={"a": {"selector": "h1", "evil": True}})


@pytest.mark.parametrize(
    "bad_urls",
    [
        [],
        [f"https://example.com/{i}" for i in range(11)],
        ["ftp://example.com/*"],
        ["https://example.com/a b"],
        ["http://127.0.0.1/admin/*"],
        ["http://localhost:3000/*"],
        ["http://169.254.169.254/latest/*"],
        ["http://10.0.0.1/*"],
        ["http://[::1]:8080/*"],
        ["https://user:pass@example.com/*"],
    ],
)
def test_scrape_network_urls_guards(bad_urls):
    with pytest.raises(client.SafetyError):
        client.normalize_scrape_formats(network_urls=bad_urls)


def test_scrape_markdown_source_preference_guards():
    assert client.normalize_scrape_formats(markdown_source_preference=["markdown-direct"]) == [
        {"type": "markdown", "sourcePreference": ["markdown-direct"]}
    ]
    with pytest.raises(client.SafetyError, match="duplicate"):
        client.normalize_scrape_formats(markdown_source_preference=["markdown-direct", "markdown-direct"])
    with pytest.raises(client.SafetyError, match="sourcePreference"):
        client.normalize_scrape_formats(markdown_source_preference=["invalid"])


def test_cli_scrape_deterministic_flags_reach_client(monkeypatch, tmp_path):
    monkeypatch.setenv("LEGENDS_FIRECRAWL_CAPTURE_ROOT", str(tmp_path))
    seen = {}

    class Stub:
        def __init__(self, **kw):
            pass

        def scrape(self, url, **kw):
            seen["url"] = url
            seen["kw"] = kw
            return {"success": True, "data": {"markdown": "# OK"}}

    monkeypatch.setattr(cli, "FirecrawlClient", Stub)
    code = cli.main([
        "scrape", "https://example.com",
        "--formats", "markdown,emails,phoneNumbers",
        "--links-include-text",
        "--parse-rules", '{"title":"h1"}',
        "--network-urls", "https://api.example.com/*",
        "--markdown-source-preference", "markdown-direct,html-conversion",
        "--no-save",
    ])
    assert code == 0
    assert seen["kw"]["formats"] == ["markdown", "emails", "phoneNumbers"]
    assert seen["kw"]["links_include_text"] is True
    assert seen["kw"]["parse_rules"] == {"title": "h1"}
    assert seen["kw"]["network_urls"] == ["https://api.example.com/*"]
    assert seen["kw"]["markdown_source_preference"] == ["markdown-direct", "html-conversion"]


def test_batch_scrape_accepts_emails_and_phone_numbers(monkeypatch):
    monkeypatch.setattr(client, "validate_public_url", lambda v, **kw: v)
    plan = client.FirecrawlClient.batch_scrape_preview(
        ["https://example.com/contact"], formats=["markdown", "emails", "phoneNumbers"]
    )
    assert plan["payload"]["formats"] == ["markdown", "emails", "phoneNumbers"]


# --- 4. free telemetry: activity & token-usage ----------------------------


def test_activity_dry_run_guards_and_mocked_http(monkeypatch, tmp_path, capsys):
    dry = run_cli("activity", "--endpoint", "scrape", "--limit", "25", "--cursor", "cur_abc123", "--dry-run")
    assert dry.returncode == 0, dry.stderr
    payload = json.loads(dry.stdout)
    assert payload["operation"] == "activity"
    assert payload["dry_run"] is True
    assert payload["charged"] is False
    assert payload["estimated_credits"] == 0
    assert payload["method"] == "GET"
    assert payload["path"] == "/v2/team/activity?endpoint=scrape&limit=25&cursor=cur_abc123"

    with pytest.raises(client.SafetyError, match="endpoint"):
        client.FirecrawlClient.team_activity_preview(endpoint="bogus")
    with pytest.raises(client.SafetyError, match="limit"):
        client.FirecrawlClient.team_activity_preview(limit=101)
    with pytest.raises(client.SafetyError, match="cursor"):
        client.FirecrawlClient.team_activity_preview(cursor="bad cursor\n")

    instance = runtime(tmp_path, monkeypatch)
    seen: list[tuple[str, str]] = []

    def fake_request(path: str, **kwargs):
        seen.append((kwargs.get("method", "GET"), path))
        return {"success": True, "data": [{"id": "job_1", "endpoint": "scrape"}]}

    monkeypatch.setattr(instance, "request", fake_request)
    res = instance.team_activity(endpoint="scrape", limit=10)
    assert seen == [("GET", "/v2/team/activity?endpoint=scrape&limit=10")]
    assert res["data"][0]["id"] == "job_1"

    # CLI dispatch with capture archival.
    monkeypatch.setenv("LEGENDS_FIRECRAWL_CAPTURE_ROOT", str(tmp_path))

    class FakeClient:
        def __init__(self, **kw):
            pass

        def team_activity(self, **kw):
            return {"success": True, "data": []}

    FakeClient.team_activity_preview = client.FirecrawlClient.team_activity_preview
    monkeypatch.setattr(cli, "FirecrawlClient", FakeClient)
    assert cli.main(["activity", "--endpoint", "search", "--limit", "5"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["success"] is True and "_capture" in out


def test_team_usage_token_views_dry_run_and_mocked_http(monkeypatch, tmp_path):
    dry_tok = run_cli("team-usage", "--view", "token-usage", "--dry-run")
    assert dry_tok.returncode == 0
    assert json.loads(dry_tok.stdout)["path"] == "/v2/team/token-usage"

    dry_tok_hist = run_cli("team-usage", "--view", "token-usage-historical", "--by-api-key", "--dry-run")
    assert dry_tok_hist.returncode == 0
    assert json.loads(dry_tok_hist.stdout)["path"] == "/v2/team/token-usage/historical?byApiKey=true"

    instance = runtime(tmp_path, monkeypatch)
    seen: list[str] = []
    monkeypatch.setattr(instance, "request", lambda path, **kw: (seen.append(path) or {"success": True}))
    instance.team_usage(view="token-usage")
    instance.team_usage(view="token-usage-historical", by_api_key=True)
    assert seen == ["/v2/team/token-usage", "/v2/team/token-usage/historical?byApiKey=true"]


# --- 5. unified POST /v2/feedback -----------------------------------------


def test_endpoint_feedback_dry_run_guards_opt_out_and_mocked_http(monkeypatch, tmp_path, capsys):
    dry = run_cli(
        "feedback",
        "scrape_123456",
        "--endpoint",
        "scrape",
        "--rating",
        "partial",
        "--issues",
        "missing_content,stale_data",
        "--note",
        "Footer table truncated",
        "--page-numbers",
        "1,3",
        "--dry-run",
    )
    assert dry.returncode == 0, dry.stderr
    plan = json.loads(dry.stdout)
    assert plan["operation"] == "feedback"
    assert plan["charged"] is False
    assert plan["method"] == "POST"
    assert plan["path"] == "/v2/feedback"
    assert plan["payload"]["endpoint"] == "scrape"
    assert plan["payload"]["jobId"] == "scrape_123456"
    assert plan["payload"]["issues"] == ["missing_content", "stale_data"]
    assert plan["payload"]["pageNumbers"] == [1, 3]

    # Non-jobs endpoints require at least one substantive signal.
    with pytest.raises(client.SafetyError, match="substantive signal"):
        client.FirecrawlClient.endpoint_feedback_preview("scrape", "scrape_123456", rating="bad")

    # Jobs endpoint allows rating alone with valid job_<16-32 hex> handle, rejects invalid handles.
    jobs_plan = client.FirecrawlClient.endpoint_feedback_preview(
        "jobs", "job_0123456789abcdef", rating="good"
    )
    assert jobs_plan["payload"]["endpoint"] == "jobs"
    with pytest.raises(client.SafetyError, match="job_"):
        client.FirecrawlClient.endpoint_feedback_preview("jobs", "bad-handle", rating="good")

    # Validation rejects private URLs, bad issue slugs, and invalid page numbers.
    with pytest.raises(client.SafetyError):
        client.FirecrawlClient.endpoint_feedback_preview(
            "scrape", "scrape_123456", rating="bad", url="http://127.0.0.1/secret"
        )
    with pytest.raises(client.SafetyError, match="issues"):
        client.FirecrawlClient.endpoint_feedback_preview(
            "scrape", "scrape_123456", rating="bad", issues=["bad slug!"]
        )

    # Local env opt-out blocks HTTP.
    instance = runtime(tmp_path, monkeypatch)
    monkeypatch.setenv("FIRECRAWL_NO_FEEDBACK", "1")
    monkeypatch.setattr(instance, "request", lambda *a, **k: pytest.fail("HTTP must not run when disabled"))
    disabled = instance.endpoint_feedback("jobs", "job_0123456789abcdef", rating="good")
    assert disabled["disabled"] is True

    # Mocked HTTP execution.
    monkeypatch.delenv("FIRECRAWL_NO_FEEDBACK")
    seen: list[tuple[str, str, dict]] = []
    monkeypatch.setattr(
        instance,
        "request",
        lambda path, **kw: (seen.append((kw.get("method", "GET"), path, kw.get("payload"))) or {"success": True}),
    )
    res = instance.endpoint_feedback("parse", "parse_123456", rating="good", note="Clean table extraction")
    assert res["success"] is True
    assert seen[0][0] == "POST" and seen[0][1] == "/v2/feedback"
    assert seen[0][2]["endpoint"] == "parse"


# --- 6. BLOCKED_VENDOR_COMMANDS hygiene & route/version sync --------------


@pytest.mark.parametrize(
    "blocked_argv",
    [
        ["vendor", "env"],
        ["vendor", "ENV", "--pull"],
        ["vendor", "terms", "provider-x"],
        ["vendor", "skills"],
        ["vendor", "skills-install"],
        ["vendor", "skills-native"],
        ["vendor", "view-config"],
        ["vendor", "--env=.env"],
    ],
)
def test_blocked_vendor_commands_042_never_probe_vendor(monkeypatch, capsys, blocked_argv):
    monkeypatch.setattr(
        cli,
        "_vendor_cli_version",
        lambda: (_ for _ in ()).throw(AssertionError("must reject before vendor probe")),
    )
    assert cli.main(blocked_argv) == 2
    assert "blocked" in json.loads(capsys.readouterr().out)["error"]


def test_042_routes_and_estimates():
    routes = client.load_routes()
    assert routes["version"] == "0.4.2"
    assert routes["vendor_cli_recommended"] == "1.32.0"
    assert len(routes["routes"]) == 24
    by_name = {r["name"]: r for r in routes["routes"]}
    assert by_name["activity"]["path"] == "/v2/team/activity"
    assert by_name["activity"]["charged"] is False
    assert by_name["feedback"]["path"] == "/v2/feedback"
    assert by_name["feedback"]["charged"] is False
    assert client.estimate("activity")["estimated_credits"] == 0
    assert client.estimate("feedback")["estimated_credits"] == 0
    assert client.route_for("logs")["name"] == "activity"
    assert client.route_for("endpoint-feedback")["name"] == "feedback"


@pytest.mark.parametrize(
    "bad_pattern",
    [
        "http://127.0.0.*/*",
        "http://169.254.*/*",
        "http://192.168.*/*",
        "http://localhost*/*",
        "*://*/*",
        "http://2130706433/*",
        "http://0x7f000001/*",
        "http://0177.0.0.1/*",
        "http://127.1/*",
        "http://localhost\uff0e/*",
        "https:///secret",
        "http://redis:6379/*",
        "http://[fe80::1%25eth0]/*",
        "http://[2001:db8::*]/api/*",
        "https://example.com:99999/*",
    ],
)
def test_scrape_network_urls_refuses_wildcard_and_obfuscated_local_hosts(bad_pattern):
    with pytest.raises(client.SafetyError):
        client.normalize_scrape_formats(network_urls=[bad_pattern])


def test_scrape_network_urls_allows_public_wildcards_and_public_ipv4():
    res = client.normalize_scrape_formats(
        network_urls=["https://*.example.com/v1/*", "https://93.184.216.34/api/*"]
    )
    assert res == [
        "markdown",
        {"type": "network", "urls": ["https://*.example.com/v1/*", "https://93.184.216.34/api/*"]},
    ]


def test_scrape_formats_rejects_duplicate_typed_objects():
    with pytest.raises(client.SafetyError, match="Duplicate scrape format"):
        client.normalize_scrape_formats(["markdown", {"type": "markdown", "includeLinks": True}])
    with pytest.raises(client.SafetyError, match="Duplicate scrape format"):
        client.normalize_scrape_formats(["links", {"type": "links", "includeText": True}])
    with pytest.raises(client.SafetyError, match="Duplicate scrape format"):
        client.normalize_scrape_formats(
            [{"type": "parse", "rules": {"a": "h1"}}, {"type": "parse", "rules": {"b": "h2"}}]
        )


def test_empty_cli_and_date_options_fail_closed(monkeypatch, tmp_path):
    with pytest.raises(client.SafetyError):
        cli._parse_inline_parse_rules("")
    with pytest.raises(client.SafetyError):
        cli._parse_page_numbers("")
    with pytest.raises(client.SafetyError):
        cli._parse_page_numbers(" , ")
    with pytest.raises(client.SafetyError):
        client.normalize_search_filters(date_from="")
    with pytest.raises(client.SafetyError):
        client.normalize_search_filters(date_to="   ")


def test_endpoint_feedback_validates_types_and_bounds(monkeypatch, tmp_path):
    instance = runtime(tmp_path, monkeypatch)
    with pytest.raises(client.SafetyError, match="objects"):
        instance.endpoint_feedback_preview("search", "s-1", rating="good", valuable_sources=["https://example.com"])  # type: ignore[list-item]
    with pytest.raises(client.SafetyError, match="objects"):
        instance.endpoint_feedback_preview("search", "s-1", rating="good", missing_content=["topic"])  # type: ignore[list-item]
    with pytest.raises(client.SafetyError, match="50"):
        instance.endpoint_feedback_preview(
            "search",
            "s-1",
            rating="good",
            valuable_sources=[{"url": f"https://example.com/{i}"} for i in range(51)],
        )
    with pytest.raises(client.SafetyError, match="2000"):
        instance.endpoint_feedback_preview(
            "search", "s-1", rating="good", query_suggestions="x" * 2001
        )

