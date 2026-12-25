"""Build inline keyboards for QQ messages."""

from __future__ import annotations

import re
import unicodedata
from copy import deepcopy
from dataclasses import KW_ONLY, dataclass, field
from typing import Literal
from urllib.parse import urlsplit

from ..errors import ValidationError


def _invalid(reason: str) -> ValidationError:
    return ValidationError("invalid_message", reason)


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_url(data: str) -> None:
    try:
        parts = urlsplit(data)
        valid = bool(parts.scheme)
        if parts.scheme in ("http", "https"):
            valid = bool(parts.hostname)
    except ValueError:
        raise _invalid("Button URL is malformed.") from None
    if not valid:
        raise _invalid("Button URL must be a scheme URL or HTTP(S) URL.")


def _validate_permission(permission: object) -> dict | None:
    if permission is None:
        return None
    if not isinstance(permission, dict) or "type" not in permission:
        raise _invalid("Permission must be a dict with type.")
    kind = permission["type"]
    if not _is_int(kind) or kind not in (0, 1, 2, 3):
        raise _invalid("Permission type must be 0, 1, 2 or 3.")
    if kind in (0, 3):
        key = "specify_user_ids" if kind == 0 else "specify_role_ids"
        ids = permission.get(key)
        if (
            not isinstance(ids, list)
            or not ids
            or not all(isinstance(i, str) and i for i in ids)
        ):
            raise _invalid(f"Permission requires {key} as non-empty strings.")
    return deepcopy(permission)


def _has_visible_text(value: str) -> bool:
    """Look for a letter, number, punctuation or symbol without stripping emoji joiners."""
    return any(unicodedata.category(char)[0] in "LNPS" for char in value)


def _validate_modal(modal: object) -> dict[str, str]:
    """Validate a confirmation dialog and detach it from the caller's dictionary."""
    if not isinstance(modal, dict) or modal.keys() - {
        "content",
        "confirm_text",
        "cancel_text",
    }:
        raise _invalid("Invalid confirmation dialog fields.")
    prompt = modal.get("content")
    if not isinstance(prompt, str) or len(prompt) > 40 or not _has_visible_text(prompt):
        raise _invalid(
            "Confirmation content must include visible text and be at most 40 characters."
        )
    if re.search(
        r"[a-z][a-z0-9+.-]*://|www\.|(?<![a-z0-9_])(?:mailto|tel|sms):\S",
        prompt,
        re.IGNORECASE,
    ):
        raise _invalid("Confirmation content cannot contain URLs.")
    for name in ("confirm_text", "cancel_text"):
        label = modal.get(name, "")
        if not isinstance(label, str) or len(label) > 4:
            raise _invalid(f"Button {name} must contain at most 4 characters.")
    return dict(modal)


@dataclass(frozen=True, slots=True)
class Button:
    """Represent a keyboard button and its action."""

    label: str
    data: str
    _: KW_ONLY
    type: Literal[0, 1, 2]
    id: str | None = None
    style: int = 0
    visited_label: str | None = None
    enter: bool | None = None
    reply: bool | None = None
    permission: dict | None = None
    unsupport_tips: str | None = None
    group_id: str | None = None
    anchor: Literal[1] | None = None
    modal: dict[str, str] | None = None

    def to_dict(self) -> dict:
        """Validate the button and return a detached API mapping."""
        if not isinstance(self.label, str) or not 1 <= len(self.label) <= 10:
            raise _invalid("Button label must be 1..10 characters.")
        if not _is_int(self.type) or self.type not in (0, 1, 2):
            raise _invalid("Button type must be 0, 1 or 2.")
        if not isinstance(self.data, str) or not self.data:
            raise _invalid("Button data must be a non-empty string.")
        if self.type == 0:
            _validate_url(self.data)
        if not _is_int(self.style) or self.style not in (0, 1, 3, 4):
            raise _invalid("Button style must be 0, 1, 3 or 4.")
        if self.id is not None and (not isinstance(self.id, str) or not self.id):
            raise _invalid("Button id must be a non-empty string.")
        if self.visited_label is not None and (
            not isinstance(self.visited_label, str)
            or not 1 <= len(self.visited_label) <= 10
        ):
            raise _invalid("Button visited_label must be 1..10 characters.")
        for name, flag in (("enter", self.enter), ("reply", self.reply)):
            if flag is not None and (self.type != 2 or not isinstance(flag, bool)):
                raise _invalid(f"Button {name} must be a bool on command buttons.")
        permission = _validate_permission(self.permission) or {"type": 2}
        # Some QQ clients clear the label after a click when this field is absent.
        render_data = {
            "label": self.label,
            "visited_label": self.visited_label
            if self.visited_label is not None
            else self.label,
            "style": self.style,
        }
        action = {"type": self.type, "data": self.data, "permission": permission}
        if self.anchor is not None:
            if (
                self.type != 2
                or not _is_int(self.anchor)
                or self.anchor != 1
                or self.enter
            ):
                raise _invalid("Use anchor=1 on command buttons without auto-enter.")
            action["anchor"] = self.anchor
        if self.modal is not None:
            action["modal"] = _validate_modal(self.modal)
        if self.unsupport_tips is not None:
            if not isinstance(self.unsupport_tips, str) or not self.unsupport_tips:
                raise _invalid("Button unsupport_tips must be a non-empty string.")
            action["unsupport_tips"] = self.unsupport_tips
        for name in ("enter", "reply"):
            if (value := getattr(self, name)) is not None:
                action[name] = value
        result: dict[str, object] = {"render_data": render_data, "action": action}
        if self.group_id is not None:
            if self.type != 1:
                raise _invalid("Use group_id on callback buttons only.")
            if (
                not isinstance(self.group_id, str)
                or len(self.group_id) > 512
                or not _has_visible_text(self.group_id)
                or re.search(r"[\x00-\x1f\x7f-\x9f]", self.group_id)
            ):
                raise _invalid(
                    "Callback group_id must include visible text, with at most 512 characters "
                    "and no control characters."
                )
            result["group_id"] = self.group_id
        if self.id is not None:
            result["id"] = self.id
        return result


@dataclass(kw_only=True)
class KeyboardBuilder:
    """Collect keyboard rows and serialize them once validated."""

    id: str | None = None
    _rows: list[list[Button]] = field(default_factory=list, init=False, repr=False)

    def row(self, *buttons: Button) -> KeyboardBuilder:
        """Append a row of 1..5 buttons and return this builder."""
        if not 1 <= len(buttons) <= 5:
            raise _invalid("Keyboard rows must contain 1..5 buttons.")
        if not all(isinstance(button, Button) for button in buttons):
            raise _invalid("Keyboard rows accept Button instances only.")
        if len(self._rows) >= 5:
            raise _invalid("Keyboard allows at most 5 rows.")
        self._rows.append(list(buttons))
        return self

    def to_dict(self) -> dict:
        """Validate rows and return a detached keyboard payload."""
        if self.id is not None:
            if not isinstance(self.id, str) or not self.id:
                raise _invalid("Keyboard id must be a non-empty string.")
            if self._rows:
                raise _invalid("Keyboard id and content are mutually exclusive.")
            return {"id": self.id}
        if not self._rows:
            raise _invalid("Keyboard requires at least one row or an id.")
        rows = []
        seen: set[str] = set()
        for row in self._rows:
            buttons = []
            for button in row:
                data = button.to_dict()
                if (button_id := data.get("id")) is not None:
                    if button_id in seen:
                        raise _invalid("Keyboard button ids must be unique.")
                    seen.add(button_id)
                buttons.append(data)
            rows.append({"buttons": buttons})
        return {"content": {"rows": rows}}
