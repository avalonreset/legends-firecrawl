from __future__ import annotations

import json
from pathlib import Path

import legends_firecrawl


ROOT = Path(__file__).resolve().parents[1]


def test_version_consistency():
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    routes = json.loads((ROOT / "python" / "legends_firecrawl" / "routes.json").read_text(encoding="utf-8"))
    assert version == legends_firecrawl.__version__ == routes["version"]


def test_release_builder_is_allowlisted():
    import importlib.util

    text = (ROOT / "scripts" / "build_release.py").read_text(encoding="utf-8")
    assert "ALLOW_FILES" in text and "ALLOW_DIRS" in text
    for excluded in ("var", ".git", "dist"):
        assert f'"{excluded}"' not in text.split("ALLOW_DIRS", 1)[1].split("}", 1)[0]

    spec = importlib.util.spec_from_file_location("build_release", ROOT / "scripts" / "build_release.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    included = {p.relative_to(ROOT).as_posix() for p in mod.included_files()}
    for required in ("LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.md", "MANIFEST.in", "SECURITY.md", "CONTRIBUTING.md", "CITATION.cff"):
        assert required in included


def test_secret_files_are_not_in_source_package():
    assert not (ROOT / ".env").exists()
    assert not any(path.name.lower().endswith("credentials.json") for path in ROOT.rglob("*"))


def test_check_release_validates_nested_badge_outer_targets_and_readme_node_badge(tmp_path: Path):
    import importlib.util

    spec = importlib.util.spec_from_file_location("check_release", ROOT / "scripts" / "check_release.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    md_path = tmp_path / "README.md"
    existing_target = tmp_path / "valid.yml"
    existing_target.write_text("name: ok\n", encoding="utf-8")
    md_text = (
        "[![good](https://img.shields.io/badge/good-1-000)](valid.yml)\n"
        "[![broken](https://img.shields.io/badge/node-22%2B-000)](package.json)\n"
    )
    links = mod.extract_markdown_links(md_text)
    assert "valid.yml" in links
    assert "package.json" in links

    issues = mod.check_markdown_links(md_path, md_text, root=tmp_path)
    assert len(issues) == 1
    assert "package.json" in issues[0]

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "](package.json)" not in readme
    assert "](.github/workflows/behavior.yml)" in readme
    assert (ROOT / ".github" / "workflows" / "behavior.yml").is_file()
    assert mod.check_release() == []


def test_docs_manifest_and_readme_evergreen_hygiene():
    for rel in ("SECURITY.md", "vault/index.md", "vault/_Index.md"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "0.3.7" not in text, f"stale version 0.3.7 found in {rel}"

    manifest = (ROOT / "MANIFEST.in").read_text(encoding="utf-8")
    assert any(
        line.strip().startswith("recursive-include assets ") and "*.svg" in line
        for line in manifest.splitlines()
    )

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "Live `lfc` API operations and confirmed `lax query` runs automatically save:" in readme
