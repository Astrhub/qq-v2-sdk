"""Query the QQ Bot API v2 and follow paginated results."""

import json
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import quote

from ..errors import APIError, V2Error, ValidationError
from ..identifiers import text_id
from ..pagination import page_deadline
from ..protocol import RequestSpec, TransportIdentity
from ..transport.http import HTTPTransport
from ._extensions import merge_extra


def segment(value: str) -> str:
    """Validate and escape one opaque identifier as a URL segment."""
    return quote(text_id(value), safe="")


def page_cursor(value: str) -> str:
    """Validate the length of an opaque pagination cursor."""
    if not isinstance(value, str) or len(value) > 4096:
        raise ValidationError("invalid_cursor", "A bounded cursor string is required.")
    return value


def page_limit(value: int, maximum: int) -> int:
    """Require a page size within the endpoint limit."""
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValidationError("invalid_limit", f"Page size must be 1..{maximum}.")
    return value


def _response_id(value) -> str:
    """Validate a server-returned identifier in a paged response."""
    try:
        return text_id(value)
    except ValidationError as exc:
        raise APIError(
            exc.code,
            str(exc),
            status=502,
            phase="response_received",
        ) from None


def pagination_error(message: str) -> V2Error:
    """Report an incomplete traversal."""
    return V2Error("pagination_incomplete", message, status=502)


def native_user_info(data: dict) -> dict:
    """Check required profile fields without dropping extra QQ fields."""
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("username"), str)
        or not isinstance(data.get("avatar"), str)
        or type(data.get("allow_proactive_msg")) is not bool
    ):
        raise APIError(
            "invalid_user_info", "QQ user info is missing required fields.", status=502
        )
    if (
        "union_openid" in data
        and data["union_openid"] is not None
        and not isinstance(data["union_openid"], str)
    ):
        raise APIError(
            "invalid_user_info",
            "QQ user info union_openid must be a string.",
            status=502,
        )
    return data


_ANNOUNCE_QUERY_FIELDS = frozenset(
    {
        "cursor",
        "limit",
        "group_openid",
    }
)


class NativeReadMixin:
    """Read QQ resources and iterate over paginated results.

    Iterators can yield records before reporting an incomplete traversal.
    """

    http: HTTPTransport
    identity: TransportIdentity

    async def _native_read(self, path, *, params=None, json_body=None) -> Any:
        spec = RequestSpec(
            self.identity.robot.environment,
            "GET",
            path,
            params=params,
            json_body=json_body,
        )
        return (await self.http.request(spec)).data

    async def get_media_images(self, cursor: str | None = None) -> dict:
        """List one page of unexpired images, newest first."""
        params = {}
        if cursor is not None:
            params["cursor"] = page_cursor(cursor)
        return await self._native_read("/v2/media-images", params=params)

    async def get_gateway(self) -> dict:
        """Fetch the general WebSocket gateway URL."""
        return await self._native_read("/gateway")

    async def get_gateway_bot(self) -> dict:
        """Fetch the WebSocket URL, recommended shard count and session limits."""
        return await self._native_read("/gateway/bot")

    async def get_ws_url(self) -> dict:
        """Return the full bot gateway response, not just its URL."""
        return await self.get_gateway_bot()

    async def me(self) -> dict:
        """Fetch the authenticated bot's profile."""
        return await self._native_read("/users/@me")

    async def get_user_info(self, user_openid: str) -> dict:
        """Fetch a C2C profile using a user OpenID for this bot."""
        return native_user_info(
            await self._native_read(f"/v2/users/{segment(user_openid)}/info")
        )

    async def me_guilds(
        self, guild_id: str | None = None, limit: int = 100, desc: bool = False
    ) -> list:
        """List up to 100 guilds the bot has joined.

        Use `guild_id` as the cursor; `desc` selects records before it instead of after it.
        """
        page_limit(limit, 100)
        if type(desc) is not bool:
            raise ValidationError("invalid_params", "desc must be a boolean.")
        params: dict[str, int | str] = {"limit": limit}
        if guild_id is not None:
            params["before" if desc else "after"] = text_id(guild_id)
        return await self._native_read("/users/@me/guilds", params=params)

    async def get_message(self, channel_id: str, message_id: str) -> dict:
        """Fetch a message by channel and message ID."""
        return await self._native_read(
            f"/channels/{segment(channel_id)}/messages/{segment(message_id)}"
        )

    async def get_group_info(self, group_openid: str) -> dict:
        """Fetch group details for a bot approved by QQ for this endpoint."""
        return await self._native_read(f"/v2/groups/{segment(group_openid)}/info")

    async def get_group_bot_state(self, group_openid: str) -> dict:
        """Check the bot's role and group permissions with QQ approval."""
        return await self._native_read(f"/v2/groups/{segment(group_openid)}/bot_state")

    async def get_group_restrict_chat_setting(self, group_openid: str) -> dict:
        """Fetch current mute settings as a group administrator."""
        return await self._native_read(
            f"/v2/groups/{segment(group_openid)}/restrict_chat_setting"
        )

    async def get_group_member_blacklist(
        self, group_openid: str, cursor: str | None = None, limit: int | None = None
    ) -> dict:
        """Fetch up to 100 group blacklist entries per page (invitation only)."""
        params = {}
        if cursor is not None:
            params["cursor"] = page_cursor(cursor)
        if limit is not None:
            params["limit"] = page_limit(limit, 100)
        return await self._native_read(
            f"/v2/groups/{segment(group_openid)}/member_blacklist", params=params
        )

    async def get_group_join_requests(
        self, group_openid: str, cursor: str | None = None, limit: int | None = None
    ) -> dict:
        """List up to 50 join requests as a group administrator."""
        params = {}
        if cursor is not None:
            params["cursor"] = page_cursor(cursor)
        if limit is not None:
            params["limit"] = page_limit(limit, 50)
        return await self._native_read(
            f"/v2/groups/{segment(group_openid)}/join_request_list", params=params
        )

    async def get_group_announces(
        self,
        group_openid: str,
        cursor: str | None = None,
        limit: int | None = None,
        *,
        extra_query: dict[str, object] | None = None,
    ) -> dict:
        """List up to 50 group announcements with QQ approval."""
        params = {}
        if cursor is not None:
            params["cursor"] = page_cursor(cursor)
        if limit is not None:
            params["limit"] = page_limit(limit, 50)
        params = merge_extra(params, extra_query, _ANNOUNCE_QUERY_FIELDS)
        return await self._native_read(
            f"/v2/groups/{segment(group_openid)}/announces", params=params
        )

    async def get_join_approval_strategies(
        self, cursor: str | None = None, limit: int | None = None
    ) -> dict:
        """List up to 50 bot-wide join policies per page."""
        params = {}
        if cursor is not None:
            params["cursor"] = page_cursor(cursor)
        if limit is not None:
            params["limit"] = page_limit(limit, 50)
        page = await self._native_read(
            "/v2/groups/join_approval_strategy", params=params
        )
        if (
            not isinstance(page, dict)
            or not isinstance(page.get("strategies"), list)
            or not isinstance(page.get("next_cursor"), str)
            or any(not isinstance(item, dict) for item in page["strategies"])
        ):
            raise pagination_error("QQ returned an incomplete strategy page.")
        return page

    async def get_menu(self) -> dict:
        """Fetch the bot's current menu."""
        return await self._native_read("/v2/menu")

    async def get_panels(
        self, scope: str, cursor: str | None = None, limit: int | None = None
    ) -> dict:
        """List up to 50 panels for the group, C2C, channel or DM scope."""
        if not isinstance(scope, str) or scope not in {"c2c", "group", "channel", "dm"}:
            raise ValidationError(
                "invalid_scope", "Panel scope must be c2c, group, channel or dm."
            )
        params: dict[str, int | str] = {"scope": scope}
        if cursor is not None:
            params["cursor"] = page_cursor(cursor)
        if limit is not None:
            params["limit"] = page_limit(limit, 50)
        return await self._native_read("/v2/panels", params=params)

    async def get_panel(self, panel_id: str) -> dict:
        """Fetch a command panel and its current version."""
        return await self._native_read(f"/v2/panels/{segment(panel_id)}")

    async def get_guild(self, guild_id: str) -> dict:
        """Fetch guild details by ID."""
        return await self._native_read(f"/guilds/{segment(guild_id)}")

    async def get_channels(self, guild_id: str) -> list:
        """List channels in a guild."""
        return await self._native_read(f"/guilds/{segment(guild_id)}/channels")

    async def get_channel(self, channel_id: str) -> dict:
        """Fetch channel details by ID."""
        return await self._native_read(f"/channels/{segment(channel_id)}")

    async def get_guild_members(
        self, guild_id: str, after: str = "0", limit: int = 1
    ) -> list:
        """List up to 400 guild members after the supplied user ID."""
        return await self._native_read(
            f"/guilds/{segment(guild_id)}/members",
            params={"after": page_cursor(after), "limit": page_limit(limit, 400)},
        )

    async def get_guild_member(self, guild_id: str, user_id: str) -> dict:
        """Fetch a guild member by user ID."""
        return await self._native_read(
            f"/guilds/{segment(guild_id)}/members/{segment(user_id)}"
        )

    async def get_guild_role_members(
        self, guild_id: str, role_id: str, start_index: str = "0", limit: int = 1
    ) -> dict:
        """List up to 400 members of a role starting at the supplied index."""
        return await self._native_read(
            f"/guilds/{segment(guild_id)}/roles/{segment(role_id)}/members",
            params={
                "start_index": page_cursor(start_index),
                "limit": page_limit(limit, 400),
            },
        )

    async def get_voice_members(self, channel_id: str) -> list:
        """List users connected to a voice channel."""
        return await self._native_read(f"/channels/{segment(channel_id)}/voice/members")

    async def get_channel_online_nums(self, channel_id: str) -> dict:
        """Fetch the channel's current online user count."""
        return await self._native_read(f"/channels/{segment(channel_id)}/online_nums")

    async def get_guild_message_setting(self, guild_id: str) -> dict:
        """Check the guild's message frequency limits."""
        return await self._native_read(f"/guilds/{segment(guild_id)}/message/setting")

    async def get_guild_roles(self, guild_id: str) -> dict:
        """List the roles defined in a guild."""
        return await self._native_read(f"/guilds/{segment(guild_id)}/roles")

    async def get_channel_user_permissions(self, channel_id: str, user_id: str) -> dict:
        """Fetch a member's permissions in a channel."""
        return await self._native_read(
            f"/channels/{segment(channel_id)}/members/{segment(user_id)}/permissions"
        )

    async def get_channel_role_permissions(self, channel_id: str, role_id: str) -> dict:
        """Fetch a role's permissions in a channel."""
        return await self._native_read(
            f"/channels/{segment(channel_id)}/roles/{segment(role_id)}/permissions"
        )

    async def get_permissions(self, guild_id: str) -> list:
        """List the bot's API permissions in a guild."""
        return await self._native_read(f"/guilds/{segment(guild_id)}/api_permission")

    async def get_pins(self, channel_id: str) -> dict:
        """List pinned messages in a channel."""
        return await self._native_read(f"/channels/{segment(channel_id)}/pins")

    async def get_reaction_users(
        self,
        channel_id: str,
        message_id: str,
        emoji_type: int,
        emoji_id: str,
        cookie: str | None = None,
        limit: int = 20,
    ) -> dict:
        """List up to 50 users per page, passing the previous response's cookie unchanged."""
        if (
            not isinstance(emoji_type, int)
            or isinstance(emoji_type, bool)
            or emoji_type not in (1, 2)
        ):
            raise ValidationError("invalid_emoji", "QQ emoji type must be 1 or 2.")
        params: dict[str, int | str] = {"limit": page_limit(limit, 50)}
        if cookie is not None:
            params["cookie"] = page_cursor(cookie)
        path = f"/channels/{segment(channel_id)}/messages/{segment(message_id)}/reactions/{int(emoji_type)}/{segment(emoji_id)}"
        return await self._native_read(path, params=params)

    async def get_schedules(self, channel_id: str, since: str | None = None) -> list:
        """List channel schedules from the optional `since` timestamp in milliseconds."""
        if since is not None and (
            isinstance(since, bool)
            or not isinstance(since, (int, str))
            or not str(since).isdecimal()
            or not 0 <= int(since) <= 2**64 - 1
        ):
            raise ValidationError(
                "invalid_since",
                "Schedule since must be a uint64 millisecond timestamp.",
            )
        body = {"since": int(since)} if since is not None else None
        return await self._native_read(
            f"/channels/{segment(channel_id)}/schedules", json_body=body
        )

    async def get_schedule(self, channel_id: str, schedule_id: str) -> dict:
        """Fetch a scheduled event by channel and schedule ID."""
        return await self._native_read(
            f"/channels/{segment(channel_id)}/schedules/{segment(schedule_id)}"
        )

    async def get_threads(self, channel_id: str) -> dict:
        """List channel threads and check `is_finish` for completeness."""
        return await self._native_read(f"/channels/{segment(channel_id)}/threads")

    async def get_thread_detail(self, channel_id: str, thread_id: str) -> dict:
        """Fetch the contents of a forum thread."""
        return await self._native_read(
            f"/channels/{segment(channel_id)}/threads/{segment(thread_id)}"
        )

    async def _walk(
        self, fetch, *, field, next_field, first, terminal="", limit=200, end_field=None
    ):
        cursor, seen, total, size = first, set(), 0, 0
        async with page_deadline():
            for _ in range(limit):
                page = await fetch(cursor)
                if (
                    not isinstance(page, dict)
                    or not isinstance(page.get(field), list)
                    or not isinstance(page.get(next_field), str)
                ):
                    raise pagination_error("QQ returned an incomplete native page.")
                size += len(json.dumps(page, ensure_ascii=False).encode())
                if size > 4 * 1024 * 1024 or total + len(page[field]) > 5000:
                    raise pagination_error(
                        "Native pagination exceeded its bounded result size."
                    )
                for item in page[field]:
                    total += 1
                    yield item
                if end_field is not None:
                    if type(page.get(end_field)) is not bool:
                        raise pagination_error("QQ page omitted its completion flag.")
                    if page[end_field]:
                        return
                cursor = page[next_field]
                if cursor == terminal:
                    return
                if not cursor or cursor in seen or len(cursor) > 4096:
                    raise pagination_error(
                        "QQ returned a missing or repeated native cursor."
                    )
                seen.add(cursor)
        raise pagination_error("Native pagination exceeded its page limit.")

    async def iter_group_member_blacklist(
        self, group_openid: str
    ) -> AsyncIterator[dict]:
        """Iterate over the group blacklist (invitation only)."""
        async for item in self._walk(
            lambda cursor: self.get_group_member_blacklist(group_openid, cursor),
            field="users",
            next_field="next_cursor",
            first="",
        ):
            yield item

    async def iter_group_join_requests(self, group_openid: str) -> AsyncIterator[dict]:
        """Iterate over join requests as a group administrator."""
        async for item in self._walk(
            lambda cursor: self.get_group_join_requests(group_openid, cursor),
            field="list",
            next_field="next_cursor",
            first="",
        ):
            yield item

    async def iter_group_announces(self, group_openid: str) -> AsyncIterator[dict]:
        """Iterate over group announcements with QQ approval."""
        async for item in self._walk(
            lambda cursor: self.get_group_announces(group_openid, cursor),
            field="announces",
            next_field="next_cursor",
            first="",
        ):
            yield item

    async def iter_join_approval_strategies(self) -> AsyncIterator[dict]:
        """Iterate over the bot's join policies across pages."""
        async for item in self._walk(
            self.get_join_approval_strategies,
            field="strategies",
            next_field="next_cursor",
            first="",
        ):
            yield item

    async def iter_panels(self, scope: str) -> AsyncIterator[dict]:
        """Iterate over command panels for one conversation type."""
        async for item in self._walk(
            lambda cursor: self.get_panels(scope, cursor),
            field="records",
            next_field="next_cursor",
            first="",
            end_field="is_end",
        ):
            yield item

    async def iter_guild_role_members(
        self, guild_id: str, role_id: str, limit: int = 400
    ) -> AsyncIterator[dict]:
        """Iterate over role members until QQ returns a final cursor of 0."""
        async for item in self._walk(
            lambda cursor: self.get_guild_role_members(
                guild_id, role_id, cursor, limit
            ),
            field="data",
            next_field="next",
            first="0",
            terminal="0",
        ):
            yield item

    async def iter_reaction_users(
        self, channel_id: str, message_id: str, emoji_type: int, emoji_id: str
    ) -> AsyncIterator[dict]:
        """Iterate over users who reacted with the specified emoji."""
        cursor, seen, total, size = None, set(), 0, 0
        async with page_deadline():
            for _ in range(200):
                page = await self.get_reaction_users(
                    channel_id, message_id, emoji_type, emoji_id, cookie=cursor
                )
                if (
                    not isinstance(page, dict)
                    or not isinstance(page.get("users"), list)
                    or type(page.get("is_end")) is not bool
                ):
                    raise pagination_error(
                        "Reaction page lacks its users or completion flag."
                    )
                size += len(json.dumps(page, ensure_ascii=False).encode())
                if size > 4 * 1024 * 1024 or total + len(page["users"]) > 5000:
                    raise pagination_error(
                        "Reaction users exceeded their bounded result size."
                    )
                for user in page["users"]:
                    total += 1
                    yield user
                if page["is_end"]:
                    return
                next_cookie = page.get("cookie")
                if (
                    not isinstance(next_cookie, str)
                    or not next_cookie
                    or next_cookie in seen
                    or len(next_cookie) > 4096
                ):
                    raise pagination_error(
                        "QQ returned a missing or repeated reaction cookie."
                    )
                seen.add(next_cookie)
                cursor = next_cookie
        raise pagination_error("Reaction pagination exceeded its page limit.")

    async def iter_guild_members(
        self, guild_id: str, *, limit: int = 400
    ) -> AsyncIterator[dict]:
        """Page through guild members using the last user ID as the next cursor."""
        cursor, seen, total, size = "0", set(), 0, 0
        async with page_deadline():
            for _ in range(200):
                rows = await self.get_guild_members(guild_id, cursor, limit)
                if not isinstance(rows, list):
                    raise pagination_error("Guild membership response is not a list.")
                size += len(json.dumps(rows, ensure_ascii=False).encode())
                if size > 4 * 1024 * 1024 or total + len(rows) > 5000:
                    raise pagination_error(
                        "Guild members exceeded their bounded result size."
                    )
                if not rows:
                    return
                for row in rows:
                    if not isinstance(row, dict) or not isinstance(
                        row.get("user"), dict
                    ):
                        raise pagination_error(
                            "Guild member has no cursor-bearing user."
                        )
                    cursor = _response_id(row["user"].get("id"))
                    total += 1
                    yield row
                if cursor in seen:
                    raise pagination_error("QQ repeated a guild member cursor.")
                seen.add(cursor)
        raise pagination_error("Guild membership exceeded its page limit.")

    async def iter_me_guilds(
        self, *, limit: int = 100, desc: bool = False
    ) -> AsyncIterator[dict]:
        """Iterate over the guilds the bot has joined."""
        cursor, seen, total, size = None, set(), 0, 0
        async with page_deadline():
            for _ in range(200):
                rows = await self.me_guilds(cursor, limit, desc)
                if not isinstance(rows, list):
                    raise pagination_error("Bot guild response is not a list.")
                size += len(json.dumps(rows, ensure_ascii=False).encode())
                if size > 4 * 1024 * 1024 or total + len(rows) > 5000:
                    raise pagination_error(
                        "Bot guilds exceeded their bounded result size."
                    )
                if not rows:
                    return
                for row in rows:
                    if not isinstance(row, dict):
                        raise pagination_error("Guild page contains an invalid record.")
                    cursor = _response_id(row.get("id"))
                    total += 1
                    yield row
                if cursor in seen:
                    raise pagination_error("QQ repeated a guild cursor.")
                seen.add(cursor)
        raise pagination_error("Bot guild listing exceeded its page limit.")

    async def complete_threads(self, channel_id: str) -> list:
        """Return up to 5,000 threads only if QQ marks the result complete."""
        data = await self.get_threads(channel_id)
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("threads"), list)
            or type(data.get("is_finish")) is not int
            or data["is_finish"] != 1
            or len(data["threads"]) > 5000
        ):
            raise pagination_error(
                "QQ thread response has no documented continuation cursor."
            )
        return data["threads"]
