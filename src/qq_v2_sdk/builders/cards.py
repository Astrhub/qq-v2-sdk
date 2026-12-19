"""Build QQ markdown, card, embed and ark payloads."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import KW_ONLY, dataclass
from typing import Any

from ..cards import official_tuwen_card
from ..errors import ValidationError


def _invalid(message: str) -> ValidationError:
    return ValidationError("invalid_message", message)


def _text(value: object, name: str) -> None:
    if not isinstance(value, str) or not value:
        raise _invalid(f"{name} must be a non-empty string.")


def _is_sequence(value: object) -> bool:
    return isinstance(value, Sequence) and not isinstance(
        value, (str, bytes, bytearray, memoryview)
    )


def _positive(value: object, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise _invalid(f"{name} must be a positive integer.")


@dataclass(frozen=True, slots=True)
class Markdown:
    """Build native Markdown content or a template payload."""

    content: str | None = None
    _: KW_ONLY
    template_id: int | None = None
    custom_template_id: str | None = None
    params: Mapping[str, Sequence[str]] | None = None
    force_verify_image_resource: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        """Validate the Markdown fields and return a detached mapping."""
        if self.content is not None:
            _text(self.content, "Markdown content")
            if any(
                value is not None
                for value in (self.template_id, self.custom_template_id, self.params)
            ):
                raise _invalid(
                    "Markdown content and template fields are mutually exclusive."
                )
        elif self.template_id is None and self.custom_template_id is None:
            raise _invalid("Markdown requires content or a template.")
        if self.template_id is not None:
            _positive(self.template_id, "Markdown template_id")
            if self.custom_template_id is not None:
                raise _invalid("Markdown template ids are mutually exclusive.")
        if self.custom_template_id is not None:
            _text(self.custom_template_id, "Markdown custom_template_id")
        if self.params is not None:
            if self.template_id is None and self.custom_template_id is None:
                raise _invalid("Markdown params require a template.")
            if not isinstance(self.params, Mapping):
                raise _invalid("Markdown params must be a mapping.")
            for key, values in self.params.items():
                _text(key, "Markdown param key")
                if not _is_sequence(values) or not values:
                    raise _invalid(
                        "Markdown param values must be a non-empty sequence of strings."
                    )
                for value in values:
                    _text(value, "Markdown param value")
        if self.force_verify_image_resource is not None and not isinstance(
            self.force_verify_image_resource, bool
        ):
            raise _invalid("Markdown force_verify_image_resource must be a boolean.")
        result: dict[str, Any] = {}
        for key in (
            "content",
            "template_id",
            "custom_template_id",
            "force_verify_image_resource",
        ):
            value = getattr(self, key)
            if value is not None:
                result[key] = value
        if self.params is not None:
            result["params"] = [
                {"key": key, "values": list(values)}
                for key, values in self.params.items()
            ]
        return result


@dataclass(frozen=True, slots=True)
class TuwenCard:
    """Build a tuwen card accepted by the official card validator."""

    title: str
    description: str
    url: str
    pic_url: str

    def to_dict(self) -> dict[str, Any]:
        """Validate the card fields and return a detached mapping."""
        return official_tuwen_card(
            {
                "type": "tuwen",
                "content": {
                    "title": self.title,
                    "description": self.description,
                    "url": self.url,
                    "pic_url": self.pic_url,
                },
            }
        )


@dataclass(frozen=True, slots=True)
class Embed:
    """Build an Embed payload for guild channels and direct messages."""

    title: str
    _: KW_ONLY
    prompt: str | None = None
    thumbnail: str | None = None
    fields: Sequence[str] | None = None

    def to_dict(self) -> dict[str, Any]:
        """Validate the embed fields and return a detached mapping."""
        _text(self.title, "Embed title")
        if self.prompt is not None:
            _text(self.prompt, "Embed prompt")
        if self.thumbnail is not None:
            _text(self.thumbnail, "Embed thumbnail")
        result: dict[str, Any] = {"title": self.title}
        if self.prompt is not None:
            result["prompt"] = self.prompt
        if self.thumbnail is not None:
            result["thumbnail"] = {"url": self.thumbnail}
        if self.fields is not None:
            if not _is_sequence(self.fields):
                raise _invalid("Embed fields must be a sequence of strings.")
            for name in self.fields:
                _text(name, "Embed field name")
            result["fields"] = [{"name": name} for name in self.fields]
        return result


@dataclass(frozen=True, slots=True)
class Ark:
    """Build an Ark template payload with string or object values."""

    template_id: int
    kv: Mapping[str, str | Sequence[Mapping[str, str]]]

    def to_dict(self) -> dict[str, Any]:
        """Validate the Ark fields and return a detached mapping."""
        _positive(self.template_id, "Ark template_id")
        if not isinstance(self.kv, Mapping):
            raise _invalid("Ark kv must be a mapping.")
        entries: list[dict[str, Any]] = []
        for key, value in self.kv.items():
            _text(key, "Ark kv key")
            if isinstance(value, str):
                _text(value, "Ark kv value")
                entries.append({"key": key, "value": value})
                continue
            if not _is_sequence(value):
                raise _invalid(
                    "Ark kv values must be strings or sequences of mappings."
                )
            objects: list[dict[str, Any]] = []
            for item in value:
                if not isinstance(item, Mapping):
                    raise _invalid("Ark kv objects must be mappings of strings.")
                pairs = []
                for item_key, item_value in item.items():
                    _text(item_key, "Ark object key")
                    _text(item_value, "Ark object value")
                    pairs.append({"key": item_key, "value": item_value})
                objects.append({"obj_kv": pairs})
            entries.append({"key": key, "obj": objects})
        return {"template_id": self.template_id, "kv": entries}
