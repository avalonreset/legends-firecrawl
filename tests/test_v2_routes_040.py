"""Hermetic tests for 0.4.0 OpenAPI v2 routes, deprecations, and CLI version floor."""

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


def runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> client.FirecrawlClient:
    monkeypatch.setenv("LEGENDS_FIRECRAWL_LEDGER", str(tmp_path / "ledger.jsonl"))
    return client.FirecrawlClient(client.Credentials("fc-test-key", "test"), consumer="test")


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


def test_research_github_mode_redirects_to_developer_with_deprecation_warning(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    assert "github" not in client.RESEARCH_MODES
    assert client.RESEARCH_DEPRECATED_MODES["github"] == "developer"

    instance = runtime(tmp_path, monkeypatch)
    seen: list[tuple[str, str]] = []

    def fake_request(path: str, **kwargs):
        seen.append((kwargs.get("method", "GET"), path))
        assert "/v2/search/research/github" not in path
        return {"success": True, "results": [{"id": "dev:1", "url": "https://github.com/org/repo"}]}

    monkeypatch.setattr(instance, "request", fake_request)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        res = instance.research_search("tokio graceful shutdown", mode="github", limit=5, confirm=True)

    assert len(seen) == 1
    assert seen[0][0] == "GET"
    assert seen[0][1].startswith("/v2/search/developer?")
    assert any(issubclass(w.category, DeprecationWarning) and "/v2/search/developer" in str(w.message) for w in caught)
    assert res["redirected_from"] == "research:github"
    assert res["redirected_to"] == "/v2/search/developer"
    assert "deprecated" in res["deprecation_warning"].lower()

    # CLI dry-run prints deprecation warning to stderr and never builds dead endpoint.
    cli_res = run_cli("research", "tokio shutdown", "--mode", "github", "--limit", "4", "--dry-run")
    assert cli_res.returncode == 0
    payload = json.loads(cli_res.stdout)
    assert payload["path"].startswith("/v2/search/developer?")
    assert "/v2/search/research/github" not in payload["path"]
    assert payload["deprecated_mode"] is True
    assert "lfc WARNING:" in cli_res.stderr
    assert "/v2/search/developer" in cli_res.stderr


def test_agent_spark2_default_and_spark1_deprecation_warning(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    assert client.DEFAULT_AGENT_MODEL == "spark-2"
    assert {"spark-2", "spark-1-mini", "spark-1-pro"} == set(client.AGENT_MODELS)

    # CLI default model is spark-2 without deprecation warning.
    default_cli = run_cli("agent", "Extract pricing", "--max-credits", "15", "--dry-run")
    assert default_cli.returncode == 0
    default_payload = json.loads(default_cli.stdout)
    assert default_payload["payload"]["model"] == "spark-2"
    assert "deprecated_model" not in default_payload
    assert "lfc WARNING:" not in default_cli.stderr

    # Legacy spark-1-mini / spark-1-pro remain accepted with deprecation notice.
    for legacy in ("spark-1-mini", "spark-1-pro"):
        cli_res = run_cli("agent", "Extract pricing", "--model", legacy, "--max-credits", "15", "--dry-run")
        assert cli_res.returncode == 0
        payload = json.loads(cli_res.stdout)
        assert payload["payload"]["model"] == legacy
        assert payload["deprecated_model"] is True
        assert payload["effective_model"] == "spark-2"
        assert "spark-2" in payload["deprecation_warning"]
        assert "lfc WARNING:" in cli_res.stderr

    instance = runtime(tmp_path, monkeypatch)
    seen: list[dict] = []
    monkeypatch.setattr(
        instance,
        "request",
        lambda path, **kw: (seen.append({"path": path, **kw}) or {"success": True, "id": "ag_1234567890ab"}),
    )
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        res = instance.agent_start("Extract pricing", model="spark-1-mini", max_credits=10, confirm=True)
    assert any(issubclass(w.category, DeprecationWarning) and "spark-2" in str(w.message) for w in caught)
    assert res["effective_model"] == "spark-2"
    assert seen[0]["payload"]["model"] == "spark-1-mini"


def test_crawl_safety_and_params_preview_routes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setattr(client, "validate_public_url", lambda v, **kw: v)
    instance = runtime(tmp_path, monkeypatch)

    # Offline dry-run for crawl-preview --prompt, crawl-cancel, crawl-errors, crawl-active.
    dry_cases = [
        (["crawl-preview", "https://example.com", "--prompt", "Only blog posts", "--dry-run"], "crawl-preview", "POST", "/v2/crawl/params-preview"),
        (["crawl-cancel", "crawl_job_123456", "--dry-run"], "crawl-cancel", "DELETE", "/v2/crawl/crawl_job_123456"),
        (["crawl-errors", "crawl_job_123456", "--dry-run"], "crawl-errors", "GET", "/v2/crawl/crawl_job_123456/errors"),
        (["crawl-active", "--dry-run"], "crawl-active", "GET", "/v2/crawl/active"),
    ]
    for argv, op, method, path in dry_cases:
        res = run_cli(*argv)
        assert res.returncode == 0, f"{argv} failed: {res.stdout} {res.stderr}"
        payload = json.loads(res.stdout)
        assert payload["dry_run"] is True
        assert payload["operation"] == op
        assert payload["method"] == method
        assert payload["path"] == path

    # Mutating/live prompt routes fail closed without --confirm.
    for argv in (
        ["crawl-preview", "https://example.com", "--prompt", "Only blog posts"],
        ["crawl-cancel", "crawl_job_123456"],
    ):
        res = run_cli(*argv)
        assert res.returncode == 2
        assert "--confirm" in json.loads(res.stdout)["error"]

    # Validation guards before HTTP.
    monkeypatch.setattr(instance, "request", lambda *a, **k: pytest.fail("HTTP must not run"))
    with pytest.raises(client.SafetyError, match="job id"):
        instance.crawl_cancel("../bad", confirm=True)
    with pytest.raises(client.SafetyError, match="job id"):
        instance.crawl_errors("../bad")
    with pytest.raises(client.SafetyError, match="prompt"):
        instance.crawl_params_preview("https://example.com", "   ", confirm=True)

    # Mocked HTTP execution.
    seen: list[tuple[str, str, dict | None]] = []

    def fake_request(path: str, **kwargs):
        seen.append((kwargs.get("method", "GET"), path, kwargs.get("payload")))
        return {"success": True, "path": path}

    monkeypatch.setattr(instance, "request", fake_request)
    instance.crawl_params_preview("https://example.com", "Only docs", confirm=True)
    instance.crawl_active()
    instance.crawl_errors("crawl_job_123456")
    instance.crawl_cancel("crawl_job_123456", confirm=True)
    assert seen == [
        ("POST", "/v2/crawl/params-preview", {"url": "https://example.com", "prompt": "Only docs"}),
        ("GET", "/v2/crawl/active", None),
        ("GET", "/v2/crawl/crawl_job_123456/errors", None),
        ("DELETE", "/v2/crawl/crawl_job_123456", None),
    ]


def test_batch_scrape_spend_cap_symlink_refusal_and_lifecycle(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    urls_file = tmp_path / "urls.txt"
    urls_file.write_text(
        "# comment line\nhttps://example.com/a\nhttps://example.com/b\nhttps://example.com/a\n",
        encoding="utf-8",
    )

    # Symlink refusal on --urls-file.
    link_file = tmp_path / "linked_urls.txt"
    try:
        link_file.symlink_to(urls_file)
    except OSError:
        pass
    else:
        with pytest.raises(client.SafetyError, match="symlink"):
            client.FirecrawlClient.batch_scrape_preview(urls_file=link_file)

    # Spend cap enforcement (--max-urls).
    with pytest.raises(client.SafetyError, match="exceeds spend cap"):
        client.FirecrawlClient.batch_scrape_preview(
            ["https://example.com/1", "https://example.com/2", "https://example.com/3"],
            max_urls=2,
        )
    with pytest.raises(client.SafetyError, match="max_urls"):
        client.FirecrawlClient.batch_scrape_preview(["https://example.com/1"], max_urls=101)
    with pytest.raises(client.SafetyError, match="Private|Local"):
        client.FirecrawlClient.batch_scrape_preview(["http://127.0.0.1/secret"])
    with pytest.raises(client.SafetyError, match="formats"):
        client.FirecrawlClient.batch_scrape_preview(["https://example.com/1"], formats=["screenshot"])

    # CLI offline dry-run & confirm gates.
    dry_start = run_cli("batch-scrape", "start", "--urls-file", str(urls_file), "--max-urls", "5", "--dry-run")
    assert dry_start.returncode == 0
    bs_plan = json.loads(dry_start.stdout)
    assert bs_plan["operation"] == "batch-scrape"
    assert bs_plan["action"] == "start"
    assert bs_plan["url_count"] == 2
    assert bs_plan["max_urls_cap"] == 5
    assert bs_plan["estimated_credits"] == 2
    assert bs_plan["payload"]["urls"] == ["https://example.com/a", "https://example.com/b"]

    for argv in (
        ["batch-scrape", "start", "--urls", "https://example.com/a"],
        ["batch-scrape", "cancel", "batch_job_123456"],
    ):
        res = run_cli(*argv)
        assert res.returncode == 2
        assert "--confirm" in json.loads(res.stdout)["error"]

    for action, method, path in (
        ("status", "GET", "/v2/batch/scrape/batch_job_123456"),
        ("cancel", "DELETE", "/v2/batch/scrape/batch_job_123456"),
        ("errors", "GET", "/v2/batch/scrape/batch_job_123456/errors"),
    ):
        res = run_cli("batch-scrape", action, "batch_job_123456", "--dry-run")
        assert res.returncode == 0
        payload = json.loads(res.stdout)
        assert payload["method"] == method
        assert payload["path"] == path

    # Mocked HTTP lifecycle.
    monkeypatch.setattr(client, "validate_public_url", lambda v, **kw: v)
    instance = runtime(tmp_path, monkeypatch)
    seen: list[tuple[str, str, dict | None]] = []

    def fake_request(path: str, **kwargs):
        seen.append((kwargs.get("method", "GET"), path, kwargs.get("payload")))
        return {"success": True, "id": "batch_job_123456"}

    monkeypatch.setattr(instance, "request", fake_request)
    instance.batch_scrape(urls_file=urls_file, max_urls=5, max_concurrency=3, confirm=True)
    instance.batch_scrape_status("batch_job_123456")
    instance.batch_scrape_errors("batch_job_123456")
    instance.batch_scrape_cancel("batch_job_123456", confirm=True)
    assert seen[0][0] == "POST" and seen[0][1] == "/v2/batch/scrape"
    assert seen[0][2]["maxConcurrency"] == 3
    assert seen[1] == ("GET", "/v2/batch/scrape/batch_job_123456", None)
    assert seen[2] == ("GET", "/v2/batch/scrape/batch_job_123456/errors", None)
    assert seen[3] == ("DELETE", "/v2/batch/scrape/batch_job_123456", None)


def test_gov_search_get_and_post_routes_and_guards(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    get_plan = client.FirecrawlClient.gov_preview(
        "Section 1983 qualified immunity",
        limit=8,
        jurisdiction="us",
        court="scotus",
        court_type="federal-supreme",
        cites=["42 U.S.C. 1983"],
        domain="supremecourt.gov",
        sources=["gov", "web"],
        method="GET",
    )
    assert get_plan["method"] == "GET"
    assert get_plan["path"].startswith("/v2/search/gov?")
    assert "jurisdiction=us" in get_plan["path"]
    assert "court=scotus" in get_plan["path"]
    assert "courtType=federal-supreme" in get_plan["path"]
    assert "domain=supremecourt.gov" in get_plan["path"]
    assert "sources=gov" in get_plan["path"]

    post_plan = client.FirecrawlClient.gov_preview(
        "OSHA fall protection",
        limit=5,
        jurisdiction="us-ca",
        sources=["gov"],
        method="POST",
    )
    assert post_plan["method"] == "POST"
    assert post_plan["path"] == "/v2/search/gov"
    assert post_plan["payload"] == {
        "query": "OSHA fall protection",
        "k": 5,
        "jurisdiction": "us-ca",
        "sources": ["gov"],
    }

    with pytest.raises(client.SafetyError, match="court_type"):
        client.FirecrawlClient.gov_preview("test", court_type="invalid-court")
    with pytest.raises(client.SafetyError, match="sources"):
        client.FirecrawlClient.gov_preview("test", sources=["news"])
    with pytest.raises(client.SafetyError, match="32"):
        client.FirecrawlClient.gov_preview("test", cites=[f"c:{i}" for i in range(33)])
    with pytest.raises(client.SafetyError, match="limit"):
        client.FirecrawlClient.gov_preview("test", limit=25, scrape=True)

    # CLI dry-run & confirm gate.
    cli_dry = run_cli("gov", "IRS 1099-K threshold", "--domain", "irs.gov", "--method", "post", "--dry-run")
    assert cli_dry.returncode == 0
    assert json.loads(cli_dry.stdout)["method"] == "POST"
    cli_refuse = run_cli("gov", "IRS 1099-K threshold")
    assert cli_refuse.returncode == 2
    assert "--confirm" in json.loads(cli_refuse.stdout)["error"]

    # Mocked HTTP + scrape.
    monkeypatch.setattr(client, "validate_public_url", lambda v, **kw: v)
    instance = runtime(tmp_path, monkeypatch)
    calls: list[tuple[str, str]] = []

    def fake_request(path: str, **kwargs):
        calls.append((kwargs.get("method", "GET"), path))
        if path.startswith("/v2/search/gov"):
            return {"success": True, "data": {"gov": [{"url": "https://www.irs.gov/forms-pubs"}]}}
        if path == "/v2/scrape":
            return {"success": True, "data": {"markdown": "# IRS Forms"}}
        raise AssertionError(path)

    monkeypatch.setattr(instance, "request", fake_request)
    res = instance.gov_search("IRS forms", method="POST", scrape=True, confirm=True)
    assert calls == [("POST", "/v2/search/gov"), ("POST", "/v2/scrape")]
    assert res["scraped_results"][0]["url"] == "https://www.irs.gov/forms-pubs"


def test_team_usage_telemetry_routes_and_cli_capture(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys):
    dry_all = run_cli("team-usage", "--dry-run")
    assert dry_all.returncode == 0
    p_all = json.loads(dry_all.stdout)
    assert p_all["operation"] == "team-usage"
    assert p_all["charged"] is False
    assert p_all["path"] is None
    assert p_all["endpoints"] == ["/v2/team/credit-usage/historical", "/v2/team/queue-status"]

    dry_hist = run_cli("team-usage", "--view", "historical", "--by-api-key", "--dry-run")
    assert dry_hist.returncode == 0
    p_hist = json.loads(dry_hist.stdout)
    assert p_hist["path"] == "/v2/team/credit-usage/historical?byApiKey=true"
    assert p_hist["endpoints"] == ["/v2/team/credit-usage/historical?byApiKey=true"]

    dry_queue = run_cli("team-usage", "--view", "queue-status", "--dry-run")
    assert dry_queue.returncode == 0
    p_queue = json.loads(dry_queue.stdout)
    assert p_queue["path"] == "/v2/team/queue-status"
    assert p_queue["endpoints"] == ["/v2/team/queue-status"]

    instance = runtime(tmp_path, monkeypatch)
    seen: list[str] = []

    def fake_request(path: str, **kwargs):
        seen.append(path)
        if "historical" in path:
            return {"success": True, "values": [{"credits": 42}]}
        return {"success": True, "jobsInQueue": 0}

    monkeypatch.setattr(instance, "request", fake_request)
    combined = instance.team_usage(view="all", by_api_key=True)
    assert seen == ["/v2/team/credit-usage/historical?byApiKey=true", "/v2/team/queue-status"]
    assert combined["credit_usage_historical"]["values"] == [{"credits": 42}]
    assert combined["queue_status"]["jobsInQueue"] == 0

    # CLI mocked dispatch with capture archival for new commands.
    monkeypatch.setenv("LEGENDS_FIRECRAWL_CAPTURE_ROOT", str(tmp_path))

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        def team_usage(self, **kwargs):
            return {"success": True, "queue_status": {"jobsInQueue": 0}}

        def crawl_active(self, **kwargs):
            return {"success": True, "crawls": []}

        def crawl_errors(self, job_id, **kwargs):
            return {"success": True, "errors": []}

        def crawl_cancel(self, job_id, **kwargs):
            return {"success": True, "status": "cancelled"}

        def crawl_params_preview(self, url, prompt, **kwargs):
            return {"success": True, "data": {"url": url, "includePaths": ["/docs/*"]}}

        def batch_scrape(self, urls, **kwargs):
            return {"success": True, "id": "batch_job_123456"}

        def batch_scrape_status(self, job_id, **kwargs):
            return {"success": True, "status": "completed"}

        def batch_scrape_errors(self, job_id, **kwargs):
            return {"success": True, "errors": []}

        def batch_scrape_cancel(self, job_id, **kwargs):
            return {"success": True, "status": "cancelled"}

        def gov_search(self, query, **kwargs):
            return {"success": True, "data": {"gov": []}}

    for attr in (
        "team_usage_preview",
        "crawl_params_preview_plan",
        "crawl_cancel_preview",
        "batch_scrape_preview",
        "gov_preview",
    ):
        setattr(FakeClient, attr, getattr(client.FirecrawlClient, attr))
    monkeypatch.setattr(cli, "FirecrawlClient", FakeClient)

    for argv in (
        ["team-usage"],
        ["crawl-active"],
        ["crawl-errors", "crawl_job_123456"],
        ["crawl-cancel", "crawl_job_123456", "--confirm"],
        ["crawl-preview", "https://example.com", "--prompt", "Only docs", "--confirm"],
        ["batch-scrape", "start", "--urls", "https://example.com/a", "--confirm"],
        ["batch-scrape", "status", "batch_job_123456"],
        ["batch-scrape", "errors", "batch_job_123456"],
        ["batch-scrape", "cancel", "batch_job_123456", "--confirm"],
        ["gov", "FDA guidance", "--confirm"],
    ):
        assert cli.main(argv) == 0, f"failed: {argv}"
        out = json.loads(capsys.readouterr().out)
        assert out["success"] is True
        assert "_capture" in out
        assert Path(out["_capture"]["rawFilePath"]).is_file()


def test_mcp_tools_snapshot_matches_3_47_0():
    snapshot = json.loads((ROOT / "data" / "mcp_tools.json").read_text(encoding="utf-8"))
    assert snapshot["package"] == "firecrawl-mcp"
    assert snapshot["version"] == "3.47.0"
    assert snapshot["surface_changes"]["previous_version"] == "3.43.0"
    assert snapshot["surface_changes"]["sentinel_target_version"] == "3.46.0"
    assert snapshot["surface_changes"]["removed_since_previous"] == [
        "firecrawl_agent",
        "firecrawl_agent_status",
    ]
    assert len(snapshot["tools"]) == 52
    assert all(isinstance(entry.get("params"), list) for entry in snapshot["tools"])
    by_name = {entry["name"]: entry for entry in snapshot["tools"]}
    assert "firecrawl_extract" not in by_name
    assert "firecrawl_agent" not in by_name
    assert "firecrawl_agent_status" not in by_name
    for added in (
        "shopping_search",
        "firecrawl_job_create",
        "firecrawl_job_run",
        "firecrawl_job_status",
        "firecrawl_job_export",
        "firecrawl_job_cancel",
        "firecrawl_batch_create",
        "firecrawl_batch_run",
        "firecrawl_batch_status",
        "firecrawl_batch_export",
        "firecrawl_batch_cancel",
        "firecrawl_alexandria_save",
        "firecrawl_alexandria_status",
        "firecrawl_alexandria_remix",
        "firecrawl_creator_opportunities",
        "firecrawl_creator_alerts",
    ):
        assert added in by_name
    search_params = set(by_name["firecrawl_search"]["params"])
    assert {"includeDomains", "excludeDomains", "tbs", "categories", "highlights", "enrichment"} <= search_params
    scrape_params = set(by_name["firecrawl_scrape"]["params"])
    assert {"linksOptions", "parseOptions", "networkOptions"} <= scrape_params
    assert "condition" in set(by_name["shopping_search"]["params"])
    assert snapshot["surface_changes"]["agent_default_model"] == "spark-2"
    assert set(snapshot["surface_changes"]["exclusive_search_categories"]) == {"developer", "gov"}
    assert "firecrawl_find_tools" in snapshot["surface_changes"]["unlisted_on_default_full_surface"]
    tool_names = {entry["name"] for entry in snapshot["tools"]}
    for expected in (
        "firecrawl_scrape",
        "firecrawl_search",
        "firecrawl_parse",
        "firecrawl_gov_search",
        "firecrawl_developer_search",
        "firecrawl_research_search_papers",
        "firecrawl_research_lookup_protein",
        "alexandria_library_search",
        "alexandria_library_read",
        "people_company_search",
        "people_company_enrich",
        "jobs_search",
        "firecrawl_save_skill",
    ):
        assert expected in tool_names


def test_gov_search_scrape_concatenates_gov_web_results_and_handles_list_data(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    monkeypatch.setattr(client, "validate_public_url", lambda v, **kw: v)
    instance = runtime(tmp_path, monkeypatch)

    # Case 1: empty data.gov alongside populated data.web must still scrape data.web.
    scraped_urls: list[str] = []

    def fake_request_empty_gov(path: str, **kwargs):
        if path.startswith("/v2/search/gov"):
            return {"success": True, "data": {"gov": [], "web": [{"url": "https://www.irs.gov/forms-pubs"}]}}
        if path == "/v2/scrape":
            scraped_urls.append(kwargs["payload"]["url"])
            return {"success": True, "data": {"markdown": "# IRS Forms"}}
        raise AssertionError(path)

    monkeypatch.setattr(instance, "request", fake_request_empty_gov)
    res_empty_gov = instance.gov_search("IRS forms", method="POST", scrape=True, confirm=True)
    assert scraped_urls == ["https://www.irs.gov/forms-pubs"]
    assert [item["url"] for item in res_empty_gov["scraped_results"]] == ["https://www.irs.gov/forms-pubs"]

    # Case 2: combined non-empty data.gov + data.web scrapes both buckets and deduplicates.
    scraped_urls.clear()

    def fake_request_combined(path: str, **kwargs):
        if path.startswith("/v2/search/gov"):
            return {
                "success": True,
                "data": {
                    "gov": [{"url": "https://www.supremecourt.gov/opinions/case-1"}],
                    "web": [
                        {"url": "https://www.supremecourt.gov/opinions/case-1"},
                        {"url": "https://www.irs.gov/forms-pubs"},
                    ],
                },
            }
        if path == "/v2/scrape":
            scraped_urls.append(kwargs["payload"]["url"])
            return {"success": True, "data": {"markdown": f"# {kwargs['payload']['url']}"}}
        raise AssertionError(path)

    monkeypatch.setattr(instance, "request", fake_request_combined)
    res_combined = instance.gov_search("IRS and SCOTUS", limit=5, scrape=True, confirm=True)
    assert scraped_urls == [
        "https://www.supremecourt.gov/opinions/case-1",
        "https://www.irs.gov/forms-pubs",
    ]
    assert [item["url"] for item in res_combined["scraped_results"]] == scraped_urls

    # Case 3: direct list under response["data"] is also scraped.
    scraped_urls.clear()

    def fake_request_list_data(path: str, **kwargs):
        if path.startswith("/v2/search/gov"):
            return {"success": True, "data": [{"url": "https://www.fda.gov/guidance"}]}
        if path == "/v2/scrape":
            scraped_urls.append(kwargs["payload"]["url"])
            return {"success": True, "data": {"markdown": "# FDA"}}
        raise AssertionError(path)

    monkeypatch.setattr(instance, "request", fake_request_list_data)
    res_list = instance.gov_search("FDA guidance", scrape=True, confirm=True)
    assert scraped_urls == ["https://www.fda.gov/guidance"]
    assert [item["url"] for item in res_list["scraped_results"]] == ["https://www.fda.gov/guidance"]


def test_batch_scrape_urls_file_handles_utf8_bom_and_wraps_decode_or_os_errors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    # UTF-8 with BOM (common on Windows PowerShell / Notepad) must parse cleanly.
    bom_file = tmp_path / "bom_urls.txt"
    bom_file.write_bytes(b"\xef\xbb\xbfhttps://example.com/bom\r\n# comment\r\nhttps://example.com/two\r\n")
    monkeypatch.setattr(client, "validate_public_url", lambda v, **kw: v)
    plan = client.FirecrawlClient.batch_scrape_preview(urls_file=bom_file)
    assert plan["payload"]["urls"] == ["https://example.com/bom", "https://example.com/two"]

    cli_bom = run_cli("batch-scrape", "start", "--urls-file", str(bom_file), "--dry-run")
    assert cli_bom.returncode == 0, cli_bom.stderr
    assert json.loads(cli_bom.stdout)["payload"]["urls"] == ["https://example.com/bom", "https://example.com/two"]

    # Non-UTF-8 / binary file raises SafetyError (and CLI exits 2 with JSON, never a traceback).
    bad_utf8 = tmp_path / "binary_urls.txt"
    bad_utf8.write_bytes(b"\xff\xfe\x00\x00not-utf8")
    with pytest.raises(client.SafetyError, match="Cannot read batch URLs file.*UnicodeDecodeError"):
        client.FirecrawlClient.batch_scrape_preview(urls_file=bad_utf8)

    cli_bad = run_cli("batch-scrape", "start", "--urls-file", str(bad_utf8), "--dry-run")
    assert cli_bad.returncode == 2
    assert "Traceback" not in cli_bad.stderr
    err_payload = json.loads(cli_bad.stdout)
    assert err_payload["success"] is False
    assert "UnicodeDecodeError" in err_payload["error"]

    # Unreadable file (OSError) also raises SafetyError instead of raw OSError.
    unreadable = tmp_path / "unreadable_urls.txt"
    unreadable.write_text("https://example.com/a\n", encoding="utf-8")
    orig_read_text = Path.read_text

    def fail_read_text(self: Path, *args, **kwargs):
        if self.resolve() == unreadable.resolve():
            raise PermissionError("access denied")
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", fail_read_text)
    with pytest.raises(client.SafetyError, match="Cannot read batch URLs file.*PermissionError"):
        client.FirecrawlClient.batch_scrape_preview(urls_file=unreadable)
