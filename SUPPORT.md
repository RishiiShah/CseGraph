# Support

## Where to Ask

- Open a GitHub issue for usage questions and reproducible bugs.
- Use GitHub Security Advisories for security vulnerabilities.
  Do not open a public issue for exploitable vulnerabilities.
- Open an issue before a large pull request for a design change or new public surface.

## Supported Scope

The supported public project is:

- The `csegraph` Python distribution.
- The `csegraph` CLI.
- The public `import csegraph` facade.
- The MCP server exposed by `csegraph serve`.
- The VS Code extension source in `csegraph-vscode/`.

Private modules under `csegraph._core` and `csegraph._cli` may change without
compatibility guarantees.

## Before Opening an Issue

Include:

- CseGraph version:
  `python -c "import csegraph; print(csegraph.__version__)"`.
- Python version and operating system.
- Installation method.
- The command you ran and the full error output.
- Whether the repository has an existing `.csegraph/index.db`.
- A small reproduction repository or file snippet when possible.

Keep generated local files out of issues unless their exact contents are needed.
Examples include `.csegraph/`, `.scratch/`, `.agents/`, `.codex/`, `.claude/`,
`.vscode/`, `.cursor/`, `.gemini/`, `.kiro/`, and `.mcp.json`.
