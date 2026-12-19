"""Merge explicitly requested extensions with standard request fields."""

from ..errors import ValidationError

_RESERVED_FIELDS = frozenset(
    {
        "authorization",
        "x-union-appid",
        "appid",
        "app_id",
        "appsecret",
        "app_secret",
        "clientsecret",
        "access_token",
        "token",
        "operation_id",
        "extra_body",
        "extra_query",
    }
)


def merge_extra(params: dict, extra, reserved: frozenset[str]) -> dict:
    """Reject conflicting extension names and append their values unchanged."""
    if extra is None:
        return params
    if not isinstance(extra, dict):
        raise ValidationError("invalid_request", "Extension fields require a mapping.")
    for key in extra:
        if not isinstance(key, str) or not key or key.strip() != key:
            raise ValidationError(
                "invalid_request", "Extension field names must be nonempty strings."
            )
        folded = key.casefold()
        if folded in _RESERVED_FIELDS or folded in reserved or key in params:
            raise ValidationError(
                "invalid_request",
                "Extension field conflicts with a standard field.",
            )
    params.update(extra)
    return params
