"""Select QQ Gateway event families without hard-coded bit positions."""

from __future__ import annotations

from .catalog import CONNECTION_EVENTS, EVENT_FAMILIES, EVENT_INTENTS

_ALL = sum(1 << bit for bit, _ in EVENT_FAMILIES.values())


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
    """Mutable QQ event flags. Bitwise operations return new selections.

    Args:
        value: Mask containing only bits defined in the SDK event catalog.

    Attributes:
        guilds (bool): Guild and channel changes.
        guild_members (bool): Guild membership changes.
        guild_messages (bool): Guild message creation and deletion.
        guild_message_reactions (bool): Reactions added or removed.
        direct_message (bool): Guild direct messages.
        open_forum_event (bool): Public forum threads, posts and replies.
        audio_or_live_channel_member (bool): Voice and live channel attendance.
        group_member_event (bool): Group membership changes and join requests.
        group_and_c2c_event (bool): Group messages, C2C messages and bot relationship changes.
        interaction (bool): Interactive callbacks.
        message_audit (bool): Message audit decisions.
        forums_event (bool): Forum activity and publication audits.
        audio_action (bool): Audio playback and microphone events.
        public_guild_messages (bool): Public guild mentions and deletions.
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
        """Select no business events. READY and RESUMED need no bit."""
        return cls()

    @classmethod
    def default(cls) -> Intents:
        """Select public guild messages, group and C2C messages, and interactions."""
        return cls.from_events("AT_MESSAGE_CREATE", "GROUP_AT_MESSAGE_CREATE", "INTERACTION_CREATE")

    @classmethod
    def all(cls) -> Intents:
        """Select all known families, including those requiring extra permissions."""
        return cls(_ALL)

    @classmethod
    def from_events(cls, *event_names: str) -> Intents:
        """Select the families containing the given QQ dispatch names.

        Args:
            *event_names: Case-insensitive event names, not handler names.

        Raises:
            ValueError: An event name is unknown.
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
        return Intents(self._value | other._value)

    def __and__(self, other: Intents) -> Intents:
        if not isinstance(other, Intents):
            return NotImplemented
        return Intents(self._value & other._value)

    def __invert__(self) -> Intents:
        return Intents(_ALL ^ self._value)
