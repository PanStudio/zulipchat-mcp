"""Zulip API client wrapper for MCP integration."""

import hashlib
import io
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from threading import Lock
from typing import Any
from urllib.parse import quote, urlparse, urlunparse

from ..config import ConfigManager
from ..utils.narrow_helpers import wire_narrow
from .api_budget import PoliteZulipClient as Client
from .cache import StreamCache, UserCache
from .policy import policy
from .snapshots import ReadSnapshots, invalidate_realm_snapshots

OUTBOUND_CLIENT_NAME = "zulipchat-mcp"


class ZulipClientWrapper:
    """Wrapper around Zulip client with enhanced functionality and dual identity support."""

    def __init__(
        self,
        config_manager: ConfigManager | None = None,
        use_bot_identity: bool = False,
    ):
        """Initialize Zulip client wrapper.

        Args:
            config_manager: Configuration manager instance
            use_bot_identity: If True, use bot credentials when available
        """
        self.config_manager = config_manager or ConfigManager()
        self.use_bot_identity = use_bot_identity

        if not self.config_manager.validate_config():
            raise ValueError("Invalid Zulip configuration")

        # Check if bot identity is requested and available
        if use_bot_identity and self.config_manager.has_bot_credentials():
            self._client_config = self.config_manager.get_zulip_client_config(
                use_bot=True
            )
            self.identity = "bot"
            self.identity_name = self.config_manager.config.bot_name or "Bot"
        else:
            self._client_config = self.config_manager.get_zulip_client_config(
                use_bot=False
            )
            self.identity = "user"
            email = self._client_config.get("email")
            self.identity_name = email.split("@")[0] if email else "User"

        # Lazy loading: client created on first API call
        self._client: Client | None = None
        self._client_lock = Lock()
        self.current_email = self._client_config.get("email")
        site = self._client_config.get("site")
        self._base_url = self._normalize_site_base_url(site) if site else ""
        # Cache data belongs to this authenticated client, never another identity.
        self.user_cache = UserCache()
        self.stream_cache = StreamCache()
        # Reads made under --public-only never share a cache with full reads.
        scope = "public" if policy.public_only else "all"
        principal = f"{self._base_url}\n{self.current_email}\n{self.identity}\n{scope}"
        self.read_snapshots = ReadSnapshots(
            hashlib.sha256(principal.encode()).hexdigest(), self._base_url
        )

    @staticmethod
    def _normalize_site_base_url(base_url: str) -> str:
        """Normalize a site URL so it points to the realm root, not API endpoints."""
        parsed = urlparse(base_url.strip())
        path = parsed.path.rstrip("/")
        if path.endswith("/api"):
            path = path[: -len("/api")]
        elif path.startswith("/api/v") and path[6:].isdigit():
            path = ""
        elif "/api/v" in path:
            path_prefix, _, version_suffix = path.rpartition("/api/v")
            if version_suffix.isdigit():
                path = path_prefix

        if parsed.scheme and parsed.netloc:
            return urlunparse((parsed.scheme, parsed.netloc, path, "", "", ""))

        return path or parsed.netloc or base_url.strip().rstrip("/")

    @property
    def client(self) -> Client:
        """Lazy-loaded Zulip client. Creates connection on first access."""
        if self._client is None:
            with self._client_lock:
                if self._client is None:
                    self._client = self._create_client()
        return self._client

    def _create_client(self) -> Client:
        """Create and configure the Zulip client."""
        config_file = self._client_config.get("config_file")
        try:
            client = Client(
                email=self._client_config["email"],
                api_key=self._client_config["api_key"],
                site=self._client_config["site"],
                retry_on_errors=False,
                client=OUTBOUND_CLIENT_NAME,
                config_file=config_file,
            )
        except Exception as e:
            raise ConnectionError(f"Failed to connect to Zulip: {e}") from e
        if config_file:
            self.current_email = client.email
            if self.identity_name in ("User", "Bot") and self.current_email:
                self.identity_name = self.current_email.split("@")[0]
            self._base_url = self._normalize_site_base_url(client.base_url)
        # Any change may alter what a cached read would show.
        client.on_change = lambda: invalidate_realm_snapshots(self._base_url)
        return client

    @property
    def base_url(self) -> str:
        """Get the base URL for API calls. Ensures client is initialized to load config."""
        if not self._base_url and self._client is None:
            _ = self.client
        return self._base_url

    def supports(self, feature_level: int) -> bool:
        """Whether the server is at least `feature_level`.

        An unknown level (0, unset, or a test double) is treated as current.
        """
        level = getattr(self.client, "feature_level", 0)
        return not isinstance(level, int) or level <= 0 or level >= feature_level

    def send_message(
        self,
        message_type: str,
        to: str | int | Sequence[str] | Sequence[int],
        content: str,
        topic: str | None = None,
    ) -> dict[str, Any]:
        """Send a channel or direct message and return the raw API response.

        message_type accepts "stream"/"channel" or "private"/"direct"; the wire
        value follows the server's feature level (174 for direct, 248 for
        channel). `to` is a channel name or ID, or a list of user IDs or emails.
        """
        if message_type in ("stream", "channel"):
            if isinstance(to, (list, tuple)):
                if len(to) != 1:
                    raise ValueError("Stream messages require exactly one stream")
                to = to[0]
            wire_type = "channel" if self.supports(248) else "stream"
            request: dict[str, Any] = {"type": wire_type, "to": to}
            if topic:
                request["topic"] = topic
        elif message_type in ("private", "direct"):
            recipients = list(to) if isinstance(to, (list, tuple)) else [to]
            wire_type = "direct" if self.supports(174) else "private"
            request = {"type": wire_type, "to": recipients}
        else:
            raise ValueError(f"Unsupported message type: {message_type}")
        request["content"] = content

        return self.client.send_message(request)

    def get_messages_raw(
        self,
        anchor: str = "newest",
        num_before: int = 100,
        num_after: int = 0,
        narrow: list[dict[str, Any]] | None = None,
        include_anchor: bool = True,
        client_gravatar: bool = True,
        apply_markdown: bool = True,
        anchor_date: str | None = None,
        use_cache: bool = True,
    ) -> dict[str, Any]:
        """Get raw messages response from Zulip API.

        Args:
            anchor: Message ID or special value ("newest", "oldest", "first_unread", "date")
            anchor_date: ISO 8601 datetime string, required when anchor="date" (Zulip 12.0+)
            num_before: Number of messages before anchor to fetch
            num_after: Number of messages after anchor to fetch
            narrow: List of narrow filter dicts
            include_anchor: Whether to include the anchor message
            client_gravatar: Use client-side gravatar
            apply_markdown: Render markdown in content
        """
        request: dict[str, Any] = {
            "anchor": anchor,
            "num_before": num_before,
            "num_after": num_after,
            "narrow": wire_narrow(narrow or [], self.supports),
            "include_anchor": include_anchor,
            "client_gravatar": client_gravatar,
            "apply_markdown": apply_markdown,
        }

        # Add anchor_date for time-based queries (Zulip 12.0+, feature level 445)
        if anchor == "date" and anchor_date:
            request["anchor_date"] = anchor_date
        if self.supports(334):
            request["allow_empty_topic_name"] = True

        return self.read_snapshots.fetch(
            request, lambda: self.client.get_messages(request), use_cache=use_cache
        )

    def get_messages_from_stream(
        self,
        stream_name: str | None = None,
        topic: str | None = None,
        hours_back: int = 24,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Get messages from a specific stream within time range.

        Fetches a bounded sample of the newest messages and applies the UTC
        cutoff locally, including on Zulip versions without date anchors.
        """
        if not 1 <= limit <= 1000 or hours_back <= 0:
            raise ValueError(
                "limit must be between 1 and 1000; hours_back must be positive"
            )
        narrow: list[dict[str, Any]] = []
        if stream_name:
            narrow.append({"operator": "channel", "operand": stream_name})
        if topic:
            narrow.append({"operator": "topic", "operand": topic})

        # Calculate cutoff time for time-based filtering
        cutoff_time = datetime.now(UTC) - timedelta(hours=hours_back)
        result = self.get_messages_raw(
            anchor="newest",
            narrow=narrow,
            num_before=limit,
            num_after=0,
            include_anchor=True,
            client_gravatar=True,
            apply_markdown=True,
        )
        if result.get("result") == "success":
            result = dict(result)
            result["messages"] = [
                message
                for message in result.get("messages", [])
                if message.get("timestamp", 0) >= cutoff_time.timestamp()
            ][-limit:]
        return result

    def get_streams(
        self,
        include_subscribed: bool = True,
        force_fresh: bool = False,
        include_public: bool | None = None,
        include_all_active: bool | None = None,
    ) -> dict[str, Any]:
        """Get list of streams."""
        default_filters = (
            include_subscribed and include_public is None and include_all_active is None
        )
        if not force_fresh and default_filters:
            # Check cache first
            cached_streams = self.stream_cache.get_streams()
            if cached_streams is not None:
                return {"result": "success", "streams": cached_streams}

        # Fetch from API
        kwargs: dict[str, Any] = {"include_subscribed": include_subscribed}
        if include_public is not None:
            kwargs["include_public"] = include_public
        if include_all_active is not None:
            kwargs["include_all_active"] = include_all_active

        response = self.client.get_streams(**kwargs)
        if response["result"] == "success" and default_filters:
            self.stream_cache.set_streams(response["streams"])
        return response

    def get_users(
        self,
        client_gravatar: bool = True,
        include_custom_profile_fields: bool = False,
        user_ids: Sequence[int] | None = None,
    ) -> dict[str, Any]:
        """Get users, optionally only `user_ids`.

        Specific IDs use GET /users?user_ids= (FL 384); older servers filter
        the cached full roster.
        """
        request: dict[str, Any] = {
            "client_gravatar": client_gravatar,
            "include_custom_profile_fields": include_custom_profile_fields,
        }
        if user_ids and self.supports(384):
            return self.client.get_users({**request, "user_ids": list(user_ids)})

        default_filters = client_gravatar and not include_custom_profile_fields
        cached_users = self.user_cache.get_users() if default_filters else None
        if cached_users is not None:
            response: dict[str, Any] = {"result": "success", "members": cached_users}
        else:
            response = self.client.get_users(request)
            if response["result"] == "success" and default_filters:
                self.user_cache.set_users(response["members"])
        if user_ids is None or response.get("result") != "success":
            return response
        wanted = set(user_ids)
        members = [m for m in response["members"] if m.get("user_id") in wanted]
        return {**response, "members": members}

    def get_stream_topics(self, stream_id: int) -> dict[str, Any]:
        """Get recent topics for a stream."""
        return self.client.get_stream_topics(stream_id)

    def add_reaction(
        self, message_id: int, emoji_name: str, **kwargs: Any
    ) -> dict[str, Any]:
        """Add reaction to a message."""
        return self.client.add_reaction(
            {"message_id": message_id, "emoji_name": emoji_name, **kwargs}
        )

    def remove_reaction(
        self, message_id: int, emoji_name: str, **kwargs: Any
    ) -> dict[str, Any]:
        """Remove reaction from a message."""
        return self.client.remove_reaction(
            {"message_id": message_id, "emoji_name": emoji_name, **kwargs}
        )

    def get_stream(self, stream_id: int) -> dict[str, Any]:
        """Fetch one channel by ID (GET /streams/{id})."""
        return self.client.call_endpoint(
            f"streams/{stream_id}", method="GET", request={}
        )

    def get_stream_id(self, stream: int | str) -> dict[str, Any]:
        if isinstance(stream, int):
            try:
                response = self.get_stream(stream)
                if response.get("result") == "success":
                    return {**response, "stream_id": stream}
                return response
            except Exception:
                return {"result": "error", "msg": "Failed to fetch stream info"}
        return self.client.get_stream_id(stream)

    def get_subscribers(self, stream_id: int) -> dict[str, Any]:
        """Get subscribers for a stream by ID.

        Note: SDK's get_subscribers expects stream name, not ID.
        We use call_endpoint directly with stream_id for efficiency.
        """
        return self.client.call_endpoint(
            f"streams/{stream_id}/members", method="GET", request={}
        )

    def set_topic_visibility(
        self, stream_id: int, topic_name: str, visibility_policy: int
    ) -> dict[str, Any]:
        """Set a topic's visibility policy: 0 inherit, 1 muted, 2 unmuted, 3 followed.

        Uses POST /user_topics (FL 170; followed needs FL 219). Older servers
        only support muting through the legacy muted_topics endpoint.
        """
        if self.supports(170):
            if visibility_policy == 3 and not self.supports(219):
                return {"result": "error", "msg": "Following topics needs FL 219"}
            return self.client.call_endpoint(
                "user_topics",
                method="POST",
                request={
                    "stream_id": stream_id,
                    "topic": topic_name,
                    "visibility_policy": visibility_policy,
                },
            )
        if visibility_policy not in (0, 1):
            return {"result": "error", "msg": "Server only supports mute/unmute"}
        return self.client.call_endpoint(
            "users/me/subscriptions/muted_topics",
            method="PATCH",
            request={
                "op": "add" if visibility_policy else "remove",
                "stream_id": stream_id,
                "topic": topic_name,
            },
        )

    def edit_message(
        self,
        message_id: int,
        content: str | None = None,
        topic: str | None = None,
        propagate_mode: str = "change_one",
        send_notification_to_old_thread: bool = False,
        send_notification_to_new_thread: bool = True,
        stream_id: int | None = None,
    ) -> dict[str, Any]:
        """Edit a message."""
        request: dict[str, Any] = {"message_id": message_id}
        if content is not None:
            request["content"] = content
        if topic is not None:
            request["topic"] = topic
        if stream_id:
            request["stream_id"] = stream_id
        request["propagate_mode"] = propagate_mode
        request["send_notification_to_old_thread"] = send_notification_to_old_thread
        request["send_notification_to_new_thread"] = send_notification_to_new_thread

        return self.client.update_message(request)

    def get_user_by_email(
        self, email: str, include_custom_profile_fields: bool = False
    ) -> dict[str, Any]:
        """Fetch a single user by email."""
        return self.client.call_endpoint(
            f"users/{quote(email, safe='')}",
            method="GET",
            request={"include_custom_profile_fields": include_custom_profile_fields},
        )

    def get_user_by_id(
        self, user_id: int, include_custom_profile_fields: bool = False
    ) -> dict[str, Any]:
        """Fetch a single user by numeric ID."""
        return self.client.get_user_by_id(
            user_id, include_custom_profile_fields=include_custom_profile_fields
        )

    def get_message(
        self,
        message_id: int,
        *,
        apply_markdown: bool | None = None,
        fresh: bool = False,
    ) -> dict[str, Any]:
        """Fetch a message, optionally requesting raw Markdown for copying.

        Omitting apply_markdown preserves the SDK's default rendering behavior.
        """
        request: dict[str, Any] = (
            {} if apply_markdown is None else {"apply_markdown": apply_markdown}
        )
        if self.supports(334):
            request["allow_empty_topic_name"] = True

        return self.read_snapshots.fetch(
            {"endpoint": "message", "message_id": message_id, **request},
            lambda: self.client.call_endpoint(
                f"messages/{message_id}", method="GET", request=request
            ),
            use_cache=not fresh,
        )

    def register(self, **kwargs: Any) -> dict[str, Any]:
        """Register an event queue, with narrow operators in the server's names."""
        if kwargs.get("narrow"):
            kwargs["narrow"] = wire_narrow(kwargs["narrow"], self.supports)
        return self.client.register(**kwargs)

    def deregister(self, queue_id: str, timeout: float | None = None) -> dict[str, Any]:
        """Delete an event queue by ID."""
        return self.client.deregister(queue_id, timeout=timeout)

    def get_events(self, **kwargs: Any) -> dict[str, Any]:
        """Poll events from a queue (long-poll capable)."""
        timeout = kwargs.pop("timeout", 90)
        # The SDK's longpolling=True retries read timeouts forever, ignoring
        # retry_on_errors. Bound a poll and let the listener/caller decide retry.
        return self.client.call_endpoint(
            "events", method="GET", request=kwargs, timeout=timeout, longpolling=False
        )

    def upload_file(self, file_content: bytes, filename: str) -> dict[str, Any]:
        """Upload bytes under a file name; the response carries the file's URL."""
        file_obj = io.BytesIO(file_content)
        file_obj.name = filename
        return self.client.upload_file(file_obj)

    def get_daily_summary(
        self, streams: list[str] | None = None, hours_back: int = 24
    ) -> dict[str, Any]:
        """Count recent messages per channel, topic, and sender.

        Without explicit streams on FL 445+, one GET /messages over
        channels:public anchored at the cutoff date covers every public
        channel (up to 1000 messages; `truncated` reports more). Explicit
        streams or older servers fetch each channel separately.
        """
        cutoff = datetime.now(UTC) - timedelta(hours=hours_back)
        summary: dict[str, Any] = {
            "total_messages": 0,
            "streams": {},
            "top_senders": {},
            "time_range": f"Last {hours_back} hours",
        }

        def tally(stream_name: str, messages: list[dict[str, Any]]) -> None:
            stream = summary["streams"].setdefault(
                stream_name, {"message_count": 0, "topics": {}}
            )
            for msg in messages:
                summary["total_messages"] += 1
                stream["message_count"] += 1
                sender = msg.get("sender_full_name", "Unknown")
                summary["top_senders"][sender] = (
                    summary["top_senders"].get(sender, 0) + 1
                )
                topic = msg.get("subject")
                if topic:
                    stream["topics"][topic] = stream["topics"].get(topic, 0) + 1

        if not streams and self.supports(445):
            response = self.get_messages_raw(
                anchor="date",
                anchor_date=cutoff.replace(microsecond=0).isoformat(),
                num_before=0,
                num_after=1000,
                narrow=[{"operator": "channels", "operand": "public"}],
                apply_markdown=False,
            )
            if response.get("result") != "success":
                raise RuntimeError(response.get("msg", "Failed to fetch messages"))
            by_stream: dict[str, list[dict[str, Any]]] = {}
            for msg in response.get("messages", []):
                if msg.get("timestamp", 0) >= cutoff.timestamp():
                    name = str(msg.get("display_recipient", "Unknown"))
                    by_stream.setdefault(name, []).append(msg)
            for name, messages in by_stream.items():
                tally(name, messages)
            if not response.get("found_newest", True):
                summary["truncated"] = True
        else:
            if not streams:
                streams_response = self.get_streams()
                if streams_response["result"] != "success":
                    raise RuntimeError(
                        streams_response.get("msg", "Failed to fetch streams")
                    )
                streams = [
                    s["name"]
                    for s in streams_response["streams"]
                    if not s.get("invite_only", False)
                ]
            for stream_name in streams:
                messages_response = self.get_messages_from_stream(
                    stream_name, hours_back=hours_back
                )
                if messages_response.get("result") != "success":
                    summary.setdefault("unavailable_streams", []).append(stream_name)
                    continue
                tally(stream_name, messages_response.get("messages", []))

        summary["top_senders"] = dict(
            sorted(summary["top_senders"].items(), key=lambda x: x[1], reverse=True)[
                :10
            ]
        )
        return summary
