# Contributing

Thanks for helping. Bug reports with exact steps are as useful as code.

```bash
git clone https://github.com/panmorphic/zulipchat-mcp.git
cd zulipchat-mcp
uv sync
uv run pytest -q
uv run ruff check . && uv run black --check . && uv run mypy src
```

The tests need no Zulip account. To try your change, run
`uv run zulipchat-mcp --zulip-config-file ~/.zuliprc` from your client, on an
organization where test messages bother nobody.

Before you open a pull request:

- Keep it to one change, with a test that fails without it.
- Use Conventional Commits (`feat:`, `fix:`, `docs:`).
- Run `uv run python scripts/tool_reference.py` and
  `uv run python scripts/sync_plugins.py` after changing a tool or the skill.
- Put no credentials, names or messages from a real organization in it.

[AGENTS.md](AGENTS.md) has the design rules and
[docs/architecture.md](docs/architecture.md) the structure. Ask in
[discussions](https://github.com/panmorphic/zulipchat-mcp/discussions) before a
large change.
