"""Connect to the QQ Bot API v2 over HTTP, WebSocket or Webhook."""

from .config import TransportConfig
from .http import HTTPResult, HTTPTransport
from .shards import MAX_AUTO_SHARDS, GatewayGroup, IdentifyBudget, ShardIngress
from .webhook import Webhook
from .websocket import Gateway, GatewayClosed

__all__ = (
    "MAX_AUTO_SHARDS",
    "Gateway",
    "GatewayClosed",
    "GatewayGroup",
    "HTTPResult",
    "HTTPTransport",
    "IdentifyBudget",
    "ShardIngress",
    "TransportConfig",
    "Webhook",
)
