# CseGraph for VS Code

Lightweight VS Code extension for [CseGraph](https://github.com/RishiiShah/CseGraph).
CseGraph is a code graph context engine for coding agents.
All graph logic stays in the CLI; the extension is a thin UI layer.

Current extension release: `2.3.1`, aligned with the CseGraph CLI package.

## Prerequisites

- **CseGraph CLI installed** using the
  [platform-specific instructions](../README.md#install).

## Install

Install the CLI first.
Then install the VS Code extension from the Marketplace.
Build an index in the workspace before using status, context, or graph commands.

### Marketplace

```bash
code --install-extension rishiishah.csegraph-vscode
```

Marketplace item:
[`rishiishah.csegraph-vscode`](https://marketplace.visualstudio.com/items?itemName=rishiishah.csegraph-vscode).

### Project Setup

```bash
csegraph install --platform vscode
```

This writes `.vscode/settings.json`, `tasks.json`, and `extensions.json` into
your project and merges existing config.

## First Use

Open the repository folder in VS Code.
Run **CseGraph: Build Index** from the command palette.
The index is stored at `.csegraph/index.db` inside the workspace.
Do not commit the index.

## Commands

Open the command palette (`Ctrl+Shift+P`) and type "CseGraph":

| Command | Description |
|---------|-------------|
| **Build Index** | Fresh v13 index |
| **Refresh Changed Files** | Incremental refresh |
| **Show Status** | Node/edge counts, warnings, staleness |
| **Get Context for Task** | Describe a task, get compact relevant context |
| **Inspect Symbol** | Show callers, callees, and edges for a symbol |

## Keybindings

| Shortcut | Command |
|----------|---------|
| `Ctrl+Shift+G` (`Cmd+Shift+G` on Mac) | Get Context for Task |
| `Ctrl+Shift+I` (`Cmd+Shift+I` on Mac) | Inspect Symbol |

> [!NOTE]
> With selected text, **Get Context for Task** and **Inspect Symbol** use the
> selection as their target.
> Otherwise, they use the word under the cursor.

## Right-Click Menu

Right-click in the editor to access:

- **Inspect Symbol** — opens a depth-one graph neighborhood for the selected symbol

## Status Bar

A status bar item shows the current graph state:

- `$(database) csegraph: 142 nodes, 387 edges` — healthy index
- `$(warning) csegraph: 142 nodes, 387 edges` — index has warnings (click for details)
- `csegraph: no index` — no index built yet

The status bar updates after every command and auto-refresh.

## Auto-Refresh

Auto-refresh is enabled by default.
Saving a supported file triggers `csegraph refresh` after a configurable debounce.
Supported files are `.py`, `.ts`, `.tsx`, `.js`, and `.jsx`.

## Settings

| Setting | Type | Default | Description |
|---------|------|---------|-------------|
| `csegraph.command` | string | `csegraph` | Path to the CLI executable |
| `csegraph.logCommandOutput` | boolean | `true` | Write raw CLI stdout/stderr to the CseGraph output panel |
| `csegraph.autoRefresh` | boolean | `true` | Refresh index on file save |
| `csegraph.refreshDebounce` | number | `2000` | Debounce interval in ms |
| `csegraph.statusBar` | boolean | `true` | Show status bar item |

## CLI Discovery

The extension resolves the CLI in this order:

1. **`csegraph.command` setting** — if you changed it from the default `csegraph`,
   that value is used as-is.
2. **Local virtualenv** — checks `venv/`, `.venv/`, `env/`, `.env/` inside the
   workspace root for `Scripts/csegraph.exe` (Windows) or `bin/csegraph` (Unix).
3. **System PATH** — falls back to bare `csegraph`.

The extension re-evaluates steps 2 and 3 on every command until it finds a
virtualenv binary.
Creating a venv after extension activation is then picked up automatically.

### Troubleshooting: `'csegraph' is not recognized`

Commands can fail with `'csegraph' is not recognized as an internal or external command`.
Then the extension could not find the CLI.
Common causes:

| Cause | Fix |
|-------|-----|
| **Venv has a non-standard name** (e.g. `.conda/`, `myenv/`) | Rename it to an auto-discovered name (`venv/`, `.venv/`, `env/`, `.env/`), or set `csegraph.command` to the full path. |
| **VS Code workspace root ≠ repo root** | Auto-discovery uses the active editor's workspace folder when available. Otherwise it uses the first workspace folder. Open the folder that contains the venv directly, or set `csegraph.command`. |
| **Installed globally but not on VS Code's PATH** | VS Code inherits the system PATH at launch time. If you installed `csegraph` after opening VS Code, restart VS Code. On Windows, VS Code launched from the Start Menu may not see conda/venv activations from your terminal. |
| **Installed in a conda environment** | Conda environments are not auto-discovered. Set `csegraph.command` to the full path (e.g. `C:\Users\you\miniconda3\envs\myenv\Scripts\csegraph.exe`). |

**Quick fix** — find the path and set it explicitly:

```bash
# In your terminal where csegraph works:
where csegraph        # Windows
which csegraph        # macOS / Linux
```

Then in VS Code Settings (`Ctrl+,`), set **csegraph.command** to the full path
returned above.

**Diagnostics** — open the CseGraph output panel (`View → Output → CseGraph`).
It shows `[cli]` log lines with the discovery step or failure reason.
Command output is local.
Context and inspect output can include task text, symbol names, file paths, and
selected code excerpts.
Set `csegraph.logCommandOutput` to `false` to hide raw CLI stdout/stderr in that panel.

## License

Apache License 2.0. See [LICENSE](LICENSE).
