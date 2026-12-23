"""What this process may do in Zulip, checked on every request.

PoliteZulipClient asks here before and after each API call, so the rules hold
for every tool, including ones added later.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..utils.logging import get_logger

logger = get_logger(__name__)

Query = Callable[..., dict[str, Any]]

# Zulip's channel and topic wildcards. A code block is no exception: a spoiler
# or an unclosed fence looks like one and still notifies.
_MASS_MENTION = re.compile(r"@\*\*(?:all|everyone|channel|stream|topic)\*\*", re.I)
_SENDS = re.compile(r"(?:messages|scheduled_messages)(?:/\d+)?")
_MESSAGE = re.compile(r"messages/(\d+)(?:/(?:history|read_receipts))?")
_CHANNEL = re.compile(r"streams/(\d+)(?:/members)?|users/me/(\d+)/topics")
# Reads that show no message, file or channel.
_OPEN_READS = re.compile(
    r"server_settings|get_stream_id|users/me|users(?:/(?!me/).+)?"
    r"|realm/presence|user_groups(?:/.+)?"
)
_PUBLIC = {"operator": "channels", "operand": "public"}
# Writes that change nothing anyone would look for later.
_TRANSIENT = re.compile(r"typing|register|events|users/me/presence")
_TEXT_FIELDS = {"content", "draft", "drafts", "note", "status_text"}
CHANGE_LOG_BYTES = 5_000_000


@dataclass
class Policy:
    allow_mass_mentions: bool = False
    public_only: bool = False
    change_log: Path | None = None


policy = Policy()


def changes_content(endpoint: str) -> bool:
    """Whether a write here changes messages, settings or files."""
    return not _TRANSIENT.fullmatch(endpoint)


def _refusal(code: str, message: str) -> dict[str, Any]:
    return {"result": "error", "code": code, "msg": message}


def guarded(
    query: Query, method: str, endpoint: str, request: Mapping[str, Any]
) -> dict[str, Any]:
    """Run one API request under the policy. query(method, endpoint, request)."""
    if method == "GET":
        if policy.public_only:
            return _read_public(query, endpoint, request)
        return query(method, endpoint, request)
    if (
        not policy.allow_mass_mentions
        and _SENDS.fullmatch(endpoint)
        and _MASS_MENTION.search(str(request.get("content") or ""))
    ):
        return _refusal(
            "MASS_MENTION_BLOCKED",
            "Nothing was sent: the text mentions a whole channel or topic. Write "
            "@_**all** to name it without notifying, or ask the owner to start "
            "the server with --allow-mass-mentions.",
        )
    if policy.public_only and endpoint == "register":
        return _refusal("PUBLIC_ONLY", "Event queues carry private messages.")
    result: dict[str, Any] = {"result": "unknown"}
    try:
        result = query(method, endpoint, request)
        return result
    finally:  # an exception leaves the outcome unknown, which is worth a line
        if policy.change_log and changes_content(endpoint):
            _log(policy.change_log, method, endpoint, request, result)


def _read_public(
    query: Query, endpoint: str, request: Mapping[str, Any]
) -> dict[str, Any]:
    """A read limited to public channels; what is not known to be public is refused."""
    refused = _refusal(
        "PUBLIC_ONLY",
        "This server reads public channels only (--public-only); direct messages, "
        "private channels and personal files are not available.",
    )
    if endpoint in ("messages", "messages/matches_narrow"):
        narrow = [*(request.get("narrow") or []), _PUBLIC]
        return query("GET", endpoint, {**request, "narrow": narrow})
    if message := _MESSAGE.fullmatch(endpoint):
        found = query(
            "GET",
            "messages/matches_narrow",
            {"msg_ids": [int(message[1])], "narrow": [_PUBLIC]},
        )
        if found.get("result") != "success":
            return found
        return query("GET", endpoint, request) if found.get("messages") else refused
    if endpoint == "streams":
        listed = query("GET", endpoint, request)
        if "streams" not in listed:
            return listed
        public = [s for s in listed["streams"] if s.get("invite_only") is False]
        return {**listed, "streams": public}
    if channel := _CHANNEL.fullmatch(endpoint):
        found = query("GET", f"streams/{channel[1] or channel[2]}", {})
        if found.get("result") != "success":
            return found
        if (found.get("stream") or {}).get("invite_only") is not False:
            return refused
        return query("GET", endpoint, request)
    if _OPEN_READS.fullmatch(endpoint):
        return query("GET", endpoint, request)
    return refused


def _log(
    path: Path,
    method: str,
    endpoint: str,
    request: Mapping[str, Any],
    result: Mapping[str, Any],
) -> None:
    """Append what changed, never the text itself."""
    entry = {
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
        "request": f"{method} {endpoint}",
        **{
            key: f"{len(str(value))} characters" if key in _TEXT_FIELDS else value
            for key, value in request.items()
        },
        "result": result.get("code") or result.get("result"),
    }
    if "id" in result:
        entry["message_id"] = result["id"]
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if path.exists() and path.stat().st_size > CHANGE_LOG_BYTES:
            path.replace(path.with_suffix(".old.jsonl"))
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(os.open(path, flags, 0o600), "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    except OSError as error:  # the change happened; failing it now would mislead
        logger.warning("change log not written: %s", error)
