"""Safety rules hold at the client, whichever tool makes the request."""

import json
import stat
from types import SimpleNamespace

import pytest

from zulipchat_mcp.core import api_budget
from zulipchat_mcp.core.api_budget import PoliteZulipClient
from zulipchat_mcp.core.client import ZulipClientWrapper
from zulipchat_mcp.core.policy import policy
from zulipchat_mcp.tools import drafts, files, messaging, schedule_messaging, search

PUBLIC, PRIVATE = 5, 6
PUBLIC_TERM = {"operator": "channels", "operand": "public"}


class FakeZulip:
    """Answers the SDK below the policy and records what reaches the network."""

    def __init__(self):
        self.seen = []
        self.fail = None

    def query(self, _client, request, url, method, *_):
        endpoint = url.removeprefix("v1/")
        self.seen.append((method, endpoint, dict(request)))
        if endpoint == "server_settings":
            return {"result": "success", "zulip_version": "13.0"}
        if self.fail:
            raise self.fail
        if endpoint == "messages/matches_narrow":
            # Message 1 is public; 2 is a direct message.
            ids = [i for i in request["msg_ids"] if i == 1]
            return {"result": "success", "messages": {str(i): {} for i in ids}}
        if endpoint == "streams":
            return {
                "result": "success",
                "streams": [
                    {"stream_id": PUBLIC, "name": "dev", "invite_only": False},
                    {"stream_id": PRIVATE, "name": "layoffs", "invite_only": True},
                ],
            }
        if endpoint in (f"streams/{PUBLIC}", f"streams/{PRIVATE}"):
            private = endpoint.endswith(str(PRIVATE))
            return {"result": "success", "stream": {"invite_only": private}}
        return {"result": "success", "id": 9, "messages": [], "message": {"id": 1}}

    def reached(self, endpoint):
        return [r for _, path, r in self.seen if path == endpoint]


@pytest.fixture
def zulip(monkeypatch):
    for name, value in vars(type(policy)()).items():
        monkeypatch.setattr(policy, name, value)
    fake = FakeZulip()
    monkeypatch.setattr(PoliteZulipClient, "_query", lambda *a: fake.query(*a))
    monkeypatch.setattr(api_budget, "shared_budget", lambda *a: None)
    credentials = {
        "email": "me@example.invalid",
        "api_key": "synthetic",
        "site": "https://zulip.invalid",
    }
    config = SimpleNamespace(
        validate_config=lambda: True,
        has_bot_credentials=lambda: False,
        get_zulip_client_config=lambda use_bot: credentials,
        config=SimpleNamespace(bot_name=None),
    )
    fake.wrapper = ZulipClientWrapper(config)
    for module in (messaging, schedule_messaging, search, files, drafts):
        monkeypatch.setattr(module, "get_client", lambda: fake.wrapper)
    messaging._recent_sends.clear()
    return fake


@pytest.mark.parametrize(
    "text",
    [
        "@**all** deploy now",
        "hey @**channel**",
        "@**Everyone**",
        "@**topic**",
        "```spoiler x\n@**all**\n```",
        "``` @**all**",
    ],
)
async def test_mass_mentions_are_refused_before_anything_is_sent(zulip, text):
    sent = await messaging.send_message("channel", "dev", text, topic="t")
    edited = await messaging.edit_message(1, content=text)
    scheduled = await schedule_messaging.create_scheduled_message(
        "channel", PUBLIC, text, 2_000_000_000, topic="t"
    )
    for result in (sent, edited, scheduled):
        assert result["error"]["code"] == "MASS_MENTION_BLOCKED"
        assert result["error"]["retryable"] is False
    assert {path for _, path, _ in zulip.seen} == {"server_settings"}


async def test_ordinary_and_silent_mentions_pass(zulip):
    text = "@**Ada Lovelace** @_**all** @*devs* all@example.com"
    result = await messaging.send_message("channel", "dev", text, topic="t")
    assert result["status"] == "success"


async def test_the_owner_can_allow_mass_mentions(zulip, monkeypatch):
    monkeypatch.setattr(policy, "allow_mass_mentions", True)
    result = await messaging.send_message("channel", "dev", "@**all** hi", topic="t")
    assert result["status"] == "success"


async def test_public_only_search_is_narrowed_by_the_server(zulip, monkeypatch):
    monkeypatch.setattr(policy, "public_only", True)
    await search.search_messages(is_private=True, fresh=True)
    (request,) = zulip.reached("messages")
    assert request["narrow"][-1] == PUBLIC_TERM


async def test_public_only_refuses_a_private_message_by_id(zulip, monkeypatch):
    monkeypatch.setattr(policy, "public_only", True)
    assert (await messaging.get_message(1, fresh=True))["status"] == "success"
    refused = await messaging.get_message(2, fresh=True)
    assert refused["error"]["code"] == "PUBLIC_ONLY"
    copied = await messaging.cross_post_message(2, ["dev"])
    assert copied["error"]["code"] == "PUBLIC_ONLY"
    assert not zulip.reached("messages/2")


def test_public_only_hides_private_channels(zulip, monkeypatch):
    monkeypatch.setattr(policy, "public_only", True)
    client = zulip.wrapper
    assert [s["name"] for s in client.get_streams()["streams"]] == ["dev"]
    for read in (client.get_stream_topics, client.get_subscribers):
        assert read(PUBLIC)["result"] == "success"
        assert read(PRIVATE)["code"] == "PUBLIC_ONLY"


async def test_public_only_fails_closed(zulip, monkeypatch):
    monkeypatch.setattr(policy, "public_only", True)
    call = zulip.wrapper.client.call_endpoint
    for endpoint in (
        "drafts",
        "scheduled_messages",
        "attachments",
        "events",
        "users/me/subscriptions",
        "some/new/endpoint",
    ):
        assert call(endpoint, method="GET")["code"] == "PUBLIC_ONLY", endpoint
    assert call("register")["code"] == "PUBLIC_ONLY"
    download = await files.download_file("/user_uploads/1/secret.txt")
    assert download["error"]["code"] == "PUBLIC_ONLY"


def test_public_only_reads_do_not_share_the_cache(zulip, monkeypatch, tmp_path):
    monkeypatch.setattr("zulipchat_mcp.core.snapshots._root", tmp_path)
    full = ZulipClientWrapper(zulip.wrapper.config_manager)
    monkeypatch.setattr(policy, "public_only", True)
    limited = ZulipClientWrapper(zulip.wrapper.config_manager)
    assert full.read_snapshots.path != limited.read_snapshots.path


async def test_changes_are_logged_without_their_text(zulip, monkeypatch, tmp_path):
    log = tmp_path / "account" / "changes.jsonl"
    monkeypatch.setattr(policy, "change_log", log)
    await messaging.send_message("channel", "dev", "the secret plan", topic="t")
    await search.search_messages(fresh=True)
    zulip.wrapper.client.call_endpoint("typing", request={"op": "start"})
    await messaging.send_message("channel", "dev", "@**all** no", topic="t")
    (line,) = log.read_text().splitlines()
    entry = json.loads(line)
    assert entry["request"] == "POST messages"
    assert (entry["to"], entry["topic"]) == ("dev", "t")
    assert (entry["message_id"], entry["result"]) == (9, "success")
    assert entry["content"] == "15 characters" and "secret" not in line
    assert stat.S_IMODE(log.stat().st_mode) == 0o600


def test_an_unknown_outcome_is_logged_and_a_broken_log_never_fails_a_send(
    zulip, monkeypatch, tmp_path
):
    log = tmp_path / "changes.jsonl"
    monkeypatch.setattr(policy, "change_log", log)
    zulip.wrapper.client  # connect before the network breaks  # noqa: B018
    zulip.fail = ConnectionError("lost")
    with pytest.raises(ConnectionError):
        zulip.wrapper.send_message("channel", "dev", "hi", "t")
    assert json.loads(log.read_text())["result"] == "unknown"

    zulip.fail = None
    (tmp_path / "file").write_text("")
    monkeypatch.setattr(policy, "change_log", tmp_path / "file" / "changes.jsonl")
    assert zulip.wrapper.send_message("channel", "dev", "hi", "t")["id"] == 9


@pytest.mark.parametrize(
    ("method", "endpoint", "expired"),
    [
        ("POST", "messages/flags/narrow", True),
        ("POST", "messages/5/reactions", True),
        ("POST", "typing", False),
        ("GET", "messages", False),
    ],
)
def test_every_change_expires_cached_reads(monkeypatch, method, endpoint, expired):
    from zulipchat_mcp.core.api_budget import PoliteZulipClient

    client = PoliteZulipClient.__new__(PoliteZulipClient)
    monkeypatch.setattr(client, "_query", lambda *args: {"result": "success"})
    calls = []
    client.on_change = lambda: calls.append(1)
    client.do_api_query({}, "v1/" + endpoint, method=method)
    assert bool(calls) is expired
