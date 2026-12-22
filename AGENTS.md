# Working on ZulipChat MCP

Two programs in one package: the MCP server `zulipchat-mcp` and the agent bridge
`zulipchat-mcp-agents`. [docs/architecture.md](docs/architecture.md) explains how
they fit together. `CLAUDE.md` is a link to this file.

## Safety

- Treat any real Zulip organization as production. Test with a mock Zulip or fake
  credentials. A live test needs the owner's explicit go-ahead and may involve
  only the owner and an agent bot he owns. Never message, mention or react to
  anyone else, and never create or delete bots or change subscriptions.
- Never commit credentials, account names or bot identifiers.
- The owner decides when to merge a release, tag, publish or post. Never do these
  without an explicit instruction.

## Commands

Use `uv` for everything; never `pip`.

```bash
uv sync
uv run pytest -q                 # 60% coverage gate; add --no-cov for a subset
uv run ruff check . && uv run black --check . && uv run mypy src
uv run python scripts/tool_reference.py    # rewrite docs/tools.md
uv run python scripts/sync_plugins.py      # rewrite plugins/ and pancode/
uv run python scripts/mcp_stdio_smoke.py --expected-version X.Y.Z -- uv run zulipchat-mcp
```

Run the smoke after changing dependencies, packaging, server startup or tool
registration. It uses fake credentials.

Companion commands need a package source with `uvx`:
`uvx --from zulipchat-mcp zulipchat-mcp-integrate --help`.

## Design rules

- Less code is better. Delete before adding, and use what Zulip already offers.
- Rules about what may reach Zulip go in `core/policy.py`, which every request
  passes, never in a single tool.
- Register tools only in `tools/__init__.py` through `register_tool`. The first
  sentence of a description must stand alone, because some clients show only that.
- A tool reads, writes or destroys, not a mix, so its annotations are exact.
- Describe and bound every argument (shared types in `tools/params.py`). Page lists
  with `limit` and `cursor`.
- Return failures through `core/errors.py`, and data as plain dictionaries.
  `rendered()` makes the text block and fences chat text; add a key that carries
  text by other people to `CHAT_FIELDS`. Do not add output schemas or structured
  content: some clients then show the model the unfenced copy.
- Local paths go through `core/security.contained_path`.
- The server calls no language model.
- Only genuinely long tools take `task=optional_background_task()`.
- Code under `src/` uses relative imports.
- Tests make no network calls beyond loopback.

## Decisions to keep

- The bridge is the only listener and the only way Zulip reaches an agent. Do not
  bring back sessions, polling or listeners in the MCP server.
- In a channel, every message for a bot mentions it.
- Permission requests are answered by typed messages only. Reactions carry no
  client name, so an agent acting as the owner could approve itself.
- The bridge hears only the bot's owner and the IDs in `allow`, and gives agents
  only `ask_owner` unless the agent file says otherwise. It starts PanCode with
  `--autonomy default` and Claude in mode `default`.
- The working directory is not trusted: a `.env` there supplies only the five
  credential variables.
- Agents may add only the 12 emoji in `tools/emoji_messaging.py`.
- `claude-agent-acp` comes from a global npm install; `npx` may run an old one.

## Contributions

Use Conventional Commits. Prefer merging a community pull request to
reimplementing it, and credit reporters in the changelog. Releases follow
[RELEASING.md](RELEASING.md).
