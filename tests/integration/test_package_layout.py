import json
import os
import re
import subprocess
import sys
import sysconfig
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib


CORE_RUNTIME_DEPENDENCIES = ["mcp>=1.0.0,<2", "tiktoken>=0.13,<1"]


CORE_LANGUAGE_DEPENDENCIES = [
    "tree-sitter>=0.23",
    "tree-sitter-python>=0.23",
    "tree-sitter-typescript>=0.23",
    "tree-sitter-javascript>=0.23",
    "tree-sitter-rust>=0.23",
    "tree-sitter-java>=0.23",
    "tree-sitter-go>=0.23",
]


def _pyproject_data(path: Path) -> dict:
    pyproject = path / "pyproject.toml"
    with pyproject.open("rb") as fh:
        return tomllib.load(fh)


def _project_metadata(path: Path) -> dict:
    return _pyproject_data(path)["project"]


def _offline_pip_env() -> dict:
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    return env


def _create_test_venv(path: Path) -> None:
    subprocess.run([sys.executable, "-m", "venv", str(path)], check=True)
    child_site_packages = Path(
        subprocess.check_output(
            [
                str(
                    path
                    / ("Scripts" if sys.platform.startswith("win") else "bin")
                    / ("python.exe" if sys.platform.startswith("win") else "python")
                ),
                "-c",
                "import sysconfig; print(sysconfig.get_path('purelib'))",
            ],
            text=True,
        ).strip()
    )
    parent_site_packages = Path(sysconfig.get_path("purelib"))
    excluded_prefixes = (
        "pip",
        "csegraph",
        "csegraph_",
        "__editable__.csegraph",
        "__editable___csegraph",
    )
    for entry in parent_site_packages.iterdir():
        if entry.name.startswith(excluded_prefixes):
            continue
        target = child_site_packages / entry.name
        if target.exists():
            continue
        target.symlink_to(entry, target_is_directory=entry.is_dir())


def test_one_distribution_package_layout_and_versions():
    repo_root = Path(__file__).resolve().parents[2]

    pyproject = _pyproject_data(repo_root)
    root_project = pyproject["project"]

    assert root_project["name"] == "csegraph"
    assert root_project["version"] == "2.1.1"
    assert root_project["readme"] == "README.md"
    assert root_project["requires-python"] == ">=3.10"
    assert root_project["dependencies"] == CORE_RUNTIME_DEPENDENCIES + CORE_LANGUAGE_DEPENDENCIES
    optional_deps = root_project.get("optional-dependencies", {})
    assert set(optional_deps) == {"test", "dev"}
    assert all("watchfiles" not in dependency for dependency in optional_deps["dev"])
    assert "context engine" in root_project["description"]
    assert root_project["scripts"] == {"csegraph": "csegraph._cli.main:main"}
    classifiers = set(root_project["classifiers"])
    assert "Typing :: Typed" in classifiers
    assert {
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
        "Programming Language :: Python :: 3.13",
        "Programming Language :: Python :: 3.14",
    }.issubset(classifiers)
    assert pyproject["tool"]["setuptools"]["package-data"]["csegraph"] == ["py.typed"]
    assert root_project["urls"] == {
        "Repository": "https://github.com/RishiiShah/CseGraph",
        "Issues": "https://github.com/RishiiShah/CseGraph/issues",
        "Documentation": "https://github.com/RishiiShah/CseGraph#readme",
        "Changelog": "https://github.com/RishiiShah/CseGraph/blob/main/CHANGELOG.md",
    }

    assert (repo_root / "csegraph" / "__init__.py").exists()
    assert (repo_root / "csegraph" / "py.typed").read_text(encoding="utf-8") == ""
    assert (repo_root / "csegraph" / "_core" / "__init__.py").exists()
    assert (repo_root / "csegraph" / "_cli" / "__init__.py").exists()
    assert (repo_root / "csegraph-vscode" / "package.json").exists()
    assert not (repo_root / "csegraph._core").exists()


def test_contributor_setup_uses_declared_extras_and_public_commands():
    from csegraph._cli.main import PUBLIC_COMMANDS

    repo_root = Path(__file__).resolve().parents[2]
    project = _project_metadata(repo_root)
    contributing = (repo_root / "CONTRIBUTING.md").read_text(encoding="utf-8")
    setup_groups = {
        group.strip()
        for raw_groups in re.findall(r"\.\[([^\]]+)\]", contributing)
        for group in raw_groups.split(",")
    }
    declared_groups = set(project.get("optional-dependencies", {}))

    assert setup_groups <= declared_groups

    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    for command in PUBLIC_COMMANDS:
        assert f"`csegraph {command}`" in readme


def test_root_install_exposes_cli_sdk_and_private_modules(tmp_path):
    repo_root = Path(__file__).resolve().parents[2]
    venv = tmp_path / "v"
    _create_test_venv(venv)
    bin_dir = venv / ("Scripts" if sys.platform.startswith("win") else "bin")
    pip = bin_dir / ("pip.exe" if sys.platform.startswith("win") else "pip")
    python = bin_dir / ("python.exe" if sys.platform.startswith("win") else "python")
    csegraph_bin = bin_dir / ("csegraph.exe" if sys.platform.startswith("win") else "csegraph")

    subprocess.run(
        [
            str(pip),
            "install",
            "--quiet",
            "--no-index",
            "--no-build-isolation",
            "--no-deps",
            "-e",
            str(repo_root),
        ],
        check=True,
        env=_offline_pip_env(),
    )
    import_check = subprocess.run(
        [
            str(python),
            "-c",
            (
                "import importlib.util; "
                "import csegraph; "
                "import csegraph._core; "
                "import csegraph._cli; "
                "from csegraph import ContextService, StatusResult, StatusService; "
                "assert ContextService is not None; "
                "assert StatusService is not None; "
                "assert StatusResult is not None; "
                "assert importlib.util.find_spec('csegraph.languages') is None"
            ),
        ],
        check=True,
        capture_output=True,
        env=_offline_pip_env(),
        text=True,
    )
    assert import_check.returncode == 0

    help_proc = subprocess.run(
        [str(csegraph_bin), "--help"],
        check=True,
        capture_output=True,
        env=_offline_pip_env(),
        text=True,
    )
    assert "usage: csegraph" in help_proc.stdout

    base_commands = [
        "index",
        "refresh",
        "context",
        "graph",
        "path",
        "status",
        "doctor",
        "install",
        "serve",
    ]
    for command in base_commands:
        proc = subprocess.run(
            [str(csegraph_bin), command, "--help"],
            check=True,
            capture_output=True,
            env=_offline_pip_env(),
            text=True,
        )
        assert f"usage: csegraph {command}" in proc.stdout


def test_private_core_module_entrypoint_points_to_public_cli(tmp_path):
    repo_root = Path(__file__).resolve().parents[2]
    venv = tmp_path / "v"
    _create_test_venv(venv)
    bin_dir = venv / ("Scripts" if sys.platform.startswith("win") else "bin")
    pip = bin_dir / ("pip.exe" if sys.platform.startswith("win") else "pip")
    python = bin_dir / ("python.exe" if sys.platform.startswith("win") else "python")

    subprocess.run(
        [
            str(pip),
            "install",
            "--quiet",
            "--no-index",
            "--no-build-isolation",
            "--no-deps",
            "-e",
            str(repo_root),
        ],
        check=True,
        env=_offline_pip_env(),
    )

    proc = subprocess.run(
        [str(python), "-m", "csegraph._core"],
        capture_output=True,
        env=_offline_pip_env(),
        text=True,
    )

    assert proc.returncode == 1
    assert "python -m csegraph._core` is not the CLI" in proc.stderr
    assert "pip install csegraph" in proc.stderr
    assert "python -m csegraph._cli <command>" in proc.stderr


def test_sdk_exports_minimal_context_engine_facade():
    import csegraph
    import csegraph._core as core

    sdk_all = set(csegraph.__all__)
    expected = {
        "__version__",
        "ContextRequest",
        "ContextResponse",
        "ContextSlice",
        "ContextStatus",
        "ContextTarget",
        "ContextService",
        "GraphQueryService",
        "GraphResult",
        "IndexRequiredError",
        "IndexResult",
        "IndexService",
        "MinimalResult",
        "MinimalService",
        "PathResult",
        "RefreshResult",
        "RefreshService",
        "StatusResult",
        "StatusService",
        "to_dict",
    }

    assert sdk_all == expected

    for name in sorted(sdk_all):
        if name == "__version__":
            continue
        assert getattr(csegraph, name) is getattr(core, name), (
            f"SDK re-export {name} is not the same object as core"
        )


def test_sdk_import_does_not_load_runtime_subsystems():
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; import csegraph; "
                "loaded = sorted(name for name in sys.modules if name.startswith('csegraph.')); "
                "assert loaded == [], loaded"
            ),
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    assert proc.returncode == 0


def test_index_required_error_has_typed_continuation():
    from csegraph import IndexRequiredError

    error = IndexRequiredError()

    assert error.error_code == "index_required"
    assert error.to_payload()["next"] == {
        "tool": "csegraph_index",
        "reason": "Build a fresh index before retrying this operation.",
    }


def test_removed_subsystems_are_not_packaged():
    import importlib.util

    for module in (
        "csegraph._core.benchmark",
        "csegraph._core.graph.embeddings",
        "csegraph._core.graph.review_questions",
        "csegraph._core.postprocess",
        "csegraph._core.server.session",
        "csegraph._core.watch",
    ):
        assert importlib.util.find_spec(module) is None


def test_source_first_package_guard():
    repo_root = Path(__file__).resolve().parents[2]
    publishable_pyprojects = sorted(
        path.relative_to(repo_root).as_posix()
        for path in repo_root.rglob("pyproject.toml")
        if "csegraph-vscode" not in path.relative_to(repo_root).as_posix()
        and ".scratch/" not in path.relative_to(repo_root).as_posix()
        and not path.relative_to(repo_root).as_posix().startswith("sandbox/")
    )
    assert publishable_pyprojects == ["pyproject.toml"]

    tracked = subprocess.check_output(
        ["git", "-C", str(repo_root), "ls-files"],
        text=True,
    ).splitlines()
    forbidden_suffixes = (
        ".egg-info/PKG-INFO",
        ".egg-info/SOURCES.txt",
        ".pyc",
        ".pyo",
        ".db",
        ".sqlite",
        ".vsix",
    )
    forbidden_prefixes = (
        ".cursor/",
        ".csegraph/",
        ".gemini/",
        ".kiro/",
        ".scratch/",
        ".vscode/",
        "build/",
        "csegraph-vscode/node_modules/",
        "csegraph-vscode/out/",
        "dist/",
    )
    forbidden_exact = {
        "build.py",
        "scripts/verify_binary.py",
    }
    violations = [
        path
        for path in tracked
        if (repo_root / path).exists()
        and (
            path in forbidden_exact
            or path.startswith(forbidden_prefixes)
            or path.endswith(forbidden_suffixes)
        )
    ]
    assert violations == []


def test_release_hardening_files_and_vscode_audit_override():
    repo_root = Path(__file__).resolve().parents[2]

    expected_files = [
        ".github/workflows/ci.yml",
        ".github/workflows/release.yml",
        "SECURITY.md",
        "CODE_OF_CONDUCT.md",
        "CONTRIBUTING.md",
        "CHANGELOG.md",
        "RELEASE.md",
        "SUPPORT.md",
        "README.md",
        "docs/architecture.md",
        "docs/benchmarks.md",
    ]
    for rel_path in expected_files:
        assert (repo_root / rel_path).exists(), rel_path

    ci_workflow = (repo_root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "      - feature/**" in ci_workflow
    assert (
        "      - name: Run MCP install smoke tests\n"
        "        shell: bash\n"
        "        run: |\n"
        "          python -m pytest "
        "\\"
    ) in ci_workflow
    assert ci_workflow.count("- name: Install ripgrep") == 2

    package_json = json.loads((repo_root / "csegraph-vscode" / "package.json").read_text())
    assert package_json["overrides"]["tmp"] == "^0.2.6"
    assert package_json["overrides"]["@vscode/vsce"]["minimatch"] == "^11.0.1"

    lock = json.loads((repo_root / "csegraph-vscode" / "package-lock.json").read_text())
    # vsce 4.x no longer pulls in tmp, so the entry may be absent.
    # When present, it must meet the audit floor.
    tmp_entry = lock["packages"].get("node_modules/tmp")
    if tmp_entry is not None:
        major, minor, patch = (int(part) for part in tmp_entry["version"].split("."))
        assert (major, minor, patch) >= (0, 2, 6)
    minimatch_version = lock["packages"]["node_modules/minimatch"]["version"]
    assert int(minimatch_version.split(".")[0]) >= 11


def test_release_workflow_uses_shared_nightly_corpus_and_v2_baseline():
    repo_root = Path(__file__).resolve().parents[2]
    workflow = (repo_root / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    nightly = (repo_root / ".github" / "workflows" / "adaptive-nightly.yml").read_text(
        encoding="utf-8"
    )

    assert "historical baseline" in workflow
    assert "historical_tags" in workflow
    assert "--corpus nightly" in workflow
    assert "- name: Install ripgrep" in workflow
    assert "- name: Install ripgrep" in nightly
