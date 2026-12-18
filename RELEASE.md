# Release Checklist

## Pre-Release Verification

Run from the repository root:

```bash
env/bin/python -m pip install -e ".[test,dev]"
env/bin/python -m pytest tests/ -q
env/bin/python -m ruff format --check .
env/bin/python -m ruff check .
env/bin/python -m mypy csegraph tools
env/bin/python -m compileall -q csegraph tools csegraph-vscode
env/bin/csegraph index benchmarks/fixtures/adaptive_pr --json
env/bin/python tools/run_adaptive_retrieval_benchmark.py \
  --corpus pr \
  --modes cold,warm \
  --warm-runs 2 \
  --pyright required \
  --output benchmark_results/adaptive_pr.json \
  --fail-on-gates
env/bin/python tools/run_adaptive_retrieval_benchmark.py \
  --corpus nightly \
  --modes cold,warm \
  --warm-runs 2 \
  --pyright required \
  --output benchmark_results/adaptive_nightly.json \
  --fail-on-gates
```

Run from `csegraph-vscode/`:

```bash
npm ci
npm audit --audit-level=high
npm run lint
npm run compile
npm run package
```

## Python Distribution

Build the Python artifacts from the repository root:

```bash
env/bin/python -m pip install --upgrade build
env/bin/python -m build
```

Inspect the wheel before publishing:

```bash
env/bin/python - <<'PY'
from pathlib import Path
import tomllib
import zipfile

version = tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"]
wheel = next(Path("dist").glob("csegraph-*.whl"))
with zipfile.ZipFile(wheel) as archive:
    names = archive.namelist()
    metadata_name = next(name for name in names if name.endswith(".dist-info/METADATA"))
    metadata = archive.read(metadata_name).decode()
assert any(name.startswith("csegraph/") for name in names)
assert all(
    name.startswith(("csegraph/", f"csegraph-{version}.dist-info/"))
    for name in names
)
assert "Description-Content-Type: text/markdown" in metadata
assert "CseGraph" in metadata
PY
```

Publish to PyPI only from the GitHub release workflow with trusted publishing.

## Indexing regression gate

Each release and each pull request benchmark job compares indexing speed with
the previous v2 tag (`tools/indexing_regression_gate.py`).
For each fixture, the gate times 30 cold indexes of each tree.
It runs the two trees in six alternating rounds in separate processes.
It discards two warm-up runs.
It fails when the candidate median is more than 10% above the baseline median.
The first v2 release has no earlier tag and skips the gate.

The previous gate compared one timing per fixture.
It failed 2.2.0 and 2.3.0 on noise: a fixture indexes in about 45 ms.
The same version's median varied about 20% between rounds.
Measured on an Apple M4 and GitHub `ubuntu-latest` runners (2026-12-15), the median gate:

| Comparison | Gate runs | Failed | Median ratios seen |
|---|---:|---:|---|
| 2.2.0 against itself | 20 | 0 | 0.992 to 1.038 |
| 2.2.0 against 2.3.0 (no real regression) | 10 | 0 | 0.992 to 1.015 |
| simulated 15% slowdown | 10 | 10 (19 of 20 fixtures) | 1.029 to 1.225 |
| simulated 20% slowdown | 10 | 10 (20 of 20 fixtures) | 1.186 to 1.242 |
| GitHub runner, PR #76 against v2.3.0 (same indexing code) | 5 | 0 | 0.990 to 1.050 |

Applied to the same samples, the old one-sample rule failed 3% of fixture comparisons of 2.2.0 against itself.
It caught 76% of the 15% slowdowns.
If the gate fails, run it locally against a worktree of the previous tag before changing code.
Use `git worktree add /tmp/base vX.Y.Z`, then
`python tools/indexing_regression_gate.py --baseline-root /tmp/base`.

## VS Code Extension

Build and inspect the VSIX:

```bash
cd csegraph-vscode
npm ci
npm audit --audit-level=high
npm run lint
npm run compile
npm run package
```

Install locally before publishing:

```bash
VSIX=$(python -c "import json; print('csegraph-vscode-' + json.load(open('package.json'))['version'] + '.vsix')")
code --install-extension "$VSIX" --force
code --list-extensions --show-versions | grep rishiishah.csegraph-vscode
```

Publish to the VS Code Marketplace only from the GitHub release workflow when
`VSCE_PAT` is configured.

## Post-Release Checks

- `pip install csegraph` installs the new version.
- `csegraph --help` works.
- `python -c "from csegraph import ContextService, StatusService"` works.
- Only the `csegraph` distribution is installed for this project.
- VS Code lists `rishiishah.csegraph-vscode` at the released version.
