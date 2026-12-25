"""Define call options and profile metadata."""

from dataclasses import dataclass
from typing import Any, Literal, TypedDict


@dataclass(frozen=True)
class CallOptions:
    """Attach a default operation ID and owner to an API view."""

    operation_id: str | None = None
    owner: object | None = None


class SuggestPrompt(TypedDict):
    """Describe one automatic suggestion for a C2C message."""

    text: str


class _ProfileFields(TypedDict):
    robot: str
    scene: str
    scope: str
    id_kind: str
    user_id: str
    fields: dict[str, Any]
    membership: Literal["present", "left", "unknown"]
    revision: int
    stale: bool
    partial: bool
    missing_fields: list[str]
    source: str | None
    as_of: float | None


class ProfileResult(_ProfileFields, total=False):
    """Report profile fields, freshness and any error from the last refresh."""

    refresh_error: str
