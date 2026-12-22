"""Network-free SDK admission and official rate-limit contract regressions."""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock, patch

import pytest
import requests
import zulip

from zulipchat_mcp.core import api_budget
from zulipchat_mcp.core.api_budget import (
    PoliteZulipClient,
    RequestBudget,
    principal_key,
    shared_budget,
)


class Clock:
    def __init__(self):
        self.now = 0.0
        self.wall = 1_700_000_000.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def wall_time(self):
        return self.wall + self.now

    def sleep(self, delay):
        self.sleeps.append(delay)
        self.now += delay

    def budget(self):
        return RequestBudget(
            monotonic=self.monotonic, wall_time=self.wall_time, sleep=self.sleep
        )


def response(payload=None, *, status=200, headers=None):
    result = Mock(spec=requests.Response)
    result.status_code = status
    result.headers = headers or {}
    result.json.return_value = payload or {"result": "success"}
    return result


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def sdk_client(clock, monkeypatch):
    """Real SDK initialization/query logic, fake per-session transport only."""
    budget = clock.budget()
    monkeypatch.setattr(api_budget, "shared_budget", lambda *args: budget)
    fake_session = Mock(spec=requests.Session)
    fake_session.hooks = {"response": []}
    outcomes = [response({"result": "success", "zulip_version": "12.0"})]

    def request(*args, **kwargs):
        value = outcomes.pop(0)
        if isinstance(value, Exception):
            raise value
        for hook in fake_session.hooks["response"]:
            hook(value)
        return value

    fake_session.request.side_effect = request

    def ensure_session(self):
        self.session = fake_session

    monkeypatch.setattr(zulip.Client, "ensure_session", ensure_session)
    # Avoid all SDK credential/environment/config lookup in these unit tests.
    with patch.object(
        zulip.Client, "get_server_settings", return_value={"zulip_version": "12.0"}
    ):
        client = PoliteZulipClient(
            email="synthetic@example.invalid",
            api_key="synthetic-key",
            site="https://realm.invalid",
            config_file="/nonexistent-synthetic-zuliprc",
        )
    outcomes.clear()
    return client, fake_session, outcomes, budget


def test_principal_normalization_and_account_isolation():
    assert principal_key(
        "https://Realm.INVALID:443/api/", " User@EXAMPLE.invalid "
    ) == (
        "https://realm.invalid",
        "user@example.invalid",
    )
    first = shared_budget("https://budget-test.invalid", "user@example.invalid")
    assert first is shared_budget(
        "https://BUDGET-test.invalid/api/", "USER@example.invalid"
    )
    assert first is not shared_budget("https://other.invalid", "user@example.invalid")
    assert first is not shared_budget(
        "https://budget-test.invalid", "bot@example.invalid"
    )
    assert principal_key("https://realm.invalid/prefix/api/", "a@b")[0].endswith(
        "/prefix"
    )
    with pytest.raises(ValueError):
        principal_key("https://user:secret@realm.invalid", "user@example.invalid")


def limits(clock, remaining, reset=60, limit=200):
    return response(
        headers={
            "X-RateLimit-Remaining": str(remaining),
            "X-RateLimit-Limit": str(limit),
            "X-RateLimit-Reset": str(clock.wall_time() + reset),
        }
    )


def test_a_burst_is_neither_spaced_nor_refused(clock):
    budget = clock.budget()
    budget.observe(limits(clock, 199))
    assert [budget.admit(timeout=0) for _ in range(100)] == [None] * 100
    assert clock.sleeps == []


def test_the_last_tenth_of_the_limit_is_spread_until_the_reset(clock):
    budget = clock.budget()
    budget.observe(limits(clock, 20, reset=60))
    assert [budget.admit() for _ in range(3)] == [None] * 3
    assert clock.sleeps == pytest.approx([3.0, 3.0])
    refused = budget.admit(timeout=1)
    assert refused["code"] == "RATE_LIMIT_HIT"
    assert refused["retry-after"] == pytest.approx(3.0)
    clock.now = 60  # the server has reset the limit
    assert [budget.admit(timeout=0) for _ in range(30)] == [None] * 30


def test_requests_of_other_processes_count(clock):
    """The server's count is the shared one: here another process used 180."""
    budget = clock.budget()
    budget.observe(limits(clock, 199))
    assert budget.admit(timeout=0) is None
    budget.observe(limits(clock, 10, reset=60))
    assert budget.admit(timeout=0) is None
    assert budget.admit(timeout=0)["code"] == "RATE_LIMIT_HIT"


def test_json_cooldown_shared_and_not_shortened(clock):
    budget = clock.budget()
    budget.observe(response({"code": "RATE_LIMIT_HIT", "retry-after": 28.7068}))
    budget.observe(response({"code": "RATE_LIMIT_HIT", "retry-after": 1}))
    error = budget.admit()
    assert error["retry-after"] == pytest.approx(28.7068)
    assert error["retryable"] is True
    assert clock.sleeps == []
    clock.now = 28.7068
    assert budget.admit() is None


def test_largest_json_header_and_reset_delay_wins(clock):
    budget = clock.budget()
    budget.observe(
        response(
            {"code": "RATE_LIMIT_HIT", "retry-after": 2},
            status=429,
            headers={
                "Retry-After": "3",
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(clock.wall + 8),
                "X-RateLimit-Limit": "200",
            },
        )
    )
    assert budget.admit(timeout=0)["retry-after"] == 8


def test_retry_after_http_date_and_non_json_429(clock):
    budget = clock.budget()
    deadline = format_datetime(
        datetime.fromtimestamp(clock.wall + 7, tz=UTC), usegmt=True
    )
    reply = response(status=429, headers={"Retry-After": deadline})
    reply.json.side_effect = ValueError("not json")
    assert budget.observe(reply)["retry-after"] == 7
    assert budget.admit(timeout=0)["retry-after"] == 7


@pytest.mark.parametrize("bad", ["garbage", "nan", "inf", "-1", True])
def test_malformed_retry_values_do_not_bypass_safe_429_fallback(clock, bad):
    budget = clock.budget()
    budget.observe(response({"code": "RATE_LIMIT_HIT", "retry-after": bad}, status=429))
    assert budget.admit(timeout=0)["retry-after"] == 1


def test_concurrent_requests_share_the_last_of_the_limit(clock):
    budget = clock.budget()
    budget.observe(limits(clock, 5))
    barrier = threading.Barrier(8)

    def try_admit(_):
        barrier.wait()
        return budget.admit(timeout=0)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(try_admit, range(8)))
    assert sum(item is None for item in results) == 1


def test_response_cooldown_interrupts_a_wait(clock):
    budget = clock.budget()
    budget.observe(limits(clock, 20, reset=60))
    assert budget.admit() is None

    def during_sleep(delay):
        clock.sleep(delay)
        budget.observe(response({"code": "RATE_LIMIT_HIT", "retry-after": 60}))

    budget.sleep = during_sleep
    assert budget.admit()["retry-after"] == 60
    assert clock.sleeps == pytest.approx([3.0])


def test_sdk_all_query_methods_and_instance_local_hook(sdk_client):
    client, session, outcomes, budget = sdk_client
    outcomes.extend([response(), response(), response()])
    assert client.do_api_query({}, "v1/test", method="GET")["result"] == "success"
    assert client.call_endpoint(url="messages", method="POST")["result"] == "success"
    assert client.call_endpoint(url="events", method="DELETE")["result"] == "success"
    assert len(session.hooks["response"]) == 1
    assert budget.monotonic() == 0
    assert session.request.call_count == 3
    assert requests.Session().hooks["response"] == []


def test_sdk_cooldown_blocks_query_without_touching_transport(sdk_client):
    client, session, outcomes, _ = sdk_client
    outcomes.append(response({"code": "RATE_LIMIT_HIT", "retry-after": 15}))
    first = client.do_api_query({}, "v1/messages", method="POST")
    second = client.do_api_query({}, "v1/messages", method="POST")
    assert first["code"] == second["code"] == "RATE_LIMIT_HIT"
    assert second["retry-after"] == 15
    assert session.request.call_count == 1


def test_no_automatic_mutation_retry_on_503_or_connection_error(sdk_client):
    client, session, outcomes, _ = sdk_client
    outcomes.append(response({"result": "error"}, status=503))
    client.retry_on_errors = True
    assert client.do_api_query({}, "v1/messages", method="POST")["result"] == "error"
    outcomes.append(requests.exceptions.ConnectionError("synthetic"))
    with pytest.raises(requests.exceptions.ConnectionError):
        client.do_api_query({}, "v1/messages", method="POST")
    assert session.request.call_count == 2


def test_long_poll_timeout_is_one_launch_with_90_second_network_timeout(sdk_client):
    client, session, outcomes, budget = sdk_client
    outcomes.append(requests.exceptions.Timeout("synthetic long poll"))
    with pytest.raises(requests.exceptions.Timeout):
        client.get_events(queue_id="synthetic", last_event_id=-1)
    assert session.request.call_count == 1
    assert session.request.call_args.kwargs["timeout"] == 90
    assert budget.monotonic() == 0


def test_explicit_long_poll_timeout_is_preserved(sdk_client):
    client, session, outcomes, _ = sdk_client
    outcomes.append(response())
    client.do_api_query({}, "v1/events", method="GET", longpolling=True, timeout=7.5)
    assert session.request.call_args.kwargs["timeout"] == 7.5


def test_rate_limit_json_fields_preserved_with_maximum_delay(sdk_client):
    client, _, outcomes, _ = sdk_client
    outcomes.append(
        response(
            {
                "result": "error",
                "code": "RATE_LIMIT_HIT",
                "msg": "Specific upstream quota",
                "retry-after": 2,
                "extra": {"bucket": "messages"},
            },
            status=429,
            headers={"Retry-After": "9"},
        )
    )
    result = client.do_api_query({}, "v1/messages", method="POST")
    assert result["msg"] == "Specific upstream quota"
    assert result["extra"] == {"bucket": "messages"}
    assert result["code"] == "RATE_LIMIT_HIT"
    assert result["retry-after"] == 9 and result["retryable"] is True


def test_sdk_constructor_server_settings_uses_budget(clock, monkeypatch, tmp_path):
    budget = clock.budget()
    monkeypatch.setattr(api_budget, "shared_budget", lambda *args: budget)
    observed = []

    def fake_query(self, *args, **kwargs):
        observed.append(self._budget)
        return {"result": "success", "zulip_version": "12.0"}

    # Patch only the SDK network query, leaving the subclass constructor/query.
    monkeypatch.setattr(zulip.Client, "do_api_query", fake_query)
    client = PoliteZulipClient(
        email="synthetic@example.invalid",
        api_key="synthetic-key",
        site="https://realm.invalid",
        config_file=str(tmp_path / "nonexistent"),
    )
    assert observed == [budget]
    assert client.retry_on_errors is False


class FakeZulip:
    """A local HTTP server that drops the reply to the first send, or answers 502."""

    def __init__(self, first, level):
        fake = self
        self.keys, self.first = [], first

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, body):
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                settings = {"zulip_version": "14.0", "zulip_feature_level": level}
                self.reply(200, {"result": "success", **settings})

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                fake.keys.append(self.headers.get("Idempotency-Key"))
                if len(fake.keys) == 1 and fake.first == "drop":
                    self.connection.close()
                elif len(fake.keys) == 1:
                    self.reply(502, {"result": "error", "msg": "bad gateway"})
                else:
                    self.reply(200, {"result": "success", "id": 7})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.client = PoliteZulipClient(
            email="synthetic@example.invalid",
            api_key="synthetic",
            site=f"http://127.0.0.1:{self.server.server_port}",
        )

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.mark.parametrize("first", ["drop", "502"])
def test_send_of_unknown_outcome_is_repeated_under_one_key(first, monkeypatch):
    monkeypatch.setattr(api_budget.time, "sleep", lambda _: None)
    zulip_server = FakeZulip(first, level=529)
    try:
        result = zulip_server.client.send_message({"type": "direct", "to": [1]})
        assert result["id"] == 7
        first_key, second_key = zulip_server.keys
        assert first_key and first_key == second_key
        zulip_server.client.send_message({"type": "direct", "to": [1]})
        assert zulip_server.keys[2] not in (None, first_key)
        zulip_server.client.call_endpoint("typing", request={"op": "start"})
        assert zulip_server.keys[3] is None
    finally:
        zulip_server.close()


def test_older_servers_never_see_a_repeated_send():
    zulip_server = FakeZulip("drop", level=528)
    try:
        with pytest.raises(requests.ConnectionError):
            zulip_server.client.send_message({"type": "direct", "to": [1]})
        assert zulip_server.keys == [None]
    finally:
        zulip_server.close()
