"""Build asynchronous bots with the QQ Bot API v2."""

from importlib.metadata import PackageNotFoundError, version

from ._hash import digest
from .api import QQAPI, NativeUploadHandle
from .api.messages import (
    build_c2c_message_request,
    build_c2c_stream_message_request,
    build_channel_message_request,
    build_dm_message_request,
    build_group_message_request,
)
from .builders import Ark, Button, Embed, KeyboardBuilder, Markdown, TuwenCard
from .cards import official_tuwen_card
from .catalog import (
    CONNECTION_EVENTS,
    EVENT_FAMILIES,
    EVENT_INTENTS,
    EVENT_NAMES,
    HTTP_TARGETS,
    Endpoint,
)
from .client import Client
from .diagnostics import (
    ClientDiagnostics,
    DiagnosticFailure,
    GatewayDiagnostics,
    GatewayGroupDiagnostics,
    HTTPDiagnostics,
)
from .errors import (
    APIError,
    AuthError,
    BadRequestError,
    ForbiddenError,
    NetworkError,
    NotFoundError,
    PassiveReplyError,
    RateLimitError,
    ServerError,
    V2Error,
    ValidationError,
    WakeupError,
    not_ready,
    unsupported,
)
from .event_types import SHAPES, EventShape, TypedNotice
from .events import EventBus, EventContext, NativeEvent, Subscription
from .identifiers import text_id
from .intents import Intents
from .media_types import FilePart, MediaInput, media_url
from .models import (
    C2CMessage,
    C2CNotification,
    ConnectionEvent,
    DirectMessage,
    Event,
    GenericEvent,
    GroupMessage,
    GroupNotification,
    GuildMessage,
    Interaction,
    Message,
    Notification,
    SentMessage,
    StreamReply,
    User,
    parse_event,
)
from .protocol import (
    RawEnvelope,
    RequestSpec,
    RobotKey,
    TransportIdentity,
    avatar_url,
    decode_response,
)
from .replies import ReplySequencer, ReplySequenceStore
from .responses import MediaUpload
from .transport import (
    MAX_AUTO_SHARDS,
    Gateway,
    GatewayClosed,
    GatewayGroup,
    HTTPResult,
    HTTPTransport,
    IdentifyBudget,
    ShardIngress,
    TransportConfig,
    Webhook,
)
from .types import CallOptions, ProfileResult, SuggestPrompt

try:
    __version__ = version("qq-v2-sdk")
except PackageNotFoundError:
    __version__ = "1.0.1"

__all__ = (
    "CONNECTION_EVENTS",
    "EVENT_FAMILIES",
    "EVENT_INTENTS",
    "EVENT_NAMES",
    "HTTP_TARGETS",
    "MAX_AUTO_SHARDS",
    "QQAPI",
    "SHAPES",
    "APIError",
    "Ark",
    "AuthError",
    "BadRequestError",
    "Button",
    "C2CMessage",
    "C2CNotification",
    "CallOptions",
    "Client",
    "ClientDiagnostics",
    "ConnectionEvent",
    "DiagnosticFailure",
    "DirectMessage",
    "Embed",
    "Endpoint",
    "Event",
    "EventBus",
    "EventContext",
    "EventShape",
    "FilePart",
    "ForbiddenError",
    "Gateway",
    "GatewayClosed",
    "GatewayDiagnostics",
    "GatewayGroup",
    "GatewayGroupDiagnostics",
    "GenericEvent",
    "GroupMessage",
    "GroupNotification",
    "GuildMessage",
    "HTTPDiagnostics",
    "HTTPResult",
    "HTTPTransport",
    "IdentifyBudget",
    "Intents",
    "Interaction",
    "KeyboardBuilder",
    "Markdown",
    "MediaInput",
    "MediaUpload",
    "Message",
    "NativeEvent",
    "NativeUploadHandle",
    "NetworkError",
    "NotFoundError",
    "Notification",
    "PassiveReplyError",
    "ProfileResult",
    "RateLimitError",
    "RawEnvelope",
    "ReplySequenceStore",
    "ReplySequencer",
    "RequestSpec",
    "RobotKey",
    "SentMessage",
    "ServerError",
    "ShardIngress",
    "StreamReply",
    "Subscription",
    "SuggestPrompt",
    "TransportConfig",
    "TransportIdentity",
    "TuwenCard",
    "TypedNotice",
    "User",
    "V2Error",
    "ValidationError",
    "WakeupError",
    "Webhook",
    "__version__",
    "avatar_url",
    "build_c2c_message_request",
    "build_c2c_stream_message_request",
    "build_channel_message_request",
    "build_dm_message_request",
    "build_group_message_request",
    "decode_response",
    "digest",
    "media_url",
    "not_ready",
    "official_tuwen_card",
    "parse_event",
    "text_id",
    "unsupported",
)
