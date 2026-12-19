"""Manage guild members, channels, permissions and content."""

from ..errors import APIError, ValidationError
from ..identifiers import text_id
from .group_admin import ids
from .messages import _NativeWrites, segment


def patch_fields(fields: dict, allowed: set[str]) -> dict:
    """Reject empty updates and unsupported fields."""
    if not fields or fields.keys() - allowed:
        raise ValidationError(
            "invalid_params", "Specify supported nonempty mutation fields."
        )
    return fields


def mute_fields(end: str | None, seconds: str | None) -> dict:
    """Encode an absolute mute deadline or duration in seconds."""
    if end is None and seconds is None:
        raise ValidationError("invalid_mute", "Supply a mute end or relative seconds.")
    if any(
        not isinstance(value, str) or not value.isascii() or not value.isdecimal()
        for value in (end, seconds)
        if value is not None
    ):
        raise ValidationError(
            "invalid_mute", "Mute values are decimal strings in seconds."
        )
    return {
        **({"mute_end_timestamp": end} if end is not None else {}),
        **({"mute_seconds": seconds} if seconds is not None else {}),
    }


def role_fields(fields: dict) -> dict:
    """Validate role names, colors and display flags."""
    patch_fields(fields, {"name", "color", "hoist"})
    if "name" in fields and (not isinstance(fields["name"], str) or not fields["name"]):
        raise ValidationError("invalid_role", "A nonempty role name is required.")
    if "color" in fields and (
        type(fields["color"]) is not int or not 0 <= fields["color"] <= 2**32 - 1
    ):
        raise ValidationError("invalid_role", "Role color must be uint32.")
    if "hoist" in fields and (
        type(fields["hoist"]) is not int or fields["hoist"] not in (0, 1)
    ):
        raise ValidationError("invalid_role", "Role hoist must be 0 or 1.")
    return fields


def permission_fields(
    add: str | int | None, remove: str | int | None
) -> dict[str, str]:
    """Encode permission changes as decimal masks."""
    if add is None and remove is None:
        raise ValidationError(
            "invalid_permission", "Supply at least one permission mask."
        )
    result = {}
    for name, value in (("add", add), ("remove", remove)):
        if value is not None:
            if type(value) is int and value >= 0:
                value = str(value)
            if (
                not isinstance(value, str)
                or not value.isascii()
                or not value.isdecimal()
            ):
                raise ValidationError(
                    "invalid_permission", "Permission masks are decimal strings."
                )
            result[name] = value
    return result


def mute_batch_response(data: dict, requested: list[str]) -> None:
    """Report partial mute results without replaying the batch."""
    if not isinstance(data, dict) or not isinstance(data.get("user_ids"), list):
        raise APIError(
            "invalid_management_response",
            "QQ did not provide batch mute outcomes.",
            phase="result_unknown",
            status=502,
        )
    completed = data["user_ids"]
    if len(set(completed)) != len(completed) or any(
        type(value) is not str or value not in requested for value in completed
    ):
        raise APIError(
            "invalid_management_response",
            "QQ batch mute included unrelated members.",
            phase="result_unknown",
            status=502,
        )
    if len(completed) != len(requested):
        raise APIError(
            "partial_failure",
            "Only some guild members were changed; do not replay the batch.",
            phase="partial",
            status=502,
            details={
                "succeeded": completed,
                "failed": [value for value in requested if value not in completed],
            },
        )


class NativeGuildAdminMixin(_NativeWrites):
    """Manage guild resources on behalf of the bot."""

    async def create_channel(
        self,
        guild_id: str,
        name: str,
        type: int,
        sub_type: int,
        *,
        operation_id: str | None = None,
        **fields: object,
    ) -> dict:
        """Create a channel as a private-domain bot with administrator permissions."""
        if (
            not isinstance(name, str)
            or not name
            or type is None
            or not isinstance(type, int)
            or isinstance(type, bool)
            or type < 0
            or not isinstance(sub_type, int)
            or isinstance(sub_type, bool)
            or sub_type < 0
        ):
            raise ValidationError(
                "invalid_channel", "Channel name, type and subtype are required."
            )
        if fields.keys() - {
            "position",
            "parent_id",
            "private_type",
            "private_user_ids",
            "speak_permission",
            "application_id",
        }:
            raise ValidationError("invalid_channel", "Unknown channel creation field.")
        return await self._native_write(
            "POST",
            f"/guilds/{segment(guild_id)}/channels",
            {"name": name, "type": type, "sub_type": sub_type, **fields},
            kind="create_channel",
            operation_id=operation_id,
        )

    async def update_channel(
        self, channel_id: str, *, operation_id: str | None = None, **fields: object
    ) -> dict:
        """Update selected channel fields as a private-domain bot with administrator permissions."""
        body = patch_fields(
            fields,
            {"name", "position", "parent_id", "private_type", "speak_permission"},
        )
        return await self._native_write(
            "PATCH",
            f"/channels/{segment(channel_id)}",
            body,
            kind="update_channel",
            operation_id=operation_id,
        )

    async def delete_channel(
        self, channel_id: str, *, operation_id: str | None = None
    ) -> dict | None:
        """Permanently delete a channel as a private-domain bot with administrator permissions."""
        return await self._native_write(
            "DELETE",
            f"/channels/{segment(channel_id)}",
            None,
            kind="delete_channel",
            operation_id=operation_id,
        )

    async def get_delete_member(
        self,
        guild_id: str,
        user_id: str,
        add_blacklist: bool = False,
        delete_history_msg_days: int = 0,
        *,
        operation_id: str | None = None,
    ) -> dict | None:
        """Remove a guild member with an HTTP DELETE request.

        Despite the name, this has the same effect as `delete_guild_member`.
        """
        if (
            type(add_blacklist) is not bool
            or type(delete_history_msg_days) is not int
            or delete_history_msg_days not in (0, -1, 3, 7, 15, 30)
        ):
            raise ValidationError(
                "invalid_member_removal",
                "Supply a boolean and a documented history day range.",
            )
        return await self._native_write(
            "DELETE",
            f"/guilds/{segment(guild_id)}/members/{segment(user_id)}",
            {
                "add_blacklist": add_blacklist,
                "delete_history_msg_days": delete_history_msg_days,
            },
            kind="delete_guild_member",
            operation_id=operation_id,
        )

    async def delete_guild_member(
        self,
        guild_id: str,
        user_id: str,
        add_blacklist: bool = False,
        delete_history_msg_days: int = 0,
        *,
        operation_id: str | None = None,
    ) -> dict | None:
        """Remove a non-admin member as a private-domain bot with administrator permissions.

        Args:
            delete_history_msg_days: Keep messages with 0, recall all with -1, or recall
                the last 3, 7, 15 or 30 days.
        """
        return await self.get_delete_member(
            guild_id,
            user_id,
            add_blacklist,
            delete_history_msg_days,
            operation_id=operation_id,
        )

    async def mute_all(
        self,
        guild_id: str,
        mute_end_timestamp: str | None = None,
        mute_seconds: str | None = None,
        *,
        operation_id: str | None = None,
    ) -> dict | None:
        """Mute the guild until a deadline or for a duration in seconds."""
        return await self._native_write(
            "PATCH",
            f"/guilds/{segment(guild_id)}/mute",
            mute_fields(mute_end_timestamp, mute_seconds),
            kind="mute_all",
            operation_id=operation_id,
        )

    async def cancel_mute_all(
        self, guild_id: str, *, operation_id: str | None = None
    ) -> dict | None:
        """Lift the guild-wide mute."""
        return await self._native_write(
            "PATCH",
            f"/guilds/{segment(guild_id)}/mute",
            {"mute_end_timestamp": "0", "mute_seconds": "0"},
            kind="cancel_mute_all",
            operation_id=operation_id,
        )

    async def mute_member(
        self,
        guild_id: str,
        user_id: str,
        mute_end_timestamp: str | None = None,
        mute_seconds: str | None = None,
        *,
        operation_id: str | None = None,
    ) -> dict | None:
        """Mute one guild member until a deadline or for a duration in seconds."""
        return await self._native_write(
            "PATCH",
            f"/guilds/{segment(guild_id)}/members/{segment(user_id)}/mute",
            mute_fields(mute_end_timestamp, mute_seconds),
            kind="mute_guild_member",
            operation_id=operation_id,
        )

    async def mute_multi_member(
        self,
        guild_id: str,
        user_ids: list[str],
        mute_end_timestamp: str | None = None,
        mute_seconds: str | None = None,
        *,
        operation_id: str | None = None,
    ) -> dict | None:
        """Mute up to 5,000 guild members in one request."""
        body = {
            **mute_fields(mute_end_timestamp, mute_seconds),
            "user_ids": ids(user_ids, 5000),
        }
        return await self._native_write(
            "PATCH",
            f"/guilds/{segment(guild_id)}/mute",
            body,
            kind="mute_multi_member",
            operation_id=operation_id,
            response_check=lambda data: mute_batch_response(data, body["user_ids"]),
        )

    async def cancel_mute_multi_member(
        self, guild_id: str, user_ids: list[str], *, operation_id: str | None = None
    ) -> dict | None:
        """Lift mutes for up to 5,000 guild members in one request."""
        body = {
            "user_ids": ids(user_ids, 5000),
            "mute_end_timestamp": "0",
            "mute_seconds": "0",
        }
        return await self._native_write(
            "PATCH",
            f"/guilds/{segment(guild_id)}/mute",
            body,
            kind="cancel_mute_multi_member",
            operation_id=operation_id,
            response_check=lambda data: mute_batch_response(data, body["user_ids"]),
        )

    async def create_guild_role(
        self, guild_id: str, *, operation_id: str | None = None, **fields: object
    ) -> dict:
        """Create a role with a name, color or display flag."""
        return await self._native_write(
            "POST",
            f"/guilds/{segment(guild_id)}/roles",
            role_fields(fields),
            kind="create_guild_role",
            operation_id=operation_id,
        )

    async def update_guild_role(
        self,
        guild_id: str,
        role_id: str,
        *,
        operation_id: str | None = None,
        **fields: object,
    ) -> dict:
        """Change the supplied role fields and leave the others intact."""
        return await self._native_write(
            "PATCH",
            f"/guilds/{segment(guild_id)}/roles/{segment(role_id)}",
            role_fields(fields),
            kind="update_guild_role",
            operation_id=operation_id,
        )

    async def delete_guild_role(
        self, guild_id: str, role_id: str, *, operation_id: str | None = None
    ) -> dict | None:
        """Delete a role from the guild."""
        return await self._native_write(
            "DELETE",
            f"/guilds/{segment(guild_id)}/roles/{segment(role_id)}",
            None,
            kind="delete_guild_role",
            operation_id=operation_id,
        )

    async def create_guild_role_member(
        self,
        guild_id: str,
        role_id: str,
        user_id: str,
        channel_id: str | None = None,
        *,
        operation_id: str | None = None,
    ) -> dict | None:
        """Assign a guild role, specifying a channel for channel-scoped roles."""
        body = {
            "channel": {"id": text_id(channel_id)} if channel_id is not None else None
        }
        return await self._native_write(
            "PUT",
            f"/guilds/{segment(guild_id)}/members/{segment(user_id)}/roles/{segment(role_id)}",
            body,
            kind="create_guild_role_member",
            operation_id=operation_id,
        )

    async def delete_guild_role_member(
        self,
        guild_id: str,
        role_id: str,
        user_id: str,
        channel_id: str | None = None,
        *,
        operation_id: str | None = None,
    ) -> dict | None:
        """Revoke a guild role in the specified guild or channel."""
        body = {
            "channel": {"id": text_id(channel_id)} if channel_id is not None else None
        }
        return await self._native_write(
            "DELETE",
            f"/guilds/{segment(guild_id)}/members/{segment(user_id)}/roles/{segment(role_id)}",
            body,
            kind="delete_guild_role_member",
            operation_id=operation_id,
        )

    async def update_channel_user_permissions(
        self,
        channel_id: str,
        user_id: str,
        add: int | str | None = None,
        remove: int | str | None = None,
        *,
        operation_id: str | None = None,
    ) -> dict | None:
        """Grant or revoke channel permissions for a member using bitmasks."""
        return await self._native_write(
            "PUT",
            f"/channels/{segment(channel_id)}/members/{segment(user_id)}/permissions",
            permission_fields(add, remove),
            kind="update_channel_user_permissions",
            operation_id=operation_id,
        )

    async def update_channel_role_permissions(
        self,
        channel_id: str,
        role_id: str,
        add: int | str | None = None,
        remove: int | str | None = None,
        *,
        operation_id: str | None = None,
    ) -> dict | None:
        """Grant or revoke channel permissions for a role using bitmasks."""
        return await self._native_write(
            "PUT",
            f"/channels/{segment(channel_id)}/roles/{segment(role_id)}/permissions",
            permission_fields(add, remove),
            kind="update_channel_role_permissions",
            operation_id=operation_id,
        )

    async def post_permission_demand(
        self,
        guild_id: str,
        channel_id: str,
        api_identify: dict,
        desc: str,
        *,
        operation_id: str | None = None,
    ) -> dict:
        """Request access to a guild API and explain why the bot needs it."""
        if (
            not isinstance(api_identify, dict)
            or not api_identify
            or not isinstance(desc, str)
            or not desc
        ):
            raise ValidationError(
                "invalid_permission", "API identity and nonempty purpose are required."
            )
        return await self._native_write(
            "POST",
            f"/guilds/{segment(guild_id)}/api_permission/demand",
            {
                "channel_id": text_id(channel_id),
                "api_identify": api_identify,
                "desc": desc,
            },
            kind="post_permission_demand",
            operation_id=operation_id,
        )

    async def create_announce(
        self,
        guild_id: str,
        channel_id: str,
        message_id: str,
        *,
        operation_id: str | None = None,
    ) -> dict:
        """Use a channel message as a guild announcement."""
        return await self._native_write(
            "POST",
            f"/guilds/{segment(guild_id)}/announces",
            {"channel_id": text_id(channel_id), "message_id": text_id(message_id)},
            kind="create_announce",
            operation_id=operation_id,
        )

    async def create_recommend_announce(
        self,
        guild_id: str,
        announces_type: int,
        recommend_channels: list[dict],
        *,
        operation_id: str | None = None,
    ) -> dict:
        """Recommend up to three channels in a guild announcement."""
        if (
            type(announces_type) is not int
            or announces_type not in (0, 1)
            or not isinstance(recommend_channels, list)
            or len(recommend_channels) > 3
        ):
            raise ValidationError(
                "invalid_announce",
                "Use a documented announcement type and at most three channels.",
            )
        return await self._native_write(
            "POST",
            f"/guilds/{segment(guild_id)}/announces",
            {
                "announces_type": announces_type,
                "recommend_channels": recommend_channels,
            },
            kind="create_recommend_announce",
            operation_id=operation_id,
        )

    async def delete_announce(
        self, guild_id: str, message_id: str = "all", *, operation_id: str | None = None
    ) -> dict | None:
        """Remove one announcement by message ID or all announcements by default."""
        return await self._native_write(
            "DELETE",
            f"/guilds/{segment(guild_id)}/announces/{segment(message_id)}",
            None,
            kind="delete_announce",
            operation_id=operation_id,
        )

    async def put_pin(
        self, channel_id: str, message_id: str, *, operation_id: str | None = None
    ) -> dict | None:
        """Pin a channel message."""
        return await self._native_write(
            "PUT",
            f"/channels/{segment(channel_id)}/pins/{segment(message_id)}",
            None,
            kind="put_pin",
            operation_id=operation_id,
        )

    async def delete_pin(
        self, channel_id: str, message_id: str, *, operation_id: str | None = None
    ) -> dict | None:
        """Unpin a channel message."""
        return await self._native_write(
            "DELETE",
            f"/channels/{segment(channel_id)}/pins/{segment(message_id)}",
            None,
            kind="delete_pin",
            operation_id=operation_id,
        )

    async def put_reaction(
        self,
        channel_id: str,
        message_id: str,
        emoji_type: int,
        emoji_id: str,
        *,
        operation_id: str | None = None,
    ) -> dict | None:
        """Add an emoji reaction to a channel message."""
        if type(emoji_type) is not int or emoji_type not in (1, 2):
            raise ValidationError("invalid_emoji", "Emoji type must be 1 or 2.")
        return await self._native_write(
            "PUT",
            f"/channels/{segment(channel_id)}/messages/{segment(message_id)}/reactions/{emoji_type}/{segment(emoji_id)}",
            None,
            kind="put_reaction",
            operation_id=operation_id,
        )

    async def delete_reaction(
        self,
        channel_id: str,
        message_id: str,
        emoji_type: int,
        emoji_id: str,
        *,
        operation_id: str | None = None,
    ) -> dict | None:
        """Remove the bot's emoji reaction from a channel message."""
        if type(emoji_type) is not int or emoji_type not in (1, 2):
            raise ValidationError("invalid_emoji", "Emoji type must be 1 or 2.")
        return await self._native_write(
            "DELETE",
            f"/channels/{segment(channel_id)}/messages/{segment(message_id)}/reactions/{emoji_type}/{segment(emoji_id)}",
            None,
            kind="delete_reaction",
            operation_id=operation_id,
        )

    async def create_schedule(
        self,
        channel_id: str,
        name: str,
        start_timestamp: str,
        end_timestamp: str,
        jump_channel_id: str,
        remind_type: int,
        *,
        operation_id: str | None = None,
    ) -> dict:
        """Schedule a channel event using millisecond timestamps and reminder code 0 to 7."""
        return await self._native_write(
            "POST",
            f"/channels/{segment(channel_id)}/schedules",
            {
                "schedule": self._schedule(
                    name, start_timestamp, end_timestamp, jump_channel_id, remind_type
                )
            },
            kind="create_schedule",
            operation_id=operation_id,
        )

    async def update_schedule(
        self,
        channel_id: str,
        schedule_id: str,
        name: str,
        start_timestamp: str,
        end_timestamp: str,
        jump_channel_id: str,
        remind_type: int,
        *,
        operation_id: str | None = None,
    ) -> dict:
        """Reschedule a channel event using millisecond timestamps and reminder code 0 to 7."""
        return await self._native_write(
            "PATCH",
            f"/channels/{segment(channel_id)}/schedules/{segment(schedule_id)}",
            {
                "schedule": self._schedule(
                    name, start_timestamp, end_timestamp, jump_channel_id, remind_type
                )
            },
            kind="update_schedule",
            operation_id=operation_id,
        )

    @staticmethod
    def _schedule(name, start, end, jump, remind):
        if (
            not isinstance(name, str)
            or not name
            or type(remind) is not int
            or not 0 <= remind <= 7
        ):
            raise ValidationError(
                "invalid_schedule", "Provide a name and reminder kind 0..7."
            )
        for value in (start, end):
            if (
                not isinstance(value, str)
                or not value.isascii()
                or not value.isdecimal()
            ):
                raise ValidationError(
                    "invalid_schedule", "Use millisecond timestamps as decimal strings."
                )
        return {
            "name": name,
            "start_timestamp": start,
            "end_timestamp": end,
            "jump_channel_id": text_id(jump),
            "remind_type": str(remind),
        }

    async def delete_schedule(
        self, channel_id: str, schedule_id: str, *, operation_id: str | None = None
    ) -> dict | None:
        """Remove a scheduled event from a channel."""
        return await self._native_write(
            "DELETE",
            f"/channels/{segment(channel_id)}/schedules/{segment(schedule_id)}",
            None,
            kind="delete_schedule",
            operation_id=operation_id,
        )

    async def update_audio(
        self, channel_id: str, audio_control: dict, *, operation_id: str | None = None
    ) -> dict:
        """Control channel playback with an audio URL, text or status."""
        if (
            not isinstance(audio_control, dict)
            or audio_control.keys() - {"audio_url", "text", "status"}
            or not audio_control
        ):
            raise ValidationError(
                "invalid_audio", "Use official audio_url, text and status fields."
            )
        return await self._native_write(
            "POST",
            f"/channels/{segment(channel_id)}/audio",
            audio_control,
            kind="update_audio",
            operation_id=operation_id,
        )

    async def on_microphone(
        self, channel_id: str, *, operation_id: str | None = None
    ) -> dict:
        """Enable the bot's microphone in an audio channel."""
        return await self._native_write(
            "PUT",
            f"/channels/{segment(channel_id)}/mic",
            {},
            kind="on_microphone",
            operation_id=operation_id,
        )

    async def off_microphone(
        self, channel_id: str, *, operation_id: str | None = None
    ) -> dict:
        """Disable the bot's microphone in an audio channel."""
        return await self._native_write(
            "DELETE",
            f"/channels/{segment(channel_id)}/mic",
            {},
            kind="off_microphone",
            operation_id=operation_id,
        )

    async def post_thread(
        self,
        channel_id: str,
        title: str,
        content: str,
        format: int,
        *,
        operation_id: str | None = None,
    ) -> dict:
        """Publish a forum thread with a format code from 1 to 4."""
        if (
            not isinstance(title, str)
            or not title
            or not isinstance(content, str)
            or type(format) is not int
            or format not in (1, 2, 3, 4)
        ):
            raise ValidationError(
                "invalid_thread", "Thread title, content and format 1..4 are required."
            )
        return await self._native_write(
            "PUT",
            f"/channels/{segment(channel_id)}/threads",
            {"title": title, "content": content, "format": format},
            kind="post_thread",
            operation_id=operation_id,
        )

    async def delete_thread(
        self, channel_id: str, thread_id: str, *, operation_id: str | None = None
    ) -> dict | None:
        """Delete a forum thread from its channel."""
        return await self._native_write(
            "DELETE",
            f"/channels/{segment(channel_id)}/threads/{segment(thread_id)}",
            None,
            kind="delete_thread",
            operation_id=operation_id,
        )
