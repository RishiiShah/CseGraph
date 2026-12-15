import os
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
