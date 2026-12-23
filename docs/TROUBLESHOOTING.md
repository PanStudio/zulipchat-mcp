# Troubleshooting

**"Invalid configuration" at start.** The server found no credentials. Check that
`~/.zuliprc` exists, or name the file with an absolute `--zulip-config-file`.

**401 or "Invalid API key".** The key was reset, or belongs to another
organization than the `site` in the file. Download a new `zuliprc` from Zulip and
test it with `uvx --from zulipchat-mcp zulipchat-mcp-setup`.

**`uvx` not found.** Desktop applications often start without your shell's
`PATH`. Use the full path that `which uvx` prints.

**A tool is missing.** It may be an [extended tool](tools.md); add
`--extended-tools`. `server_info` lists what is enabled.

**`POLICY_DENIED`, `PUBLIC_ONLY` or `MASS_MENTION_BLOCKED`.** The server was
started with a limit that forbids the call. See
[Configuration](configuration.md#what-the-limits-cover).

**`AMBIGUOUS_RECIPIENT`.** Several people match the name. Nothing was sent; use
one of the listed candidates.

**`PATH_OUTSIDE_ROOT`.** `upload_file` and `download_file` stay inside the file
root, by default the directory the server started in. Set `--file-root`.

**`RATE_LIMIT_HIT`.** Wait `retry_after_seconds`. Other programs using the same
account share its limit.

**HTTP returns 401.** Send `Authorization: Bearer <token>` with the server's
token.

**An agent bot does not answer.** Only the bridge can wake an agent. Check
`zulipchat-mcp-agents service status`, and on Linux
`journalctl --user -u zulipchat-mcp-agents -f`. It hears only the bot's owner and
the IDs in `allow`, and in a channel the message must mention the bot.

**An agent bot uses the wrong model.** A conversation keeps the model it started
with. Send `/new`.

If none of this helps, open an [issue](https://github.com/panmorphic/zulipchat-mcp/issues)
with the output of `uvx zulipchat-mcp --version`, your client and its version, the
configuration without the key, and the full error.
