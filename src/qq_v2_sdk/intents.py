"""Select QQ event families for a WebSocket subscription."""

from __future__ import annotations

from .catalog import CONNECTION_EVENTS, EVENT_FAMILIES, EVENT_INTENTS

_ALL = sum(1 << bit for bit, _ in EVENT_FAMILIES.values())
_MASK = (1 << 32) - 1


def _flag(family: str) -> property:
    mask = 1 << EVENT_FAMILIES[family][0]

    def get(intents: Intents) -> bool:
        return bool(intents._value & mask)

    def set_flag(intents: Intents, enabled: bool) -> None:
        if not isinstance(enabled, bool):
            raise TypeError(f"{family.lower()} must be a boolean")
        if enabled:
            intents._value |= mask
        else:
            intents._value &= ~mask

    return property(get, set_flag, doc=f"Subscribe to the {family} event family.")


class Intents:
    """Choose which event families the gateway should deliver.

    Set flags in place or use `|`, `&`, `-` and `~` to create new selections.
    `-` removes selected bits; `~` returns the complement of known bits only.

    Args:
        value: Use only bits defined in the QQ event catalog.

    Attributes:
        guilds: Guild and channel changes.
        guild_members: Guild membership changes.
        guild_messages: Guild message creation and deletion.
        guild_message_reactions: Reactions added or removed.
        direct_message: Guild direct messages.
        open_forum_event: Public forum threads, posts and replies.
        audio_or_live_channel_member: Voice and live channel attendance.
        group_member_event: Group membership changes and join requests.
        group_and_c2c_event: Group and C2C messages and changes to bot relationships.
        interaction: Interactive callbacks.
        message_audit: Message review decisions.
        forums_event: Forum activity and publication reviews.
        audio_action: Audio playback and microphone events.
        public_guild_messages: Public guild mentions and deletions.
    """

    __slots__ = ("_value",)

    guilds = _flag("GUILDS")
    guild_members = _flag("GUILD_MEMBERS")
    guild_messages = _flag("GUILD_MESSAGES")
    guild_message_reactions = _flag("GUILD_MESSAGE_REACTIONS")
    direct_message = _flag("DIRECT_MESSAGE")
    open_forum_event = _flag("OPEN_FORUM_EVENT")
    audio_or_live_channel_member = _flag("AUDIO_OR_LIVE_CHANNEL_MEMBER")
    group_member_event = _flag("GROUP_MEMBER_EVENT")
    group_and_c2c_event = _flag("GROUP_AND_C2C_EVENT")
    interaction = _flag("INTERACTION")
    message_audit = _flag("MESSAGE_AUDIT")
    forums_event = _flag("FORUMS_EVENT")
    audio_action = _flag("AUDIO_ACTION")
    public_guild_messages = _flag("PUBLIC_GUILD_MESSAGES")

    def __init__(self, value: int = 0) -> None:
        if type(value) is not int or value & ~_ALL:
            raise ValueError("Expected a mask of known QQ event families")
        self._value = value

    @classmethod
    def none(cls) -> Intents:
        """Disable all optional events while still receiving READY and RESUMED."""
        return cls()

    @classmethod
    def default(cls) -> Intents:
        """Subscribe to public guild messages, group and C2C events, and interactions."""
        return cls.from_events(
            "AT_MESSAGE_CREATE", "GROUP_AT_MESSAGE_CREATE", "INTERACTION_CREATE"
        )

    @classmethod
    def all(cls) -> Intents:
        """Request every event family without granting additional permissions."""
        return cls(_ALL)

    @classmethod
    def from_raw(cls, mask: int) -> Intents:
        """Build a selection from an explicit 32-bit integer subscription mask.

        Unknown bits are preserved; the bot still needs QQ permission for their events.
        """
        if type(mask) is not int or not 0 <= mask <= _MASK:
            raise ValueError("Expected a 32-bit unsigned intents mask")
        intents = cls()
        intents._value = mask
        return intents

    @classmethod
    def from_events(cls, *event_names: str) -> Intents:
        """Select whole event families by case-insensitive dispatch name.

        Group and C2C messages share one bit, so selecting either subscribes to both.

        Raises:
            ValueError: A name does not match a known QQ event.
        """
        mask = 0
        for name in event_names:
            event = name.upper()
            if event in CONNECTION_EVENTS:
                continue
            if event not in EVENT_INTENTS:
                raise ValueError(f"Unknown QQ event: {name}")
            mask |= EVENT_INTENTS[event]
        return cls(mask)

    def __int__(self) -> int:
        return self._value

    def __or__(self, other: Intents) -> Intents:
        if not isinstance(other, Intents):
            return NotImplemented
        return Intents.from_raw(self._value | other._value)

    def __and__(self, other: Intents) -> Intents:
        if not isinstance(other, Intents):
            return NotImplemented
        return Intents.from_raw(self._value & other._value)

    def __sub__(self, other: Intents) -> Intents:
        if not isinstance(other, Intents):
            return NotImplemented
        return Intents.from_raw(self._value & ~other._value)

    def __invert__(self) -> Intents:
        return Intents.from_raw(_ALL & ~self._value)
