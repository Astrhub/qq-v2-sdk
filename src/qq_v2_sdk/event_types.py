"""Describe QQ dispatch payloads and check their top-level fields."""

from dataclasses import dataclass
from typing import Literal, TypedDict, get_args, get_origin

from .catalog import EVENT_NAMES


class User(TypedDict, total=False):
    """Identify a user by the fields QQ supplies for the current conversation."""

    id: str
    member_openid: str
    user_openid: str
    username: str
    bot: bool
    avatar: str
    member_nickname: str
    member_role: str
    union_openid: str
    union_user_account: str


class GroupMentionsUser(User, total=False):
    """Distinguish mentions of the bot from mentions of other group members."""

    is_you: bool
    scope: str


class C2CNudgeUser(User, total=False):
    """Describe a participant in a direct nudge."""


class GroupNudgeUser(User, total=False):
    """Describe a participant in a group nudge."""

    is_you: bool


NudgeParticipant = C2CNudgeUser | GroupNudgeUser
Nudge = TypedDict(
    "Nudge",
    {
        "from": NudgeParticipant,
        "to": NudgeParticipant,
        "action": str,
    },
    total=False,
)


class Guild(TypedDict, total=False):
    """Describe a guild and its membership limits."""

    id: str
    name: str
    icon: str
    owner_id: str
    member_count: int
    max_members: int
    description: str
    joined_at: str
    op_user_id: str


class Channel(TypedDict, total=False):
    """Identify a channel within its parent guild."""

    id: str
    guild_id: str
    name: str
    type: int
    sub_type: int
    owner_id: str
    op_user_id: str


class GuildMember(TypedDict, total=False):
    """Associate a guild user with a nickname, roles and join time."""

    guild_id: str
    joined_at: str
    nick: str
    op_user_id: str
    roles: list[str]
    user: User


class _MessageFields(TypedDict, total=False):
    id: str
    author: User
    content: str
    timestamp: str
    guild_id: str
    channel_id: str
    group_openid: str
    union_group_openid: str
    member: GuildMember
    attachments: list[dict[str, object]]


class _Mentions(TypedDict, total=False):
    mentions: list[User]


class _GroupMentions(TypedDict, total=False):
    mentions: list[GroupMentionsUser]


class _MessageDetails(TypedDict, total=False):
    message_type: int
    nudge: Nudge
    message_scene: dict[str, object]
    msg_elements: list[dict[str, object]]
    seq: int


class Message(_MessageFields, _Mentions, _MessageDetails, total=False):
    """Represent message content, references to participants and attachments."""


class GroupMessage(_MessageFields, _GroupMentions, _MessageDetails, total=False):
    """Include group-specific mention details in a message."""


class GroupMember(TypedDict, total=False):
    """Identify a member within a QQ group."""

    timestamp: int
    group_openid: str
    member_openid: str
    user_openid: (
        str  # GROUP_MEMBER_ADD identifies members by member_openid, not user_openid.
    )
    union_group_openid: str


class GroupOperation(TypedDict, total=False):
    """Identify the member who changed the bot's status in a group."""

    timestamp: int
    group_openid: str
    op_member_openid: str
    union_group_openid: str


class BotPermissionItem(TypedDict, total=False):
    """Indicate whether the group owner authorized a bot permission."""

    permission: str
    group_authorized: bool


class BotPermissionChangeItem(TypedDict, total=False):
    """Indicate whether a changed permission is now enabled."""

    permission: str
    enabled: bool


class GroupBotProactiveMsgChange(TypedDict, total=False):
    """Compare the previous and current settings for proactive group messages."""

    timestamp: int
    group_openid: str
    bot_openid: str
    op_member_openid: str
    allow_proactive_msg: bool
    previous_allow_proactive_msg: bool


class GroupBotRecvScopeChange(TypedDict, total=False):
    """Compare the sets of group messages the bot can receive."""

    timestamp: int
    group_openid: str
    bot_openid: str
    op_member_openid: str
    recv_msg_setting: str
    previous_recv_msg_setting: str


class GroupBotPermissionChange(TypedDict, total=False):
    """List the bot permissions changed by a group administrator."""

    timestamp: int
    group_openid: str
    bot_openid: str
    op_member_openid: str
    changes: list[BotPermissionChangeItem]


class GroupMemberRoleChange(TypedDict, total=False):
    """Describe a role change and any associated administrator permissions."""

    timestamp: int
    group_openid: str
    member_openid: str
    op_member_openid: str
    member_role: str
    previous_member_role: str
    admin_permissions: list[BotPermissionItem]


class FriendOperation(TypedDict, total=False):
    """Describe a friend change and its source when available."""

    timestamp: int
    openid: str
    scene: int
    scene_param: str
    author: User
    short_code: str
    union_openid: str


class C2COperation(TypedDict, total=False):
    """Identify the user who changed C2C message delivery settings."""

    timestamp: int
    openid: str


class JoinRequest(TypedDict, total=False):
    """Describe a group application and its verification details."""

    group_openid: str
    join_request_id: str
    member_openid: str
    username: str
    apply_at: str
    apply_source: str
    invited_by: str
    verify_info: dict[str, object]
    auto_approved: dict[str, object]
    risk_tips: str
    union_openid: str
    bot: bool


class Interaction(TypedDict, total=False):
    """Identify an interaction and the conversation that triggered it."""

    id: str
    type: int
    scene: str
    chat_type: int
    timestamp: str
    guild_id: str
    channel_id: str
    user_openid: str
    group_openid: str
    group_member_openid: str
    data: dict[str, object]
    version: int
    application_id: str


class Reaction(TypedDict, total=False):
    """Associate an emoji and a user with the reaction target."""

    user_id: str
    emoji: dict[str, object]
    channel_id: str
    guild_id: str
    target: dict[str, object]


class Audit(TypedDict, total=False):
    """Link a moderation decision to a message and its audit ID."""

    audit_id: str
    audit_time: str
    channel_id: str
    create_time: str
    guild_id: str
    message_id: str


class Forum(TypedDict, total=False):
    """Describe a forum thread, post, reply or moderation result."""

    guild_id: str | int
    channel_id: str | int
    author_id: str | int
    thread_info: dict[str, object]
    post_info: dict[str, object]
    reply_info: dict[str, object]
    thread_id: str
    post_id: str
    reply_id: str
    type: int
    result: int
    err_msg: str


class Audio(TypedDict, total=False):
    """Describe playback or participation in a voice or live channel."""

    guild_id: str
    channel_id: str
    audio_url: str
    text: str
    channel_type: int
    user_id: str


class SubscribeStatus(TypedDict, total=False):
    """Report subscription results for a group or user."""

    group_openid: str
    openid: str
    result: list[dict[str, object]]


class Ready(TypedDict, total=False):
    """Provide the session ID and bot identity for a new WebSocket session."""

    version: int
    session_id: str
    user: User
    shard: list[int]


class GuildNotice(TypedDict):
    """Distinguish guild creation, updates and deletion."""

    t: Literal["GUILD_CREATE", "GUILD_UPDATE", "GUILD_DELETE"]
    d: Guild


class ChannelNotice(TypedDict):
    """Distinguish channel creation, updates and deletion."""

    t: Literal["CHANNEL_CREATE", "CHANNEL_UPDATE", "CHANNEL_DELETE"]
    d: Channel


class MemberNotice(TypedDict):
    """Distinguish guild members joining, changing details or leaving."""

    t: Literal["GUILD_MEMBER_ADD", "GUILD_MEMBER_UPDATE", "GUILD_MEMBER_REMOVE"]
    d: GuildMember


class ChatNotice(TypedDict):
    """Identify channel, direct and C2C message events by dispatch name."""

    t: Literal[
        "MESSAGE_CREATE",
        "MESSAGE_DELETE",
        "AT_MESSAGE_CREATE",
        "PUBLIC_MESSAGE_DELETE",
        "DIRECT_MESSAGE_CREATE",
        "DIRECT_MESSAGE_DELETE",
        "C2C_MESSAGE_CREATE",
    ]
    d: Message


class GroupChatNotice(TypedDict):
    """Distinguish group mentions from other incoming group messages."""

    t: Literal["GROUP_AT_MESSAGE_CREATE", "GROUP_MESSAGE_CREATE"]
    d: GroupMessage


class GroupMemberNotice(TypedDict):
    """Distinguish members joining a group from members leaving it."""

    t: Literal["GROUP_MEMBER_ADD", "GROUP_MEMBER_REMOVE"]
    d: GroupMember


class GroupActionNotice(TypedDict):
    """Track bot membership and group message delivery changes."""

    t: Literal[
        "GROUP_ADD_ROBOT", "GROUP_DEL_ROBOT", "GROUP_MSG_REJECT", "GROUP_MSG_RECEIVE"
    ]
    d: GroupOperation


class GroupBotProactiveMsgChangeNotice(TypedDict):
    """Report a change to the bot's permission to send proactive messages."""

    t: Literal["GROUP_BOT_PROACTIVE_MSG_CHANGE"]
    d: GroupBotProactiveMsgChange


class GroupBotRecvScopeChangeNotice(TypedDict):
    """Report a change to the bot's group message subscription scope."""

    t: Literal["GROUP_BOT_RECV_SCOPE_CHANGE"]
    d: GroupBotRecvScopeChange


class GroupBotPermissionChangeNotice(TypedDict):
    """Report which bot permissions changed in a group."""

    t: Literal["GROUP_BOT_PERMISSION_CHANGE"]
    d: GroupBotPermissionChange


class GroupMemberRoleChangeNotice(TypedDict):
    """Report a group member's new role and previous role."""

    t: Literal["GROUP_MEMBER_ROLE_CHANGE"]
    d: GroupMemberRoleChange


class FriendNotice(TypedDict):
    """Distinguish a friend addition from a removal."""

    t: Literal["FRIEND_ADD", "FRIEND_DEL"]
    d: FriendOperation


class C2CNotice(TypedDict):
    """Distinguish users opting in to C2C messages from those opting out."""

    t: Literal["C2C_MSG_REJECT", "C2C_MSG_RECEIVE"]
    d: C2COperation


class JoinNotice(TypedDict):
    """Report a request to join a group."""

    t: Literal["GROUP_JOIN_REQUEST"]
    d: JoinRequest


class InteractionNotice(TypedDict):
    """Deliver a new interaction for acknowledgement."""

    t: Literal["INTERACTION_CREATE"]
    d: Interaction


class ReactionNotice(TypedDict):
    """Distinguish added reactions from removed reactions."""

    t: Literal["MESSAGE_REACTION_ADD", "MESSAGE_REACTION_REMOVE"]
    d: Reaction


class AuditNotice(TypedDict):
    """Distinguish approved messages from rejected messages."""

    t: Literal["MESSAGE_AUDIT_PASS", "MESSAGE_AUDIT_REJECT"]
    d: Audit


class ForumNotice(TypedDict):
    """Identify forum activity and publication review results."""

    t: Literal[
        "FORUM_THREAD_CREATE",
        "FORUM_THREAD_UPDATE",
        "FORUM_THREAD_DELETE",
        "FORUM_POST_CREATE",
        "FORUM_POST_DELETE",
        "FORUM_REPLY_CREATE",
        "FORUM_REPLY_DELETE",
        "FORUM_PUBLISH_AUDIT_RESULT",
        "OPEN_FORUM_THREAD_CREATE",
        "OPEN_FORUM_THREAD_UPDATE",
        "OPEN_FORUM_THREAD_DELETE",
        "OPEN_FORUM_POST_CREATE",
        "OPEN_FORUM_POST_DELETE",
        "OPEN_FORUM_REPLY_CREATE",
        "OPEN_FORUM_REPLY_DELETE",
    ]
    d: Forum


class AudioNotice(TypedDict):
    """Distinguish playback and microphone events from channel attendance."""

    t: Literal[
        "AUDIO_START",
        "AUDIO_FINISH",
        "AUDIO_ON_MIC",
        "AUDIO_OFF_MIC",
        "AUDIO_OR_LIVE_CHANNEL_MEMBER_ENTER",
        "AUDIO_OR_LIVE_CHANNEL_MEMBER_EXIT",
    ]
    d: Audio


class SubscribeNotice(TypedDict):
    """Report the outcome of a subscription request."""

    t: Literal["SUBSCRIBE_MESSAGE_STATUS"]
    d: SubscribeStatus


class ReadyNotice(TypedDict):
    """Mark the start of a new WebSocket session."""

    t: Literal["READY"]
    d: Ready


class ResumedNotice(TypedDict):
    """Mark successful WebSocket session recovery."""

    t: Literal["RESUMED"]
    d: Literal[""]


TypedNotice = (
    GuildNotice
    | ChannelNotice
    | MemberNotice
    | ChatNotice
    | GroupChatNotice
    | GroupMemberNotice
    | GroupActionNotice
    | GroupBotProactiveMsgChangeNotice
    | GroupBotRecvScopeChangeNotice
    | GroupBotPermissionChangeNotice
    | GroupMemberRoleChangeNotice
    | FriendNotice
    | C2CNotice
    | JoinNotice
    | InteractionNotice
    | ReactionNotice
    | AuditNotice
    | ForumNotice
    | AudioNotice
    | SubscribeNotice
    | ReadyNotice
    | ResumedNotice
)


@dataclass(frozen=True)
class EventShape:
    """Describe the fields required to validate a dispatch body."""

    family: str
    source: str
    required: tuple[str, ...]
    fields: tuple[str, ...]
    types: dict[str, object]
    documented_body: bool = True


_BASE = "https://bot.q.qq.com/wiki/develop/api-v2/"
_AUTO = _BASE + "autogen/event/"
_CHANNEL = _BASE + "server-inter/channel/"


def shape(family, source, required=(), fields=(), documented_body=True):
    """Build a dispatch schema from a mapping of field names to annotations."""
    return EventShape(
        family, source, tuple(required), tuple(fields), dict(fields), documented_body
    )


SHAPES: dict[str, EventShape] = {}


def add(names, family, source, required=(), fields=(), documented_body=True):
    """Register a shared schema for space-separated dispatch names."""
    for name in names.split():
        if name in SHAPES:
            raise ValueError(f"Duplicate event contract: {name}")
        actual_source = (
            _AUTO + name.lower() + ".html" if source.startswith(_AUTO) else source
        )
        SHAPES[name] = shape(family, actual_source, required, fields, documented_body)


add(
    "GUILD_CREATE GUILD_UPDATE GUILD_DELETE",
    "guild",
    _AUTO + "guild_create.html",
    ("id",),
    Guild.__annotations__,
)
add(
    "CHANNEL_CREATE CHANNEL_UPDATE CHANNEL_DELETE",
    "channel",
    _AUTO + "channel_create.html",
    ("id", "guild_id"),
    Channel.__annotations__,
)
add(
    "GUILD_MEMBER_ADD GUILD_MEMBER_UPDATE GUILD_MEMBER_REMOVE",
    "guild_member",
    _CHANNEL + "role/guild_member.html",
    ("guild_id", "user"),
    GuildMember.__annotations__,
)
add(
    "MESSAGE_CREATE AT_MESSAGE_CREATE DIRECT_MESSAGE_CREATE",
    "channel_message",
    _CHANNEL + "message/event.html",
    ("id", "author", "guild_id", "channel_id"),
    Message.__annotations__,
)
add(
    "MESSAGE_DELETE PUBLIC_MESSAGE_DELETE DIRECT_MESSAGE_DELETE",
    "channel_message",
    "botpy 1.2.1 connection.py; current dedicated payload page not confirmed",
    (),
    Message.__annotations__,
    False,
)
add(
    "GROUP_MESSAGE_CREATE GROUP_AT_MESSAGE_CREATE",
    "group_message",
    _AUTO + "group_message_create.html",
    ("id", "author", "group_openid"),
    GroupMessage.__annotations__,
)
add(
    "C2C_MESSAGE_CREATE",
    "c2c_message",
    _AUTO + "c2c_message_create.html",
    ("id", "author"),
    Message.__annotations__,
)
add(
    "GROUP_MEMBER_ADD GROUP_MEMBER_REMOVE",
    "group_member",
    _AUTO + "group_member_add.html",
    ("timestamp", "group_openid", "member_openid"),
    GroupMember.__annotations__,
)
add(
    "GROUP_ADD_ROBOT GROUP_DEL_ROBOT GROUP_MSG_REJECT GROUP_MSG_RECEIVE",
    "group_operation",
    _AUTO + "group_add_robot.html",
    ("timestamp", "group_openid", "op_member_openid"),
    GroupOperation.__annotations__,
)
add(
    "FRIEND_ADD FRIEND_DEL",
    "friend",
    _AUTO + "friend_add.html",
    ("timestamp", "openid"),
    FriendOperation.__annotations__,
)
add(
    "C2C_MSG_REJECT C2C_MSG_RECEIVE",
    "c2c_operation",
    _AUTO + "c2c_msg_receive.html",
    ("timestamp", "openid"),
    C2COperation.__annotations__,
)
add(
    "GROUP_JOIN_REQUEST",
    "join_request",
    _AUTO + "group_join_request.html",
    ("group_openid", "join_request_id", "member_openid", "apply_at"),
    JoinRequest.__annotations__,
)
add(
    "GROUP_BOT_PROACTIVE_MSG_CHANGE",
    "group_bot_proactive_msg",
    _AUTO + "group_bot_proactive_msg_change.html",
    (
        "timestamp",
        "group_openid",
        "bot_openid",
        "op_member_openid",
        "allow_proactive_msg",
        "previous_allow_proactive_msg",
    ),
    GroupBotProactiveMsgChange.__annotations__,
)
add(
    "GROUP_BOT_RECV_SCOPE_CHANGE",
    "group_bot_recv_scope",
    _AUTO + "group_bot_recv_scope_change.html",
    (
        "timestamp",
        "group_openid",
        "bot_openid",
        "op_member_openid",
        "recv_msg_setting",
        "previous_recv_msg_setting",
    ),
    GroupBotRecvScopeChange.__annotations__,
)
add(
    "GROUP_BOT_PERMISSION_CHANGE",
    "group_bot_permission",
    _AUTO + "group_bot_permission_change.html",
    ("timestamp", "group_openid", "bot_openid", "op_member_openid", "changes"),
    GroupBotPermissionChange.__annotations__,
)
add(
    "GROUP_MEMBER_ROLE_CHANGE",
    "group_member_role",
    _AUTO + "group_member_role_change.html",
    (
        "timestamp",
        "group_openid",
        "member_openid",
        "op_member_openid",
        "member_role",
        "previous_member_role",
    ),
    GroupMemberRoleChange.__annotations__,
)
add(
    "INTERACTION_CREATE",
    "interaction",
    _AUTO + "interaction_create.html",
    ("id", "type", "scene", "timestamp"),
    Interaction.__annotations__,
)
add(
    "MESSAGE_REACTION_ADD MESSAGE_REACTION_REMOVE",
    "reaction",
    _BASE + "server-inter/message/trans/emoji.html",
    ("user_id", "emoji", "channel_id", "guild_id", "target"),
    Reaction.__annotations__,
)
add(
    "MESSAGE_AUDIT_PASS MESSAGE_AUDIT_REJECT",
    "audit",
    _CHANNEL + "message/event.html",
    ("audit_id", "guild_id", "channel_id", "message_id"),
    Audit.__annotations__,
)
add(
    "OPEN_FORUM_THREAD_CREATE OPEN_FORUM_THREAD_UPDATE OPEN_FORUM_THREAD_DELETE OPEN_FORUM_POST_CREATE "
    "OPEN_FORUM_POST_DELETE OPEN_FORUM_REPLY_CREATE OPEN_FORUM_REPLY_DELETE",
    "open_forum",
    _CHANNEL + "content/forum/open_forum.html",
    ("guild_id", "channel_id", "author_id"),
    Forum.__annotations__,
)
add(
    "FORUM_THREAD_CREATE FORUM_THREAD_UPDATE FORUM_THREAD_DELETE",
    "forum_thread",
    _CHANNEL + "content/forum/forum.html",
    ("guild_id", "channel_id", "author_id", "thread_info"),
    Forum.__annotations__,
)
add(
    "FORUM_POST_CREATE FORUM_POST_DELETE",
    "forum_post",
    _CHANNEL + "content/forum/forum.html",
    ("guild_id", "channel_id", "author_id", "post_info"),
    Forum.__annotations__,
)
add(
    "FORUM_REPLY_CREATE FORUM_REPLY_DELETE",
    "forum_reply",
    _CHANNEL + "content/forum/forum.html",
    ("guild_id", "channel_id", "author_id", "reply_info"),
    Forum.__annotations__,
)
add(
    "FORUM_PUBLISH_AUDIT_RESULT",
    "forum_audit",
    _CHANNEL + "content/forum/forum.html",
    ("guild_id", "channel_id", "author_id", "type", "result"),
    Forum.__annotations__,
)
add(
    "AUDIO_OR_LIVE_CHANNEL_MEMBER_ENTER AUDIO_OR_LIVE_CHANNEL_MEMBER_EXIT",
    "audio_member",
    _CHANNEL + "role/audio_or_live_channel_member.html",
    ("guild_id", "channel_id", "channel_type", "user_id"),
    Audio.__annotations__,
)
add(
    "AUDIO_START AUDIO_FINISH AUDIO_ON_MIC AUDIO_OFF_MIC",
    "audio_action",
    _CHANNEL + "content/audio/model.html",
    ("guild_id", "channel_id"),
    Audio.__annotations__,
)
add(
    "SUBSCRIBE_MESSAGE_STATUS",
    "subscription",
    _AUTO + "subscribe_message_status.html",
    ("result",),
    SubscribeStatus.__annotations__,
)
add(
    "READY",
    "ready",
    _BASE + "dev-prepare/interface-framework/reference.html",
    ("session_id", "user"),
    Ready.__annotations__,
)
add(
    "RESUMED",
    "resumed",
    _BASE + "dev-prepare/interface-framework/reference.html",
    (),
    {"d": str},
)

if set(SHAPES) != EVENT_NAMES:
    raise AssertionError("Event body contracts must cover every dispatch name")


def _matches(expected, value):
    if expected in (str, int, bool, float):
        return type(value) is expected
    if isinstance(expected, type) and hasattr(expected, "__required_keys__"):
        return isinstance(value, dict)
    origin = get_origin(expected)
    if origin in (list, dict):
        return isinstance(value, origin)
    if get_args(expected):
        return any(_matches(option, value) for option in get_args(expected))
    return True


def missing_fields(name: str, data: object) -> tuple[str, ...]:
    """List required fields that are absent, empty or incorrectly typed."""
    spec = SHAPES.get(name)
    if spec is None:
        return ()
    if name == "RESUMED":
        return () if data == "" or isinstance(data, dict) else ("d",)
    if not isinstance(data, dict):
        return ("d",)
    return tuple(
        key
        for key in spec.required
        if key not in data
        or data[key] is None
        or not _matches(spec.types.get(key), data[key])
        or isinstance(data[key], str)
        and not data[key]
    )


def invalid_fields(name: str, data: object) -> tuple[str, ...]:
    """List present, non-null fields with unexpected top-level types."""
    spec = SHAPES.get(name)
    if spec is None or not isinstance(data, dict):
        return ()
    return tuple(
        key
        for key, expected in spec.types.items()
        if key in data and data[key] is not None and not _matches(expected, data[key])
    )
