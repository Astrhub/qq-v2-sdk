"""Validate QQ image-text cards."""

from urllib.parse import urlsplit

from .errors import ValidationError


def _fields(value, required=(), optional=()):
    if (
        not isinstance(value, dict)
        or not set(required) <= value.keys()
        or value.keys() - set(required) - set(optional)
    ):
        raise ValidationError(
            "invalid_message", "Card contains missing or unsupported fields."
        )


def _https_url(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 1024:
        raise ValidationError(
            "invalid_message", "Card URL must be HTTPS and at most 1024 characters."
        )
    try:
        parsed = urlsplit(value)
    except ValueError:
        raise ValidationError("invalid_message", "Card URL is malformed.")
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValidationError("invalid_message", "Card URL must be HTTPS.")
    return value


def official_tuwen_card(value):
    """Validate a tuwen card and return its supported fields.

    Use HTTPS for both links and limit the title to 50 characters and the description to 200.
    """
    _fields(value, {"type", "content"})
    if value["type"] != "tuwen":
        raise ValidationError("invalid_message", "Card type must be tuwen.")
    content = value["content"]
    _fields(content, {"title", "description", "url", "pic_url"})
    title, description = content["title"], content["description"]
    if not isinstance(title, str) or not 1 <= len(title) <= 50:
        raise ValidationError("invalid_message", "Card title must be 1..50 characters.")
    if not isinstance(description, str) or not 1 <= len(description) <= 200:
        raise ValidationError(
            "invalid_message", "Card description must be 1..200 characters."
        )
    return {
        "type": "tuwen",
        "content": {
            "title": title,
            "description": description,
            "url": _https_url(content["url"]),
            "pic_url": _https_url(content["pic_url"]),
        },
    }
