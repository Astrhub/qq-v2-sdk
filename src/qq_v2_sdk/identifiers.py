"""Validate opaque QQ identifiers and derive operation IDs."""

import hashlib

from .errors import ValidationError


def text_id(value):
    """Require a nonempty ID of at most 512 characters without control characters."""
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 512
        or any(ord(c) < 32 for c in value)
    ):
        raise ValidationError("invalid_id", "Expected a nonempty string identifier.")
    return value


def child_operation_id(parent, suffix):
    """Append the step name, hashing the pair if the ID would exceed 512 characters."""
    parent = text_id(parent)
    child = parent + ":" + suffix
    if len(child) <= 512:
        return child
    payload = b"qq-v2-child\0" + parent.encode() + b"\0" + suffix.encode()
    return "qq-v2-child-" + hashlib.sha256(payload).hexdigest()
