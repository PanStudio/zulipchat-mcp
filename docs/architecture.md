# Architecture

The package has two programs. `zulipchat-mcp` is an MCP server: tools for an agent
that is already running. It never listens for messages and keeps no conversation
state. `zulipchat-mcp-agents` is the bridge: one long-running process that listens
to Zulip and starts coding agents.

```text
src/zulipchat_mcp/
├── server.py          entry point and flags
├── config.py          credentials and current identity
├── tools/             MCP tools; __init__.py is the only registry
├── core/
│   ├── client.py      Zulip calls, caches and server-version differences
│   ├── api_budget.py  the HTTP client: rate limit, safe repeats
│   ├── policy.py      limits and the change log, checked on every request
│   ├── tool_contract.py  tool profiles, errors, fencing of chat text
│   └── snapshots.py   15-second read cache
├── agents/            the bridge
├── services/          the bot message queue the bridge drains
├── integrations/      client configuration and plugins
├── skills/            the packaged skill
└── setup_wizard.py
```

## A tool call

1. FastMCP checks the arguments against the tool's schema.
2. `ToolContractMiddleware` refuses tools outside the profile.
3. The tool calls `ZulipClientWrapper`, which adapts to the server's feature level.
4. `PoliteZulipClient.do_api_query` waits if the account is low on requests and
   applies `policy.guarded`. All Zulip traffic passes here, so a rule placed here
   holds for every tool. The exception is a file download, which checks the policy
   itself.
5. `tool_contract.rendered` turns the result into one text block and puts chat
   text between external-content markers. There is no structured copy, because
   some clients show the model only that copy, without the markers.

Tools call no language model. They return compact data and the agent does the
reasoning.

## Reads

Message reads are cached for 15 seconds per account, identity and scope, in memory
and in the account's state directory. Any change made through this server expires
the cache. `fresh=true` skips it.

A search returns a window, never a complete archive. It says so, and gives a
cursor while more remains.

## Sends

A send is not repeated on its own unless the server can tell a repeat from a new
message. The bridge and MCP server otherwise report an unknown outcome instead of
guessing.

## The bridge

Each bot has a durable queue in `<name>-inbox.sqlite3`. The bridge registers a
Zulip event queue, saves each batch of events and its cursor in one transaction,
and after a queue expires fetches what it missed by message ID. An operating
system lock lets one process serve a bot. A message is `new`, then `queued` under
its conversation, then `running` for one turn, then deleted. A turn that was
running when the bridge stopped is reported and never replayed.

Conversations, sessions and open questions are in `<name>.sqlite3`. The MCP server
meets the bridge only there: `teleport_chat` binds a conversation to a session,
and `ask_owner`, which exists only inside agents the bridge starts, waits for an
answer the bridge records.

[Agent bots](integrations/agent-bots.md) describes the behavior.
