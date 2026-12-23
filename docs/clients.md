# Client setup

Every client runs the same command, `uvx zulipchat-mcp`. The server reads
`~/.zuliprc`, or the file you name with `--zulip-config-file`. Use an absolute
path there; many clients do not expand `~`.

After connecting, ask your agent to call `server_info`. It shows the account,
the limits and the enabled tools.

## Plugins

Claude Code, Codex and Copilot CLI can install the server together with a skill
that teaches the agent to use it. The commands are in the
[README](../README.md#set-up). The plugin pins one server version; update the
plugin to update the server.

To pass flags such as `--public-only`, add the server yourself instead of
installing the plugin:

```bash
claude mcp add zulipchat -- uvx zulipchat-mcp --public-only
codex mcp add zulipchat -- uvx zulipchat-mcp --public-only
copilot mcp add zulipchat -- uvx zulipchat-mcp --public-only
```

## Upgrading

`uvx zulipchat-mcp@latest --version`, `uv tool upgrade --python 3.12
zulipchat-mcp` or `pip install --upgrade zulipchat-mcp`, depending on how you
installed it. If your client's configuration names a version, such as
`zulipchat-mcp@0.8.3`, change it there too. The
[changelog](../CHANGELOG.md) says what changed.

## Configuration files

| Client | File | Shape |
| --- | --- | --- |
| Claude Desktop | `claude_desktop_config.json` (Settings > Developer) | `mcpServers` |
| Cursor | `~/.cursor/mcp.json` | `mcpServers` |
| Windsurf | `~/.codeium/windsurf/mcp_config.json` | `mcpServers` |
| Gemini CLI | `~/.gemini/settings.json` | `mcpServers` |
| Antigravity | `~/.gemini/antigravity/mcp_config.json` | `mcpServers` |
| VS Code | `.vscode/mcp.json` | `servers`, with `"type": "stdio"` |
| OpenCode | `~/.config/opencode/opencode.json` | `mcp` |
| Codex | `~/.codex/config.toml` | `[mcp_servers.zulipchat]` |

Print the exact snippet for a client:

```bash
uvx --from zulipchat-mcp zulipchat-mcp-integrate print --client cursor \
  --zulip-config-file /home/you/.zuliprc
```

`zulipchat-mcp-integrate list` names the clients. The setup wizard,
`uvx --from zulipchat-mcp zulipchat-mcp-setup`, checks your key first and offers
to write the file, keeping a backup.

If a desktop application reports that `uvx` is not found, give the full path
that `which uvx` prints. The wizard does this for you.

## A project's own configuration

`export` writes the server declaration and the skill into a project. It merges
with an existing configuration and refuses to replace a different `zulipchat`
entry without `--force`:

```bash
uvx --from zulipchat-mcp zulipchat-mcp-integrate export --client claude-code \
  --output-dir /path/to/project --zulip-config-file /home/you/.zuliprc
```

`--mode plugin` writes a plugin directory instead. [PanCode](integrations/pancode.md)
has its own page.

## Several organizations

One server process serves one organization. Run one per organization, each with
its own name and `zuliprc`:

```bash
claude mcp add zulipchat-acme -- uvx zulipchat-mcp --zulip-config-file /home/you/.zuliprc-acme
claude mcp add zulipchat-lab -- uvx zulipchat-mcp --zulip-config-file /home/you/.zuliprc-lab
```

`print` and `export` take `--server-id zulipchat-acme` for the same purpose.

## Posting as a bot

Add a bot's `zuliprc` and the agent can choose who speaks:

```bash
uvx zulipchat-mcp --zulip-bot-config-file /home/you/.zuliprc-bot
```

Messages still go out as you by default. `send_message(as_bot=true)` sends one as
the bot, and `switch_identity` changes the default.
