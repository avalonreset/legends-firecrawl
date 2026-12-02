from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "python")
    env.pop("FIRECRAWL_API_KEY", None)
    env["FIRECRAWL_DISABLE_USER_ENV"] = "1"
    return subprocess.run(
        [sys.executable, "-m", "legends_firecrawl.cli", *args],
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def test_version_and_routes_work_without_auth():
    version = run_cli("version")
    assert version.returncode == 0
    v_payload = json.loads(version.stdout)
    assert v_payload["kit_version"] == (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert v_payload["vendor_cli_min"] == "1.23.3"
    assert v_payload["vendor_cli_recommended"] == "1.30.0"
    routes = run_cli("routes")
    assert routes.returncode == 0
    r_payload = json.loads(routes.stdout)
    assert r_payload["vendor_cli"] == "firecrawl-cli>=1.23.3"
    assert r_payload["vendor_cli_min"] == "1.23.3"
    assert r_payload["vendor_cli_recommended"] == "1.30.0"


def test_crawl_preview_works_without_auth():
    result = run_cli("crawl-preview", "https://example.com", "--limit", "12", "--max-depth", "1")
    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["dry_run"] is True
    assert payload["limit"] == 12


def test_live_command_fails_closed_without_key():
    result = run_cli("scrape", "https://example.com")
    assert result.returncode == 2
    payload = json.loads(result.stdout)
    assert "FIRECRAWL_API_KEY" in payload["error"]
    assert "MCP" not in payload["error"]


def test_vendor_integration_installers_are_blocked():
    result = run_cli("vendor", "setup", "mcp")
    assert result.returncode == 2
    assert "blocked" in json.loads(result.stdout)["error"]


def test_product_docs_never_instruct_mcp_install():
    for path in [ROOT / "README.md", ROOT / "skills" / "cto-legends" / "SKILL.md"]:
        text = path.read_text(encoding="utf-8").lower()
        assert "install firecrawl mcp" not in text
        assert "mcp install" not in text


def test_router_native_contract_shape():
    skills = ROOT / "skills"
    assert sorted(p.name for p in skills.iterdir()) == ["cto-legends"]
    assert (skills / "cto-legends" / "SKILL.md").is_file()
    for forbidden in ("CLAUDE.md", "GEMINI.md", "LEGENDS.md", "NEXT.md",
                      "bin/setup-multi-agent.ps1", "bin/setup-multi-agent.sh",
                      "bin/install-spine.ps1"):
        assert not (ROOT / forbidden).exists(), forbidden
    assert (ROOT / ".legends-module").read_text(encoding="utf-8").strip() == "legends-firecrawl"
    assert "Agent setup (via `cto-legends`)" in (ROOT / "README.md").read_text(encoding="utf-8")


def test_doctor_accepts_router_native_checkout(monkeypatch):
    from legends_firecrawl import cli
    monkeypatch.setattr(cli, "_vendor_cli_version", lambda: ("firecrawl", cli.EXPECTED_VENDOR_CLI))
    monkeypatch.setattr(cli, "credential_status", lambda: {"present": True})
    report, code = cli.doctor(offline=True)
    assert code == 0
    assert next(x for x in report["checks"] if x["name"] == "kit-root")["status"] == "pass"


def test_doctor_rejects_wrong_module_marker(monkeypatch, tmp_path):
    from legends_firecrawl import cli
    (tmp_path / ".legends-module").write_text("unrelated-module", encoding="utf-8")
    monkeypatch.setattr(cli, "KIT_ROOT", tmp_path)
    monkeypatch.setattr(cli, "_vendor_cli_version", lambda: ("firecrawl", cli.EXPECTED_VENDOR_CLI))
    monkeypatch.setattr(cli, "credential_status", lambda: {"present": True})
    report, code = cli.doctor(offline=True)
    assert code == 1
    assert next(x for x in report["checks"] if x["name"] == "kit-root")["status"] == "fail"

def test_doctor_accepts_installed_package_without_source_recipes(monkeypatch,tmp_path):
    from legends_firecrawl import cli
    monkeypatch.setattr(cli,'KIT_ROOT',tmp_path)
    monkeypatch.setattr(cli,'_vendor_cli_version',lambda:('firecrawl',cli.EXPECTED_VENDOR_CLI))
    monkeypatch.setattr(cli,'credential_status',lambda:{'present':True})
    report,code=cli.doctor(offline=True)
    assert code==0
    layout=next(x for x in report['checks'] if x['name']=='kit-root')
    assert layout['detail']['layout']=='installed_python'
    assert layout['detail']['recipes']=='not_bundled_in_wheel'

def test_installed_package_missing_runtime_data_rejected(monkeypatch,tmp_path):
    from legends_firecrawl import cli
    monkeypatch.setattr(cli,'KIT_ROOT',tmp_path)
    monkeypatch.setattr(cli,'load_routes',lambda:{'version':'wrong'})
    assert cli._runtime_layout_check()['status']=='fail'

def test_installed_layout_does_not_hide_vendor_or_auth_failure(monkeypatch,tmp_path):
    from legends_firecrawl import cli
    monkeypatch.setattr(cli,'KIT_ROOT',tmp_path)
    monkeypatch.setattr(cli,'_vendor_cli_version',lambda:(None,None))
    monkeypatch.setattr(cli,'credential_status',lambda:{'present':False})
    report,code=cli.doctor(offline=True)
    assert code==1 and not report['ready']
    assert next(x for x in report['checks'] if x['name']=='kit-root')['status']=='pass'

def test_blocked_vendor_command_never_probes_vendor(monkeypatch,capsys):
    from legends_firecrawl import cli
    def forbidden_probe():
        raise AssertionError('must reject before vendor probe')
    monkeypatch.setattr(cli,'_vendor_cli_version',forbidden_probe)
    assert cli.main(['vendor','setup','mcp'])==2
    assert 'blocked' in json.loads(capsys.readouterr().out)['error']


def test_python_cli_routes_alexandria_subcommand_directly():
    result = run_cli("alexandria", "audit")
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["catalogCapabilities"] == 797


def test_vendor_blocks_case_insensitive_and_auth_commands(monkeypatch, capsys):
    from legends_firecrawl import cli

    monkeypatch.setattr(
        cli,
        "_vendor_cli_version",
        lambda: (_ for _ in ()).throw(AssertionError("must reject before vendor probe")),
    )
    for blocked in (
        ["vendor", "SETUP", "mcp"],
        ["vendor", "Login"],
        ["vendor", "config"],
        ["vendor", "--config=/tmp/x"],
        ["vendor", "scrape", "--config=/tmp/x"],
        ["vendor", "--auth=token"],
        ["vendor", "--mcp=true"],
        ["--allow-custom-api-url", "vendor", "--config=/tmp/x"],
    ):
        assert cli.main(blocked) == 2
        assert "blocked" in json.loads(capsys.readouterr().out)["error"]


def test_doctor_forwards_allow_custom_api_url_without_polluting_environ(monkeypatch, capsys):
    from legends_firecrawl import cli

    seen = {}

    class StubDoctorClient:
        def __init__(self, **kw):
            seen.update(kw)

        def credit_usage(self):
            return {"success": True, "data": {"remainingCredits": 100}}

    monkeypatch.delenv("FIRECRAWL_ALLOW_CUSTOM_API_URL", raising=False)
    monkeypatch.setattr(cli, "_vendor_cli_version", lambda: ("firecrawl", cli.EXPECTED_VENDOR_CLI))
    monkeypatch.setattr(cli, "credential_status", lambda: {"present": True, "source": "test", "length": 10})
    monkeypatch.setattr(cli, "FirecrawlClient", StubDoctorClient)
    assert cli.main(["--allow-custom-api-url", "doctor"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ready"] is True
    assert seen["allow_custom_api_url"] is True
    assert "FIRECRAWL_ALLOW_CUSTOM_API_URL" not in os.environ


def test_help_lists_evidence_and_alexandria():
    result = run_cli("--help")
    assert result.returncode == 0
    assert "evidence" in result.stdout
    assert "alexandria" in result.stdout

def test_doctor_vendor_cli_minimum_version_floor(monkeypatch):
    from legends_firecrawl import cli

    monkeypatch.setattr(cli, "credential_status", lambda: {"present": True, "source": "test", "length": 10})

    # Minimum floor (1.23.3) passes with below_recommended note.
    monkeypatch.setattr(cli, "_vendor_cli_version", lambda: ("firecrawl", "1.23.3"))
    report_min, code_min = cli.doctor(offline=True)
    assert code_min == 0 and report_min["ready"] is True
    vc_min = next(x for x in report_min["checks"] if x["name"] == "official-firecrawl-cli")
    assert vc_min["status"] == "pass"
    assert vc_min["detail"]["meets_floor"] is True
    assert vc_min["detail"]["below_recommended"] is True

    # Self-updated CLI versions >= 1.27.0 / 1.30.0 / 2.0.0 pass cleanly without trap.
    for ver in ("1.27.0", "1.30.0", "v1.34.2", "2.0.0"):
        monkeypatch.setattr(cli, "_vendor_cli_version", lambda v=ver: ("firecrawl", v))
        report, code = cli.doctor(offline=True)
        assert code == 0 and report["ready"] is True, f"version {ver} should pass"
        vc = next(x for x in report["checks"] if x["name"] == "official-firecrawl-cli")
        assert vc["status"] == "pass"
        assert vc["detail"]["meets_floor"] is True

    # Versions below 1.23.3 or malformed strings fail cleanly.
    for bad_ver in ("1.23.2", "1.20.0", "0.9.5", "not-a-version", None):
        monkeypatch.setattr(cli, "_vendor_cli_version", lambda v=bad_ver: ("firecrawl", v))
        report, code = cli.doctor(offline=True)
        assert code == 1 and report["ready"] is False, f"version {bad_ver} should fail"
        vc = next(x for x in report["checks"] if x["name"] == "official-firecrawl-cli")
        assert vc["status"] == "fail"
        assert vc["detail"]["meets_floor"] is False


def test_doctor_live_flag_and_offline_mutual_exclusion(monkeypatch, capsys):
    from legends_firecrawl import cli

    calls = 0

    class StubDoctorClient:
        def __init__(self, **kw):
            pass

        def credit_usage(self):
            nonlocal calls
            calls += 1
            return {"success": True, "data": {"remainingCredits": 250}}

    monkeypatch.setattr(cli, "_vendor_cli_version", lambda: ("firecrawl", cli.EXPECTED_VENDOR_CLI))
    monkeypatch.setattr(cli, "credential_status", lambda: {"present": True, "source": "test", "length": 10})
    monkeypatch.setattr(cli, "FirecrawlClient", StubDoctorClient)

    assert cli.main(["doctor", "--live"]) == 0
    out_live = json.loads(capsys.readouterr().out)
    assert out_live["ready"] is True
    assert out_live["mode"] == "live"
    assert out_live["live"]["status"] == "pass"
    assert calls == 1

    # Mutual exclusion with --offline exits 2 before running any check.
    for argv in (["doctor", "--offline", "--live"], ["doctor", "--live", "--offline"]):
        res = run_cli(*argv)
        assert res.returncode == 2
        assert "not allowed with argument" in res.stderr


def test_readme_route_count_and_evidence_examples_match_cli():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    routes = json.loads((ROOT / "python" / "legends_firecrawl" / "routes.json").read_text(encoding="utf-8"))
    route_count = len(routes["routes"])
    assert f"{route_count}-route Firecrawl v2 CLI" in readme
    assert f"routes-{route_count}%20firecrawl%20v2" in readme
    assert "15-route" not in readme
    assert "15%20firecrawl%20v2" not in readme
    assert "lfc evidence inventory ./evidence-bank" in readme
    assert "Agent setup (via `cto-legends`)" in readme

    render_cards = (ROOT / "scripts" / "render_cards.py").read_text(encoding="utf-8")
    assert f"{route_count}-route Firecrawl v2 CLI" in render_cards
    assert f'"{route_count}+114"' in render_cards
    assert "15-route" not in render_cards
    assert "15+114" not in render_cards
    for svg_name in ("slot-2-three-pillars.svg", "slot-4-serp-to-markdown.svg"):
        svg_bytes = (ROOT / "assets" / "cards" / "r1" / svg_name).read_bytes()
        assert b"\r\n" not in svg_bytes
        assert b"<text" not in svg_bytes
