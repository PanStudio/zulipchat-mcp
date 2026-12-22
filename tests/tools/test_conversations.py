"""catch_up groups unread messages; open_link reads what a pasted link shows."""

from unittest.mock import MagicMock

import pytest

from zulipchat_mcp.tools import conversations
from zulipchat_mcp.tools.conversations import catch_up, open_link, parse_link

SITE = "https://chat.example.org"


def channel(message_id, topic="deploys", text="hi", flags=(), sender="Ada"):
    return {
        "id": message_id,
        "type": "stream",
        "stream_id": 5,
        "display_recipient": "dev",
        "subject": topic,
        "sender_full_name": sender,
        "timestamp": 1_800_000_000 + message_id,
        "content": text,
        "flags": list(flags),
    }


def dm(message_id, text="psst"):
    people = [{"id": 1, "full_name": "Me"}, {"id": 7, "full_name": "Ada"}]
    return {
        **channel(message_id, text=text),
        "type": "private",
        "display_recipient": people,
        "subject": "",
    }


@pytest.fixture
def client(monkeypatch):
    mock = MagicMock(base_url=SITE)
    mock.supports.return_value = True
    monkeypatch.setattr(conversations, "get_client", lambda: mock)
    return mock


def answers(client, *messages, **fields):
    client.get_messages_raw.return_value = {
        "result": "success",
        "messages": list(messages),
        "found_oldest": True,
        "found_newest": True,
        **fields,
    }


async def test_catch_up_groups_and_puts_people_first(client):
    answers(
        client,
        dm(1),
        channel(2, "lunch", flags=["mentioned"]),
        channel(3, text="first"),
        channel(4, text="x" * 900),
    )
    result = await catch_up()
    assert (result["unread_messages"], result["unread_conversations"]) == (4, 3)
    mention, direct, busy = result["conversations"]
    assert (mention["topic"], mention["mentions_you"]) == ("lunch", True)
    assert direct["dm"] == ["Me", "Ada"] and direct["latest"]["text"] == "psst"
    assert (busy["unread"], busy["first_unread_id"], busy["latest"]["id"]) == (2, 3, 4)
    assert len(busy["latest"]["text"]) == 300
    client.get_messages_raw.assert_called_once()
    assert "note" not in result


async def test_catch_up_skips_muted_unless_asked_and_reports_what_is_cut(client):
    answers(client, *(channel(i, f"t{i}") for i in range(1, 5)), found_oldest=False)
    result = await catch_up(limit=1)
    narrow = client.get_messages_raw.call_args.kwargs["narrow"]
    assert narrow[1] == {"operator": "is", "operand": "muted", "negated": True}
    assert result["conversations_not_shown"] == 3 and "newest" in result["note"]
    await catch_up(include_muted=True)
    assert len(client.get_messages_raw.call_args.kwargs["narrow"]) == 1


@pytest.mark.parametrize(
    ("fragment", "narrow", "message_id"),
    [
        (
            "narrow/channel/5-dev/topic/release.202.2E0.20.28rc.29/near/42",
            [("channel", 5), ("topic", "release 2.0 (rc)")],
            42,
        ),
        (
            "narrow/stream/5-dev/topic/caf.C3.A9",
            [("stream", 5), ("topic", "café")],
            None,
        ),
        (
            "narrow/channel/5-dev/topic/a.2Fb/with/9",
            [("channel", 5), ("topic", "a/b")],
            9,
        ),
        ("narrow/dm/7,9-group/near/3", [("dm", [7, 9])], 3),
        (
            "narrow/dm-including/7,9-group",
            [("dm-including", 7), ("dm-including", 9)],
            None,
        ),
        ("narrow/is/starred", [("is", "starred")], None),
        (
            "narrow/sender/7-Ada/search/2-3.20plan",
            [("sender", 7), ("search", "2-3 plan")],
            None,
        ),
    ],
)
def test_links_become_narrows(fragment, narrow, message_id):
    terms, found = parse_link(f"{SITE}/#{fragment}", SITE)
    assert [(t["operator"], t["operand"]) for t in terms] == narrow
    assert found == message_id


def test_negated_terms_and_relative_links():
    terms, _ = parse_link("#narrow/channel/5-dev/-is/resolved", SITE)
    assert terms[1] == {"operator": "is", "operand": "resolved", "negated": True}


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/#narrow/channel/5-dev",
        "https://chat.example.org.evil.example/#narrow/channel/5-dev",
        f"{SITE}/#settings/profile",
        f"{SITE}/#narrow/channel",
        f"{SITE}/#narrow/channel/5-dev/near/latest",
        f"{SITE}/#narrow/date/2026-01-01",
        SITE,
        "hello",
    ],
)
async def test_other_links_are_refused_without_a_request(client, url):
    result = await open_link(url)
    assert result["error"]["code"] == "INVALID_LINK"
    client.get_messages_raw.assert_not_called()


async def test_open_link_reads_around_the_message_and_follows_moves(client):
    answers(client, *(channel(i, "moved") for i in (41, 42, 43)), found_newest=False)
    result = await open_link(f"{SITE}/#narrow/channel/5-dev/topic/old/near/42", limit=3)
    request = client.get_messages_raw.call_args.kwargs
    assert request["anchor"] == "42"
    assert (request["num_before"], request["num_after"]) == (1, 1)
    assert request["narrow"][-1] == {"operator": "with", "operand": 42}
    assert result["conversation"] == {"channel": "dev", "topic": "moved"}
    assert [row.get("linked") for row in result["messages"]] == [None, True, None]
    assert "topic" not in result["messages"][0]
    assert result["newer_messages"] is True and result["older_messages"] is False


async def test_a_search_link_keeps_its_terms_and_places(client):
    answers(client, channel(1, "a"), channel(2, "b"))
    result = await open_link(f"{SITE}/#narrow/is/starred/near/2")
    narrow = client.get_messages_raw.call_args.kwargs["narrow"]
    assert [t["operator"] for t in narrow] == ["is"]
    assert "conversation" not in result
    assert [row["topic"] for row in result["messages"]] == ["a", "b"]


async def test_a_missing_message_is_reported(client):
    answers(client, channel(1))
    result = await open_link(f"{SITE}/#narrow/channel/5-dev/topic/deploys/near/99")
    assert "deleted or not visible" in result["note"]
    answers(client)
    gone = await open_link(f"{SITE}/#narrow/channel/5-dev/topic/none")
    assert gone["error"]["code"] == "NOT_FOUND"
