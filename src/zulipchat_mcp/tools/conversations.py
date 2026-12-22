"""Read by conversation: what is unread, and what a pasted Zulip link shows."""

import asyncio
from typing import Annotated, Any
from urllib.parse import unquote, urlsplit

from pydantic import Field

from ..config import get_client
from ..core.errors import api_error, internal_error, tool_error
from .params import page_size
from .search import compact_message

UNREAD_WINDOW = 1000
PREVIEW_CHARS = 300
_MENTION_FLAGS = {"mentioned", "stream_wildcard_mentioned", "topic_wildcard_mentioned"}
# Link terms whose operand is an ID followed by a readable slug, as in 5-general.
_ID_TERMS = {"channel", "stream", "sender", "mentions"}
_DM_TERMS = {"dm", "pm-with"}
_DM_INCLUDING = {"dm-including", "group-pm-with"}


def _place(message: dict[str, Any]) -> dict[str, Any]:
    """Where a message is: its channel and topic, or the people in the DM."""
    if message.get("type") == "private":
        people = message.get("display_recipient") or []
        return {"dm": [p.get("full_name") for p in people if isinstance(p, dict)]}
    return {"channel": message.get("display_recipient"), "topic": message["subject"]}


async def catch_up(
    limit: Annotated[int, page_size(100, "conversations")] = 25,
    include_muted: Annotated[
        bool, Field(description="Include muted channels and topics.")
    ] = False,
) -> dict[str, Any]:
    """Group unread messages by conversation; marks nothing read."""
    client = get_client()
    narrow: list[dict[str, Any]] = [{"operator": "is", "operand": "unread"}]
    if not include_muted and client.supports(366):
        narrow.append({"operator": "is", "operand": "muted", "negated": True})
    try:
        result = await asyncio.to_thread(
            client.get_messages_raw,
            anchor="newest",
            num_before=UNREAD_WINDOW,
            narrow=narrow,
            apply_markdown=False,
        )
    except Exception as e:
        return internal_error(e)
    if result.get("result") != "success":
        return api_error(result, "Failed to read unread messages")
    messages = result.get("messages", [])
    groups: dict[str, dict[str, Any]] = {}
    for message in messages:  # oldest first
        place = _place(message)
        group = groups.setdefault(
            str(place), {**place, "unread": 0, "first_unread_id": message["id"]}
        )
        group["unread"] += 1
        if _MENTION_FLAGS.intersection(message.get("flags") or []):
            group["mentions_you"] = True
        row = compact_message(message, fixed_stream=True, fixed_topic=True)
        group["latest"] = {
            "id": row["id"],
            "from": row["from"],
            "time": row["time"],
            "text": row["text"][:PREVIEW_CHARS],
        }
    # Direct messages and mentions first, then the most recent.
    ordered = sorted(
        groups.values(),
        key=lambda g: ("dm" in g or "mentions_you" in g, g["latest"]["id"]),
        reverse=True,
    )
    response: dict[str, Any] = {
        "status": "success",
        "unread_messages": len(messages),
        "unread_conversations": len(ordered),
    }
    if not result.get("found_oldest", True):
        response["note"] = f"Only the newest {UNREAD_WINDOW} unread messages counted."
    if len(ordered) > limit:
        response["conversations_not_shown"] = len(ordered) - limit
    response["conversations"] = ordered[:limit]
    return response


def _ids(operand: str) -> list[int]:
    """7,9-group -> [7, 9]; 5-general -> [5]."""
    return [int(part) for part in operand.split("-")[0].split(",") if part.isdigit()]


def parse_link(url: str, site: str) -> tuple[list[dict[str, Any]], int | None]:
    """A Zulip web link as narrow terms and the message it points at.

    Raises ValueError for anything but a conversation or search on this site.
    """
    link, home = urlsplit(url.strip()), urlsplit(site)
    if link.netloc and (link.netloc.lower(), link.path.rstrip("/")) != (
        home.netloc.lower(),
        home.path.rstrip("/"),
    ):
        raise ValueError(f"This server is connected to {site}, not {link.netloc}")
    kind, *parts = link.fragment.strip("/").split("/")
    if kind != "narrow" or not parts or len(parts) % 2:
        raise ValueError("Not a link to a Zulip message, topic or conversation")
    narrow: list[dict[str, Any]] = []
    message_id: int | None = None
    for raw, encoded in zip(parts[::2], parts[1::2], strict=True):
        # Zulip writes percent-encoding with dots, so 2.2E0 is "2.0".
        operand = unquote(encoded.replace(".", "%"))
        operator, negated = raw.removeprefix("-"), raw.startswith("-")
        ids = _ids(operand)
        if operator in ("near", "with", "id"):
            if not operand.isdigit():
                raise ValueError(f"'{operand}' is not a message ID")
            message_id = int(operand)
            continue
        if operator == "date":
            continue
        operands: list[Any] = [operand]
        if operator in _ID_TERMS and ids:
            operands = [ids[0]]
        elif operator in _DM_TERMS and ids:
            operands = [ids]
        elif operator in _DM_INCLUDING and ids:
            operands = list(ids)
        for value in operands:
            term: dict[str, Any] = {"operator": operator, "operand": value}
            narrow.append({**term, "negated": True} if negated else term)
    if not narrow and message_id is None:
        raise ValueError("Not a link to a Zulip message, topic or conversation")
    return narrow, message_id


async def open_link(
    url: Annotated[
        str,
        Field(
            min_length=1,
            max_length=2000,
            description="Link copied from Zulip, with its #narrow/... part.",
        ),
    ],
    limit: Annotated[int, page_size(200, "messages")] = 20,
) -> dict[str, Any]:
    """The messages a Zulip link shows, around the one it points at."""
    client = get_client()
    try:
        narrow, message_id = parse_link(url, client.base_url)
    except ValueError as error:
        return tool_error(str(error), "INVALID_LINK")
    window: dict[str, Any] = {"anchor": "newest", "num_before": limit - 1}
    if message_id is not None:
        before = (limit - 1) // 2
        window = {
            "anchor": str(message_id),
            "num_before": before,
            "num_after": limit - 1 - before,
        }
        conversation = {term["operator"] for term in narrow} <= {
            "channel",
            "stream",
            "topic",
            *_DM_TERMS,
        }
        if conversation and client.supports(271):
            # Follows the message when its topic was moved, renamed or resolved.
            narrow.append({"operator": "with", "operand": message_id})
    try:
        result = await asyncio.to_thread(
            client.get_messages_raw, narrow=narrow, apply_markdown=False, **window
        )
    except Exception as e:
        return internal_error(e)
    if result.get("result") != "success":
        return api_error(result, "Failed to open the link")
    messages = result.get("messages", [])
    if not messages:
        return tool_error("No messages you can see match this link", "NOT_FOUND")
    places = [_place(message) for message in messages]
    same = all(place == places[0] for place in places)
    rows = []
    for message in messages:
        row = compact_message(message, fixed_stream=same, fixed_topic=same)
        if message["id"] == message_id:
            row["linked"] = True
        rows.append(row)
    response: dict[str, Any] = {
        "status": "success",
        "count": len(rows),
        "older_messages": not result.get("found_oldest", False),
        "newer_messages": not result.get("found_newest", False),
    }
    if message_id is not None and not any("linked" in row for row in rows):
        response["note"] = "The linked message is deleted or not visible to you."
    if same:
        response["conversation"] = places[0]
    response["messages"] = rows
    return response
