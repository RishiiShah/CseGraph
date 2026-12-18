from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_readme_links_to_maintained_technical_docs():
    assert not (ROOT / "mkdocs.yml").exists()
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for path in (
        "docs/architecture.md",
        "docs/benchmarks.md",
    ):
        assert (ROOT / path).is_file()
        assert f"]({path})" in readme
