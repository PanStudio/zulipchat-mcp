# Privacy Policy

**Last updated:** December 2026

## Overview

ZulipChat MCP Server ("the Server") is an open-source Model Context Protocol server that enables AI assistants to interact with Zulip Chat workspaces. This privacy policy explains how the Server handles your data.

## Data Collection

**The Server does not collect any data.**

- No telemetry or analytics
- No usage tracking
- No error reporting to external services
- No data transmitted to the developers

## Data Flow

The Server only communicates with:

1. **Your Zulip Instance**: Using credentials you provide (API key, email, site URL)
2. **Your AI Client**: The MCP client you use (Claude Desktop, Claude Code, Cursor, etc.)

The Server connects directly to your Zulip server. What a tool returns goes to your AI client, which normally sends it to the model provider you use; that provider's terms apply to it. `--public-only` keeps direct messages, private channels and files out of what tools return.

## Credential Handling

- Credentials are provided by you via configuration files (`~/.zuliprc`) or environment variables
- Credentials are only used to authenticate with your Zulip server
- Credentials are never logged, stored persistently by the Server, or transmitted elsewhere

## Local Storage

The Server may create local files for:

- **Read caches**: Recent Zulip API responses, kept for performance in `$XDG_STATE_HOME/zulipchat-mcp/accounts/<fingerprint>/cache` (normally under `~/.local/state/`). `--ephemeral-state` keeps them in memory instead.
- **Change log**: One line for each change the Server makes in Zulip, in `$XDG_STATE_HOME/zulipchat-mcp/accounts/<fingerprint>/changes.jsonl`, readable only by you. It holds the time, the kind of change, its target and the result; message text is replaced by its length. `--ephemeral-state` turns it off.
- **Agent bridge state**: If you run `zulipchat-mcp-agents`, it keeps conversation bindings and a rolling inbox of messages sent to each agent bot in `$XDG_STATE_HOME/zulipchat-mcp/agents/`. Inbox messages are removed once handled and kept at most 30 days.
- **Logs**: Written to standard error, where your AI client may save them

You can delete these files at any time without affecting the Server's core functionality.

## Third-Party Services

The Server uses no analytics, advertising or data collection service.

## Open Source

This Server is fully open source under the MIT License. You can audit the complete source code at:
https://github.com/panmorphic/zulipchat-mcp

## Children's Privacy

This Server is a developer tool and is not intended for use by children under 13.

## Changes to This Policy

We may update this policy as the Server evolves. Changes will be documented in the repository's commit history and release notes.

## Contact

For privacy concerns or questions:
- GitHub Issues: https://github.com/panmorphic/zulipchat-mcp/issues
- Private security reports: https://github.com/panmorphic/zulipchat-mcp/security/advisories/new
