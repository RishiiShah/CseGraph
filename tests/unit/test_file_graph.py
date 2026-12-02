from __future__ import annotations

from pathlib import Path

from csegraph._core.index.repository import ProjectIndex
from csegraph._core.index.services import IndexService, RefreshService
from csegraph._core.retrieval.file_graph import file_impact, pack_files


def _project(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "b.py").write_text("def helper():\n    return 1\n")
    (repo / "a.py").write_text("from b import helper\n\ndef entry():\n    return helper()\n")
    (repo / "c.py").write_text("import a\n\ndef outer():\n    return a.entry()\n")
    (repo / "lone.py").write_text("def solo():\n    return 3\n")
    db = str(repo / ".csegraph" / "index.db")
    IndexService(db).index(repo)
    return repo, db


def _file_id(index: ProjectIndex, path: str) -> str:
    return str(index.conn.execute("SELECT id FROM files WHERE path = ?", (path,)).fetchone()[0])


def _edges(index: ProjectIndex) -> set[tuple[str, str, str]]:
    rows = index.conn.execute(
        """
        SELECT fs.path, ft.path, e.relation
        FROM file_edges AS e
        JOIN files AS fs ON fs.id = e.source_file_id
        JOIN files AS ft ON ft.id = e.target_file_id
        """
    ).fetchall()
    return {(str(a), str(b), str(c)) for a, b, c in rows}


def test_file_edges_connect_files_without_self_loops(tmp_path: Path):
    _, db = _project(tmp_path)
    index = ProjectIndex(db)
    try:
        edges = _edges(index)
    finally:
        index.close()
    assert ("a.py", "b.py", "imports") in edges or ("a.py", "b.py", "calls") in edges
    assert any(source == "c.py" and target == "a.py" for source, target, _ in edges)
    assert not any(source == target for source, target, _ in edges)
    assert not any("lone.py" in (source, target) for source, target, _ in edges)


def test_file_impact_walks_dependents_by_file_distance(tmp_path: Path):
    _, db = _project(tmp_path)
    index = ProjectIndex(db)
    try:
        hits = file_impact(index, [_file_id(index, "b.py")], depth=2)
    finally:
        index.close()
    by_path = {hit.path: hit for hit in hits}
    assert by_path["b.py"].distance == 0 and by_path["b.py"].role == "changed"
    assert by_path["a.py"].distance == 1 and by_path["a.py"].role == "dependent"
    assert by_path["c.py"].distance == 2 and by_path["c.py"].role == "dependent"
    assert "lone.py" not in by_path
    assert [hit.path for hit in hits][0] == "b.py"


def test_file_impact_depth_zero_returns_only_seeds(tmp_path: Path):
    _, db = _project(tmp_path)
    index = ProjectIndex(db)
    try:
        hits = file_impact(index, [_file_id(index, "b.py")], depth=0)
    finally:
        index.close()
    assert [hit.path for hit in hits] == ["b.py"]


def test_file_impact_mixed_direction_is_related_not_dependent(tmp_path: Path):
    repo, db = _project(tmp_path)
    (repo / "sibling.py").write_text("from b import helper\n")
    RefreshService(db).refresh()
    index = ProjectIndex(db)
    try:
        hits = file_impact(index, [_file_id(index, "a.py")], depth=2)
    finally:
        index.close()
    assert next(hit for hit in hits if hit.path == "sibling.py").role == "related"


def test_pack_files_covers_every_candidate_and_upgrades_by_role(tmp_path: Path):
    repo, db = _project(tmp_path)
    index = ProjectIndex(db)
    try:
        hits = file_impact(index, [_file_id(index, "b.py")], depth=2)
        full = pack_files(repo, hits, token_budget=10_000, index=index)
        tight = pack_files(repo, hits, token_budget=20, index=index)
    finally:
        index.close()

    assert full["status"] == "ready"
    by_path = {entry["path"]: entry for entry in full["files"]}
    assert by_path["b.py"]["form"] == "code"
    assert "def helper():" in by_path["b.py"]["code"]
    # Dependents get outlines, not bodies, while the budget allows.
    assert by_path["a.py"]["form"] == "outline"
    assert [item["name"] for item in by_path["a.py"]["outline"]] == ["entry"]
    assert full["references"] == []

    # Coverage holds before depth: every candidate appears as a file or a reference.
    assert tight["tokens"] <= 20
    covered = {entry["path"] for entry in tight["files"]} | {
        line.split(" ", 1)[0] for line in tight["references"]
    }
    omitted = {item["path"] for item in tight["omitted"]}
    assert covered | omitted == {"b.py", "a.py", "c.py"}
    assert tight["status"] == "partial"
    assert tight["forms"] == {
        "code": sum(item["form"] == "code" for item in tight["files"]),
        "outline": sum(item["form"] == "outline" for item in tight["files"]),
        "reference": len(tight["references"]),
    }


def test_refresh_rebuilds_file_edges_after_import_removed(tmp_path: Path):
    repo, db = _project(tmp_path)
    (repo / "a.py").write_text("def entry():\n    return 0\n")
    RefreshService(db).refresh()
    index = ProjectIndex(db)
    try:
        edges = _edges(index)
    finally:
        index.close()
    assert ("a.py", "b.py", "imports") not in edges
    assert ("a.py", "b.py", "calls") not in edges
    assert any(source == "c.py" and target == "a.py" for source, target, _ in edges)


def test_named_test_file_links_module_without_import(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "pkg" / "widget.py").write_text("def build():\n    return 1\n")
    (repo / "tests" / "test_widget.py").write_text(
        "import subprocess\n\ndef test_cli():\n    subprocess.run(['tool', 'widget'])\n"
    )
    db = str(repo / ".csegraph" / "index.db")
    IndexService(db).index(repo)
    index = ProjectIndex(db)
    try:
        widget = _file_id(index, "pkg/widget.py")
        hits = file_impact(index, [widget], depth=1)
        relations = {(hit.path, role) for hit in hits for role in [hit.role]}
        test_hit = next(hit for hit in hits if hit.path == "tests/test_widget.py")
    finally:
        index.close()
    assert test_hit.role == "dependent"
    assert "named_test" in test_hit.relations
    assert ("tests/test_widget.py", "dependent") in relations


def test_test_text_mentioning_module_links_it_without_name_or_import(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "pkg" / "hooks.py").write_text("def install():\n    return 1\n")
    (repo / "tests" / "test_integration.py").write_text(
        "import subprocess\n\ndef test_install():\n"
        "    subprocess.run(['python', '-m', 'pkg.hooks'])\n"
        "    assert 'pkg/hooks.py' in open('x').read()\n"
    )
    db = str(repo / ".csegraph" / "index.db")
    IndexService(db).index(repo)
    index = ProjectIndex(db)
    try:
        hits = file_impact(index, [_file_id(index, "pkg/hooks.py")], depth=1)
        mention = index.conn.execute(
            "SELECT weight FROM file_edges WHERE relation = 'mentions'"
        ).fetchone()
    finally:
        index.close()
    test_hit = next(hit for hit in hits if hit.path == "tests/test_integration.py")
    assert test_hit.role == "dependent"
    assert "mentions" in test_hit.relations
    assert mention is not None and mention[0] == 2


def _named_test_edges(tmp_path: Path, files: dict[str, str]) -> set[tuple[str, str]]:
    repo = tmp_path / "repo"
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)
    db = str(repo / ".csegraph" / "index.db")
    IndexService(db).index(repo)
    index = ProjectIndex(db)
    try:
        return {(s, t) for s, t, relation in _edges(index) if relation == "named_test"}
    finally:
        index.close()


def test_named_test_prefers_module_in_matching_directory(tmp_path: Path):
    edges = _named_test_edges(
        tmp_path,
        {
            "alpha/utils.py": "A = 1\n",
            "beta/utils.py": "B = 1\n",
            "tests/alpha/test_utils.py": "def test_a():\n    pass\n",
        },
    )
    assert edges == {("tests/alpha/test_utils.py", "alpha/utils.py")}


def test_named_test_skips_ambiguous_basename(tmp_path: Path):
    edges = _named_test_edges(
        tmp_path,
        {
            "alpha/utils.py": "A = 1\n",
            "beta/utils.py": "B = 1\n",
            "tests/test_utils.py": "def test_a():\n    pass\n",
        },
    )
    assert edges == set()
