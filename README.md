# ZulipChat MCP

[![PyPI](https://img.shields.io/pypi/v/zulipchat-mcp)](https://pypi.org/project/zulipchat-mcp/)
[![CI](https://github.com/panmorphic/zulipchat-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/panmorphic/zulipchat-mcp/actions/workflows/ci.yml)
[![Python](https://img.shields.io/pypi/pyversions/zulipchat-mcp)](https://pypi.org/project/zulipchat-mcp/)
[![License](https://img.shields.io/github/license/panmorphic/zulipchat-mcp)](https://github.com/panmorphic/zulipchat-mcp/blob/main/LICENSE)
[![Glama](https://glama.ai/mcp/servers/panmorphic/zulipchat-mcp/badges/score.svg)](https://glama.ai/mcp/servers/panmorphic/zulipchat-mcp)

An [MCP](https://modelcontextprotocol.io) server that lets Claude Code, Codex,
Copilot, Cursor and other MCP clients read, search and send messages in
[Zulip](https://zulip.com). It runs on your machine and talks only to your Zulip
server.

Things to ask once it is connected:

- "What did I miss in Zulip since yesterday?"
- "Read this thread and tell me what was decided: `https://chat.example.org/#narrow/...`"
- "DM Jaime that the build is green."
- "Find where we discussed the storage migration and draft a reply."

## Set up

You need [uv](https://docs.astral.sh/uv/getting-started/installation/), which
fetches Python 3.11 or later if you lack it, and your Zulip API key: in Zulip,
open **Settings > Account & privacy > API key**, download the `zuliprc` file and
save it as `~/.zuliprc`.

**Claude Code**

```bash
claude plugin marketplace add panmorphic/zulipchat-mcp
claude plugin install zulipchat@zulipchat-mcp
```

**Codex**

```bash
codex plugin marketplace add panmorphic/zulipchat-mcp
codex plugin add zulipchat@zulipchat-mcp
```

**Copilot CLI**

```bash
copilot plugin marketplace add panmorphic/zulipchat-mcp
copilot plugin install zulipchat@zulipchat-mcp
```

**Any other client**: add this to its MCP configuration.

```json
{
  "mcpServers": {
    "zulipchat": {
      "command": "uvx",
      "args": ["zulipchat-mcp"]
    }
  }
}
```

A setup wizard checks your key and writes the configuration for Claude Desktop,
Cursor, VS Code, Gemini CLI, Windsurf, OpenCode and others:

```bash
uvx --from zulipchat-mcp zulipchat-mcp-setup
```

[Client setup](https://github.com/panmorphic/zulipchat-mcp/blob/main/docs/clients.md)
covers each client, several organizations and a second bot identity.

## Decide what it may do

The server acts as you, so choose its limits before you connect it. Add these to
the server's arguments:

| Flag | Effect |
| --- | --- |
| `--tool-profile read-only` | It can read Zulip but change nothing. |
| `--public-only` | It reads public channels only. Direct messages, private channels, drafts and files are refused. |
| `--extended-tools` | Adds scheduled messages, reminders, drafts, files, events and more to the core tools. |
| `--allow-mass-mentions` | Lets it use `@**all**` and other mentions that notify a whole channel or topic. |

Whatever the flags:

- A message to a name goes out only if the name matches exactly one person.
- A message that mentions a whole channel or topic is refused unless you allow it.
- The same message is not sent twice within two minutes.
- Text written by other people is marked as external content, so your agent can
  tell it from your instructions. This lowers the risk of prompt injection; it
  does not remove it.
- Every change is recorded in a log on your machine: when, what kind and where,
  without the message text.

The [tool list](https://github.com/panmorphic/zulipchat-mcp/blob/main/docs/tools.md)
says what each tool reads, writes or deletes, and
[Configuration](https://github.com/panmorphic/zulipchat-mcp/blob/main/docs/configuration.md)
lists every flag, including serving over HTTP.

## Talk to your coding agent from Zulip

The package also has a bridge that gives a coding agent on your machine its own
Zulip bot. You send the bot a direct message from any device, the agent works in
your repository, and it asks you in the chat before steps that need approval.

```bash
uv tool install zulipchat-mcp
zulipchat-mcp-agents add claude          # creates the bot with ~/.zuliprc
zulipchat-mcp-agents service install     # runs now and at every login
```

It works with agents that speak the
[Agent Client Protocol](https://agentclientprotocol.com), such as Claude Code,
Codex, OpenCode, Goose, Gemini CLI and PanCode. Whoever controls your Zulip
account can then run that agent, so read
[Agent bots](https://github.com/panmorphic/zulipchat-mcp/blob/main/docs/integrations/agent-bots.md)
first.

## Privacy

No telemetry. The server sends requests to your Zulip server and returns the
results to your MCP client, which passes them to the model you use. See the
[privacy policy](https://github.com/panmorphic/zulipchat-mcp/blob/main/PRIVACY.md)
and [security policy](https://github.com/panmorphic/zulipchat-mcp/blob/main/SECURITY.md).

## Help and contributing

- [Troubleshooting](https://github.com/panmorphic/zulipchat-mcp/blob/main/docs/TROUBLESHOOTING.md)
- [Issues](https://github.com/panmorphic/zulipchat-mcp/issues) and [discussions](https://github.com/panmorphic/zulipchat-mcp/discussions)
- [Contributing](https://github.com/panmorphic/zulipchat-mcp/blob/main/CONTRIBUTING.md) and [changelog](https://github.com/panmorphic/zulipchat-mcp/blob/main/CHANGELOG.md)

MIT license. A [Panmorphic](https://github.com/panmorphic) project, not affiliated
with Kandra Labs, which develops Zulip.

<!-- mcp-name: io.github.panmorphic/zulipchat-mcp -->
