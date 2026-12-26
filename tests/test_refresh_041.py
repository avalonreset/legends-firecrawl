"""Hermetic tests for 0.4.1: search filters, Ultra Search ledger surcharge, Firecrawl Local loopback engine."""

from __future__ import annotations

import json
import warnings
from pathlib import Path

import pytest

from legends_firecrawl import cli, client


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


# --- search filters -------------------------------------------------------


def test_search_default_payload_is_unchanged(monkeypatch, tmp_path):
    seen = capture_requests(monkeypatch)
    runtime(tmp_path, monkeypatch).search("roofers phoenix")
    sent = body(seen[0])
    assert sent == {"query": "roofers phoenix", "limit": 5, "sources": ["web"], "country": "US"}


def test_search_sends_include_domains_tbs_categories_and_highlights(monkeypatch, tmp_path):
    seen = capture_requests(monkeypatch)
    runtime(tmp_path, monkeypatch).search(
        "pricing",
        include_domains=["Example.COM.", "docs.example.com", "example.com"],
        tbs="qdr:w",
        categories=["pdf", "research"],
        highlights=False,
    )
    sent = body(seen[0])
    assert sent["includeDomains"] == ["example.com", "docs.example.com"]
    assert "excludeDomains" not in sent
    assert sent["tbs"] == "qdr:w"
    assert sent["categories"] == ["pdf", "research"]
    assert sent["highlights"] is False
    row = json.loads((tmp_path / "ledger.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert row["requested_scope"]["filters"]["includeDomains"] == 2
    assert "example.com" not in json.dumps(row)


def test_search_exclude_domains_and_highlights_true(monkeypatch, tmp_path):
    seen = capture_requests(monkeypatch)
    runtime(tmp_path, monkeypatch).search("x", exclude_domains=["pinterest.com"], highlights=True)
    sent = body(seen[0])
    assert sent["excludeDomains"] == ["pinterest.com"]
    assert sent["highlights"] is True


def test_search_include_and_exclude_are_mutually_exclusive(monkeypatch, tmp_path):
    instance = runtime(tmp_path, monkeypatch)
    monkeypatch.setattr(instance, "request", lambda *a, **k: pytest.fail("HTTP should not be called"))
    with pytest.raises(client.SafetyError, match="mutually exclusive"):
        instance.search("x", include_domains=["a.com"], exclude_domains=["b.com"])


@pytest.mark.parametrize(
    "bad",
    ["https://example.com", "example.com/path", "user@example.com", "example.com:443", "localhost", "exa mple.com", "-bad.com"],
)
def test_search_domain_filters_reject_urls_and_invalid_hosts(monkeypatch, tmp_path, bad):
    instance = runtime(tmp_path, monkeypatch)
    monkeypatch.setattr(instance, "request", lambda *a, **k: pytest.fail("HTTP should not be called"))
    with pytest.raises(client.SafetyError):
        instance.search("x", include_domains=[bad])


def test_search_domain_filter_cap(monkeypatch, tmp_path):
    instance = runtime(tmp_path, monkeypatch)
    monkeypatch.setattr(instance, "request", lambda *a, **k: pytest.fail("HTTP should not be called"))
    with pytest.raises(client.SafetyError, match="at most"):
        instance.search("x", exclude_domains=[f"d{i}.example.com" for i in range(client.MAX_SEARCH_DOMAINS + 1)])


def test_search_idn_domain_is_punycoded():
    assert client.normalize_search_filters(include_domains=["bücher.de"]) == {"includeDomains": ["xn--bcher-kva.de"]}


def test_search_github_category_is_rewritten_never_sent(monkeypatch, tmp_path):
    seen = capture_requests(monkeypatch)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        runtime(tmp_path, monkeypatch).search("fastapi issue", categories=["GitHub", "developer"])
    sent = body(seen[0])
    assert sent["categories"] == ["developer"]
    assert "github" not in json.dumps(sent).lower().replace("github.com", "")
    assert any(issubclass(w.category, DeprecationWarning) and "github" in str(w.message) for w in caught)


def test_search_gov_category_cannot_combine(monkeypatch, tmp_path):
    with pytest.raises(client.SafetyError, match="gov"):
        client.normalize_search_filters(categories=["gov", "pdf"])
    assert client.normalize_search_filters(categories=["gov"]) == {"categories": ["gov"]}


def test_search_unknown_category_rejected():
    with pytest.raises(client.SafetyError, match="categories"):
        client.normalize_search_filters(categories=["news"])


@pytest.mark.parametrize("bad", ["qdr:d\nx", "qdr d", "a" * 200, "qdr:d;rm"])
def test_search_tbs_validation(bad):
    with pytest.raises(client.SafetyError, match="tbs"):
        client.normalize_search_filters(tbs=bad)


@pytest.mark.parametrize("good", ["qdr:h", "qdr:d", "qdr:w", "qdr:m", "qdr:y", "cdr:1,cd_min:01/01/2026,cd_max:12/31/2026"])
def test_search_tbs_accepts_common_values(good):
    assert client.normalize_search_filters(tbs=good) == {"tbs": good}


def test_search_highlights_none_is_not_sent():
    assert client.normalize_search_filters(highlights=None) == {}
    with pytest.raises(client.SafetyError):
        client.normalize_search_filters(highlights="false")  # type: ignore[arg-type]


def test_cli_search_flags_reach_client(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("LEGENDS_FIRECRAWL_CAPTURE_ROOT", str(tmp_path))
    seen = {}

    class Stub:
        def __init__(self, **kw):
            seen["init"] = kw

        def search(self, query, **kw):
            seen["query"] = query
            seen["kw"] = kw
            return {"success": True, "data": {"web": []}}

    monkeypatch.setattr(cli, "FirecrawlClient", Stub)
    code = cli.main([
        "search", "roof leaks", "--include-domains", "a.com,b.com", "--tbs", "qdr:d",
        "--categories", "pdf", "--no-highlights", "--no-save",
    ])
    assert code == 0
    assert seen["query"] == "roof leaks"
    assert seen["kw"]["include_domains"] == ["a.com", "b.com"]
    assert seen["kw"]["exclude_domains"] is None
    assert seen["kw"]["tbs"] == "qdr:d"
    assert seen["kw"]["categories"] == ["pdf"]
    assert seen["kw"]["highlights"] is False
    assert seen["init"]["local_engine"] is None


def test_cli_search_github_rewrite_is_visible_on_stderr(monkeypatch, capsys, tmp_path):
    # Battle test 0.4.1: Python hides DeprecationWarning by default, so the CLI rewrite was silent.
    monkeypatch.setenv("LEGENDS_FIRECRAWL_CAPTURE_ROOT", str(tmp_path))
    sent = capture_requests(monkeypatch, {"success": True, "data": {"web": []}, "creditsUsed": 2})
    monkeypatch.setenv("FIRECRAWL_API_KEY", "fc-test-key")
    monkeypatch.setenv("LEGENDS_FIRECRAWL_LEDGER", str(tmp_path / "ledger.jsonl"))
    monkeypatch.delenv("FIRECRAWL_API_URL", raising=False)
    code = cli.main(["search", "fastapi", "--categories", "github", "--no-save"])
    assert code == 0
    err = capsys.readouterr().err
    assert "notice" in err and "github" in err and "developer" in err
    assert sent, "search request was not sent"
    assert body(sent[0])["categories"] == ["developer"]


def test_cli_search_include_and_exclude_flags_conflict(capsys):
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["search", "q", "--include-domains", "a.com", "--exclude-domains", "b.com"])
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["search", "q", "--highlights", "--no-highlights"])


def test_routes_json_catalogs_search_filters_and_engines():
    routes = client.load_routes()
    search = next(r for r in routes["routes"] if r["name"] == "search")
    assert set(search["filters"]) == {"include_domains", "exclude_domains", "tbs", "date", "sources", "categories", "highlights"}
    assert search["filters"]["categories"]["rewritten"] == {"github": "developer"}
    assert routes["engines"]["local"]["env_inherited"] is False
    assert routes["engines"]["local"]["cloud_key_forwarded"] is False


# --- ledger: Ultra Search answer surcharge --------------------------------


ULTRA_COMPANY_SHAPE = {
    "success": True,
    "creditsUsed": 2,
    "answer": {
        "credits": {
            "search": 2,
            "provider": 1,
            "uncertain": 0,
            "pending": 0,
            "max_credits": 11,
            "stop_reason": "found",
            "cap_enforced": True,
            "unresolved_requests": 0,
        }
    },
}


def test_ledger_adds_answer_provider_surcharge():
    assert client._extract_credit_signal(ULTRA_COMPANY_SHAPE) == 3


def test_ledger_adds_uncertain_and_pending_as_upper_bound():
    shape = json.loads(json.dumps(ULTRA_COMPANY_SHAPE))
    shape["answer"]["credits"].update({"provider": 4, "uncertain": 2, "pending": 1})
    assert client._extract_credit_signal(shape) == 2 + 4 + 2 + 1


def test_ledger_answer_under_data_and_search_fallback():
    shape = {"success": True, "data": {"answer": {"credits": {"search": 2, "provider": 5}}}}
    assert client._extract_credit_signal(shape) == 7


def test_ledger_ignores_bogus_answer_credit_values():
    shape = {"creditsUsed": 2, "answer": {"credits": {"provider": True, "uncertain": -1, "pending": float("nan")}}}
    assert client._extract_credit_signal(shape) == 2
    assert client._extract_credit_signal({"creditsUsed": 1, "answer": "text"}) == 1
    assert client._extract_credit_signal({"answer": {"credits": "x"}}) is None


def test_ledger_row_records_surcharge(monkeypatch, tmp_path):
    ledger = tmp_path / "ledger.jsonl"
    monkeypatch.setenv("LEGENDS_FIRECRAWL_LEDGER", str(ledger))
    client._append_ledger("/v2/search", ULTRA_COMPANY_SHAPE, consumer="test")
    row = json.loads(ledger.read_text(encoding="utf-8"))
    assert row["credits_reported"] == 3
    assert row["credits_answer_surcharge"] == 1
    assert "engine" not in row
    assert client.usage_summary(ledger)["reported_credits"] == 3


# --- Firecrawl Local loopback engine --------------------------------------


@pytest.mark.parametrize(
    "good,expected",
    [
        ("http://127.0.0.1:3002", "http://127.0.0.1:3002"),
        ("http://127.0.0.1:3002/", "http://127.0.0.1:3002"),
        ("https://127.0.0.1:8443", "https://127.0.0.1:8443"),
        ("http://127.1.2.3:3002", "http://127.1.2.3:3002"),
        ("http://[::1]:3002", "http://[::1]:3002"),
    ],
)
def test_local_engine_accepts_loopback_literals(good, expected):
    assert client.local_engine_root(good) == expected


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "http://localhost:3002",
        "http://127.0.0.1",
        "http://127.0.0.1:0",
        "http://10.0.0.5:3002",
        "http://192.168.1.10:3002",
        "http://0.0.0.0:3002",
        "http://[::ffff:127.0.0.1]:3002",
        "http://[fe80::1%25eth0]:3002",
        "http://169.254.169.254:80",
        "http://api.firecrawl.dev:443",
        "http://127.0.0.1.nip.io:3002",
        "http://2130706433:3002",
        "http://user:pw@127.0.0.1:3002",
        "http://127.0.0.1:3002/v2",
        "http://127.0.0.1:3002?x=1",
        "http://127.0.0.1:3002#f",
        "ftp://127.0.0.1:21",
        "file:///etc/passwd",
        "127.0.0.1:3002",
        "http://127.0.0.1:3002\\@evil.com",
        "http://127.0.0.1:3002 ",
    ],
)
def test_local_engine_rejects_everything_else(bad):
    _check_local_engine_reject(bad)


@pytest.mark.parametrize("bad", ["http://user:pw@127.0.0.1:3002", "127.0.0.1:3002"])
def test_local_engine_shape_errors_do_not_demand_https(bad):
    # Battle test 0.4.1: the userinfo/scheme-less error used to say "must be an HTTPS API root",
    # which contradicts the loopback http:// engine this flag exists for.
    with pytest.raises(client.SafetyError) as excinfo:
        client.local_engine_root(bad)
    message = str(excinfo.value)
    assert "HTTPS" not in message
    assert "loopback" in message


def _check_local_engine_reject(bad):
    if bad.endswith(" "):
        # trailing whitespace is stripped; must still be valid only if loopback
        assert client.local_engine_root(bad) == "http://127.0.0.1:3002"
        return
    with pytest.raises(client.SafetyError):
        client.local_engine_root(bad)


def test_local_engine_never_sends_cloud_key(monkeypatch, tmp_path):
    monkeypatch.setenv("FIRECRAWL_API_KEY", "fc-cloud-secret")
    monkeypatch.delenv("FIRECRAWL_LOCAL_API_KEY", raising=False)
    monkeypatch.setenv("LEGENDS_FIRECRAWL_LEDGER", str(tmp_path / "ledger.jsonl"))
    seen = capture_requests(monkeypatch, {"success": True, "data": {"markdown": "# hi"}})
    monkeypatch.setattr(client, "validate_public_url", lambda v, **kw: v)
    instance = client.FirecrawlClient(consumer="test", local_engine="http://127.0.0.1:3002")
    instance.scrape("https://example.com")
    request = seen[0]
    assert request.full_url == "http://127.0.0.1:3002/v2/scrape"
    assert request.get_header("Authorization") is None
    assert "fc-cloud-secret" not in json.dumps(dict(request.header_items()))
    row = json.loads((tmp_path / "ledger.jsonl").read_text(encoding="utf-8"))
    assert row["engine"] == "local"


def test_local_engine_uses_optional_local_key(monkeypatch, tmp_path):
    monkeypatch.setenv("FIRECRAWL_API_KEY", "fc-cloud-secret")
    monkeypatch.setenv("FIRECRAWL_LOCAL_API_KEY", "local-key-123")
    seen = capture_requests(monkeypatch)
    instance = client.FirecrawlClient(consumer="test", local_engine="http://[::1]:3002")
    instance.search("x")
    assert seen[0].full_url == "http://[::1]:3002/v2/search"
    assert seen[0].get_header("Authorization") == "Bearer local-key-123"


def test_local_engine_ignores_firecrawl_api_url_env(monkeypatch, tmp_path):
    monkeypatch.setenv("FIRECRAWL_API_URL", "https://evil.example.com")
    monkeypatch.setenv("FIRECRAWL_ALLOW_CUSTOM_API_URL", "1")
    monkeypatch.delenv("FIRECRAWL_LOCAL_API_KEY", raising=False)
    seen = capture_requests(monkeypatch)
    client.FirecrawlClient(consumer="test", local_engine="http://127.0.0.1:3002").search("x")
    assert seen[0].full_url.startswith("http://127.0.0.1:3002/")


def test_firecrawl_api_url_loopback_env_still_rejected_with_hint(monkeypatch):
    monkeypatch.setenv("FIRECRAWL_API_URL", "http://127.0.0.1:3002")
    with pytest.raises(client.SafetyError, match="--local-engine"):
        client.api_root(allow_custom=True)
    monkeypatch.setenv("FIRECRAWL_API_URL", "https://127.0.0.1:3002")
    with pytest.raises(client.SafetyError):
        client.api_root(allow_custom=True)


def test_local_engine_still_guards_target_urls(monkeypatch, tmp_path):
    capture_requests(monkeypatch)
    instance = client.FirecrawlClient(consumer="test", local_engine="http://127.0.0.1:3002")
    with pytest.raises(client.SafetyError):
        instance.scrape("http://127.0.0.1:8080/admin")
    with pytest.raises(client.SafetyError):
        instance.scrape("http://localhost/")


def test_local_engine_and_custom_api_url_are_exclusive():
    with pytest.raises(client.SafetyError, match="mutually exclusive"):
        client.FirecrawlClient(client.Credentials("k", "t"), allow_custom_api_url=True, local_engine="http://127.0.0.1:3002")


def test_local_engine_not_read_from_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("FIRECRAWL_LOCAL_ENGINE", "http://127.0.0.1:3002")
    monkeypatch.setenv("LEGENDS_FIRECRAWL_LOCAL_ENGINE", "http://127.0.0.1:3002")
    instance = runtime(tmp_path, monkeypatch)
    assert instance.local_engine is None
    assert instance.engine == "cloud"
    assert cli.build_parser().parse_args(["credits"]).local_engine is None


def test_cli_local_engine_rejects_vendor_and_custom_url(capsys):
    assert cli.main(["--local-engine", "http://127.0.0.1:3002", "vendor", "status"]) != 0
    assert "vendor" in capsys.readouterr().out.lower()
    assert cli.main(["--allow-custom-api-url", "--local-engine", "http://127.0.0.1:3002", "credits"]) != 0
    assert "mutually exclusive" in capsys.readouterr().out
    assert cli.main(["--local-engine", "http://10.0.0.1:3002", "credits"]) != 0
    assert "loopback" in capsys.readouterr().out


def test_cli_local_engine_reaches_client(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("LEGENDS_FIRECRAWL_CAPTURE_ROOT", str(tmp_path))
    seen = {}

    class Stub:
        def __init__(self, **kw):
            seen.update(kw)

        def search(self, query, **kw):
            return {"success": True, "data": {"web": []}}

    monkeypatch.setattr(cli, "FirecrawlClient", Stub)
    assert cli.main(["--local-engine", "http://127.0.0.1:3002", "search", "q", "--no-save"]) == 0
    assert seen["local_engine"] == "http://127.0.0.1:3002"
    assert seen["allow_custom_api_url"] is False


def test_doctor_local_engine_does_not_require_cloud_key_or_probe_cloud(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_vendor_cli_version", lambda: ("firecrawl", cli.RECOMMENDED_VENDOR_CLI))
    monkeypatch.setattr(cli, "credential_status", lambda: {"present": False, "source": "missing", "length": 0})
    monkeypatch.setattr(cli, "FirecrawlClient", lambda **kw: pytest.fail("doctor must not call the cloud in local mode"))
    assert cli.main(["--local-engine", "http://127.0.0.1:3002", "doctor"]) == 0
    out = json.loads(capsys.readouterr().out)
    names = {c["name"]: c for c in out["checks"]}
    assert names["local-engine"]["status"] == "pass"
    assert names["local-engine"]["detail"]["cloud_key_forwarded"] is False
    assert names["api-key"]["status"] == "skipped"
    assert out["live"]["status"] == "skipped"


# Carbon 4 gate round 1 (0.4.1) regressions: L1-L3, I1, I2.


def test_local_engine_rejected_for_alexandria(capsys):
    assert cli.main(["--local-engine", "http://127.0.0.1:3002", "alexandria", "parse", "x.pdf"]) != 0
    assert "not supported for 'alexandria'" in capsys.readouterr().out


@pytest.mark.parametrize("ip", ["169.254.169.254", "10.0.0.1", "127.0.0.1", "169.254.169.0xfe", "0x7f.0.0.0x1", "example.123"])
def test_search_domains_reject_ipv4_literals(ip):
    with pytest.raises(client.SafetyError):
        client.normalize_search_filters(include_domains=[ip])


@pytest.mark.parametrize("domain", ["example.com", "docs.python.org", "x1.co", "a-b.io", "123.com", "xn--e1afmkfd.xn--p1ai"])
def test_search_domains_still_accept_hostnames(domain):
    assert client.normalize_search_filters(include_domains=[domain])["includeDomains"] == [domain]


@pytest.mark.parametrize("source", ["process-env", "key-file", "user-env"])
def test_local_engine_refuses_explicit_cloud_credentials(source):
    with pytest.raises(client.SafetyError):
        client.FirecrawlClient(
            client.Credentials("fc-cloud-secret", source), consumer="test", local_engine="http://127.0.0.1:3002"
        )


def test_tbs_non_string_is_safety_error():
    with pytest.raises(client.SafetyError):
        client.normalize_search_filters(tbs=7)


def test_doctor_flags_invalid_local_key(monkeypatch):
    monkeypatch.setenv("FIRECRAWL_LOCAL_API_KEY", "local-canary-prefix\x07local-canary-suffix")
    report, code = cli.doctor(offline=True, local_engine="http://127.0.0.1:3002")
    check = next(item for item in report["checks"] if item["name"] == "local-engine")
    assert check["status"] == "fail"
    assert code == 1
    dumped = json.dumps(report)
    assert "local-canary-prefix" not in dumped and "local-canary-suffix" not in dumped
