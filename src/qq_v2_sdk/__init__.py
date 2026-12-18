"""Async Python SDK for the QQ Bot API v2."""

from ._hash import digest
from .api import QQAPI, NativeUploadHandle
from .cards import official_tuwen_card
from .catalog import (
    CONNECTION_EVENTS,
    EVENT_FAMILIES,
    EVENT_INTENTS,
    EVENT_NAMES,
    HTTP_TARGETS,
    Endpoint,
)
from .errors import V2Error, not_ready, unsupported
from .event_types import SHAPES, EventShape, TypedNotice
from .events import EventBus, EventContext, NativeEvent, Subscription
from .identifiers import text_id
from .media_types import FilePart, MediaInput, media_url
from .protocol import (
    RawEnvelope,
    RequestSpec,
    RobotKey,
    TransportIdentity,
    avatar_url,
    decode_response,
)
from .transport import (
    MAX_AUTO_SHARDS,
    Gateway,
    GatewayClosed,
    GatewayGroup,
    HTTPResult,
    HTTPTransport,
    IdentifyBudget,
    ShardIngress,
    Webhook,
)
from .types import CallOptions, ProfileResult

__all__ = (
    "CONNECTION_EVENTS",
    "EVENT_FAMILIES",
    "EVENT_INTENTS",
    "EVENT_NAMES",
    "HTTP_TARGETS",
    "MAX_AUTO_SHARDS",
    "QQAPI",
    "SHAPES",
    "CallOptions",
    "Endpoint",
    "EventBus",
    "EventContext",
    "EventShape",
    "FilePart",
    "Gateway",
    "GatewayClosed",
    "GatewayGroup",
    "HTTPResult",
    "HTTPTransport",
    "IdentifyBudget",
    "MediaInput",
    "NativeEvent",
    "NativeUploadHandle",
    "ProfileResult",
    "RawEnvelope",
    "RequestSpec",
    "RobotKey",
    "ShardIngress",
    "Subscription",
    "TransportIdentity",
    "TypedNotice",
    "V2Error",
    "Webhook",
    "avatar_url",
    "decode_response",
    "digest",
    "media_url",
    "not_ready",
    "official_tuwen_card",
    "text_id",
    "unsupported",
)
