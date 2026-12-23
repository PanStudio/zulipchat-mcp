# Configuration

## Credentials

The server uses the first of these it finds:

1. `--zulip-config-file PATH`
2. `ZULIP_CONFIG_FILE`
3. `~/.zuliprc`, then `~/.config/zulip/zuliprc`
4. `ZULIP_EMAIL`, `ZULIP_API_KEY` and `ZULIP_SITE`

A file supplies its email, key and site together; variables never mix into it. A
file that cannot be read is an error, not a reason to try the next source.

A bot identity is optional: `--zulip-bot-config-file` or `ZULIP_BOT_CONFIG_FILE`,
else `ZULIP_BOT_EMAIL` and `ZULIP_BOT_API_KEY` on the same site.

A `.env` file in the working directory may supply the five credential variables
and nothing else. A `zuliprc` there is ignored unless you name it, because clients
start the server inside whatever project is open.

Restart the server after changing credentials.

## Flags

| Flag | Meaning |
| --- | --- |
| `--extended-tools` | Register every tool. Also `ZULIPCHAT_EXTENDED_TOOLS=1`. |
| `--tool-profile read-only` | List and run only tools that read. |
| `--public-only` | Read public channels only. |
| `--allow-mass-mentions` | Allow mentions that notify a whole channel or topic. |
| `--unsafe` | Allow `delete_file`. |
| `--file-root DIR` | The only directory `upload_file` may read and `download_file` may write. Also `ZULIPCHAT_FILE_ROOT`. Default: the working directory. |
| `--ephemeral-state` | Write no files: caches stay in memory and there is no change log. |
| `--debug` | Debug logging. Also `MCP_DEBUG=true`. |

## What the limits cover

They are checked on every request the server makes to Zulip, not in each tool.

`--tool-profile read-only` hides writing tools and refuses them if called
anyway.

`--public-only` refuses direct messages, private channels, drafts, scheduled
messages, reminders, files and event queues. Searches return messages from public
channels only. The agent can still see the member list, and can still send unless
you also choose the read-only profile.

Neither flag limits what your agent does outside this server. If another tool or
file gives it your API key, these limits do not apply there.

## Change log

Each request that changes something in Zulip adds a line to
`~/.local/state/zulipchat-mcp/accounts/<id>/changes.jsonl`, readable only by you.
`server_info` prints the path. A line holds the time, the request, its target and
the result. Text is replaced by its length. At 5 MB the file moves to
`changes.old.jsonl`, replacing the previous one.

## Rate limits

Zulip says in every response how many requests your account has left, and the
server slows down when few remain. If Zulip still refuses one, the tool returns
`RATE_LIMIT_HIT` with `retry_after_seconds`.

A send whose reply is lost is repeated once, only on Zulip servers that recognize
the repeat and do not post it twice (feature level 529 or later). On older servers
the tool reports the failure and you should check Zulip before sending again.

## Serving over HTTP

```bash
ZULIPCHAT_HTTP_AUTH_TOKEN=... uvx zulipchat-mcp \
  --transport http --host 0.0.0.0 --port 8000 --allowed-host mcp.example.org
```

- Any address other than loopback needs a bearer token, from `--auth-token` or
  `ZULIPCHAT_HTTP_AUTH_TOKEN`.
- Add the host name clients use with `--allowed-host`, and browser origins with
  `--allowed-origin`. Terminate TLS at a proxy.
- The token gives access to the one configured Zulip account. Run one instance
  per person.
- Tools that use local file paths and `switch_identity` are refused. Upload with
  `file_content` or `file_content_base64`, and download by URL.
- Background tasks live in the process that started them.

Print a client snippet with `zulipchat-mcp-integrate print --remote-url URL`.

## Files on disk

Everything is under `~/.local/state/zulipchat-mcp/`, or `$XDG_STATE_HOME`:
`accounts/<id>/` holds the change log and a cache of recent reads (15 seconds),
and `agents/` holds the state of the [agent bridge](integrations/agent-bots.md).
You can delete `accounts/` whenever the server is stopped.

`--enable-listener`, `--associate-existing-db` and `--mention-allow` from 0.7 are
accepted and ignored.
