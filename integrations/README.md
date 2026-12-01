# Integration Packages

This directory contains ready-to-use integration templates for major MCP clients.

Each package includes:

- `package-metadata.json`: description, icon metadata, category tags, docs links
- Client-specific config template(s)
- Optional install helper script

The templates carry no copy of the `zulipchat` Agent Skill. Its one checked-in
copy outside the package is the repository's Agent Plugin, `pancode/` at the
root. To get native configuration with the skill for Claude Code, Codex,
OpenCode, Copilot CLI, VS Code, Antigravity CLI or PanCode, export it:

```bash
uvx --from zulipchat-mcp zulipchat-mcp-integrate export --client claude-code \
  --output-dir /absolute/path/to/project --zulip-config-file ~/.zuliprc
```

`portable/` holds the Agent Plugins 1.0.0 manifest and MCP declaration. See the
[support matrix](../docs/integrations/agent-skills.md) for host-specific activation
and the distinction between plugin content and MCP execution trust.

## Clients

- `claude-code/`
- `codex/`
- `opencode/`
- `vscode-copilot/`
- `generic/` (also Cursor, Windsurf, Gemini CLI and Antigravity, which read the
  same `mcpServers` shape)
- `copilot-cli/`
- `antigravity-cli/`
- `pancode/` (the PanCode host template; the Agent Plugin is `pancode/` at the
  repository root)
- `portable/`

## Common runtime command

```bash
uvx zulipchat-mcp@0.8.3 --zulip-config-file ~/.zuliprc
```
