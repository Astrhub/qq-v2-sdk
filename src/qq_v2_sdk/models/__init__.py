"""High-level event models and their parser."""

from .base import (
    C2CNotification,
    ConnectionEvent,
    Event,
    GenericEvent,
    GroupNotification,
    Interaction,
    Notification,
)
from .message import (
    C2CMessage,
    DirectMessage,
    GroupMessage,
    GuildMessage,
    Message,
    User,
)
from .parser import parse_event

__all__ = (
    "C2CMessage",
    "C2CNotification",
    "ConnectionEvent",
    "DirectMessage",
    "Event",
    "GenericEvent",
    "GroupMessage",
    "GroupNotification",
    "GuildMessage",
    "Interaction",
    "Message",
    "Notification",
    "User",
    "parse_event",
)
