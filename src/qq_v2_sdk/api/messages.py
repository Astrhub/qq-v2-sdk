"""Send, edit and recall messages with the QQ Bot API v2."""

import copy
import json
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

from ..builders import Ark, Embed, KeyboardBuilder, Markdown, TuwenCard
from ..cards import official_tuwen_card
from ..errors import APIError, V2Error, ValidationError
from ..identifiers import text_id
from ..media_types import FilePart, media_url
from ..protocol import RequestSpec, TransportIdentity
from ..responses import MessageResponse
from ..transport.http import HTTPTransport
from ..types import CallOptions, SuggestPrompt
from ._extensions import merge_extra


def _validate_suggest_prompt(
    value: object, *, error_code: str = "invalid_message"
) -> None:
    """Validate QQ's automatic suggestion limits."""
    if not isinstance(value, list) or not value or len(value) > 3:
        raise ValidationError(
            error_code,
            "suggest_prompt must contain between 1 and 3 suggestions.",
        )
    for prompt in value:
        if (
            not isinstance(prompt, dict)
            or not isinstance(prompt.get("text"), str)
            or not prompt["text"]
            or len(prompt["text"]) > 20
        ):
            raise ValidationError(
                error_code,
                "Each suggest_prompt text must be nonempty and at most 20 characters.",
            )


def segment(value: str) -> str:
    """Validate and escape one opaque identifier as a URL segment."""
    value = text_id(value)
    if value in (".", ".."):
        raise ValidationError(
            "invalid_id", "An identifier cannot be a URL dot segment."
        )
    return quote(value, safe="")


def fields(**values: object) -> dict:
    """Copy supplied fields, preserving zero and false values."""
    return {
        key: copy.deepcopy(value) for key, value in values.items() if value is not None
    }


_BUILDERS = {
    "markdown": Markdown,
    "keyboard": KeyboardBuilder,
    "embed": Embed,
    "ark": Ark,
}


def _json_snapshot(value: Any) -> Any:
    """Detach JSON data without depending on the input's copy hooks."""
    if value is None or type(value) in (str, int, bool):
        return value
    try:
        return json.loads(json.dumps(value, allow_nan=False))
    except (TypeError, ValueError, OverflowError, RecursionError):
        raise ValidationError(
            "invalid_request", "Message fields must contain finite JSON values."
        ) from None


def _message_fields(scene: str, *, multipart: bool = False, **values: Any) -> dict:
    body = {}
    for key, value in values.items():
        if value is None:
            continue
        builder = _BUILDERS.get(key)
        if builder is None or isinstance(value, dict):
            # Multipart fields are serialized immediately, before any await.
            body[key] = value if multipart else _json_snapshot(value)
            continue
        if not isinstance(value, builder):
            raise ValidationError("invalid_message", f"Unexpected builder for {key}.")
        if isinstance(value, (Ark, Embed)) and scene in ("group", "c2c"):
            raise ValidationError("invalid_message", "Use Ark or Embed in a guild.")
        if isinstance(value, Markdown):
            if scene in ("group", "c2c") and values["msg_type"] != 2:
                raise ValidationError(
                    "invalid_message",
                    "Markdown requires msg_type=2 in group and C2C messages.",
                )
            conflicts = ("content", "ark", "embed", "media", "input_notify", "image")
            if any(values.get(field) is not None for field in conflicts):
                raise ValidationError("invalid_message", "Use Markdown on its own.")
        payload = value.to_dict()
        if isinstance(value, KeyboardBuilder):
            _check_keyboard(scene, payload)
        body[key] = payload if multipart else _json_snapshot(payload)
    return body


def _check_keyboard(scene: str, keyboard: dict) -> None:
    for row in keyboard.get("content", {}).get("rows", ()):
        for button in row["buttons"]:
            action = button["action"]
            if scene != "c2c" and "anchor" in action:
                raise ValidationError(
                    "invalid_message", "Use anchor only in C2C chats."
                )
            if scene != "c2c" and action.get("enter"):
                raise ValidationError("invalid_message", "Use enter only in C2C chats.")
            if scene != "channel" and action["permission"]["type"] == 3:
                raise ValidationError("invalid_message", "Use roles only in channels.")


def source_fields(body: dict) -> dict:
    """Check that reply sources are exclusive and sequence numbers are positive."""
    if body.get("msg_id") is not None and body.get("event_id") is not None:
        raise ValidationError(
            "invalid_source", "msg_id and event_id are mutually exclusive."
        )
    if body.get("is_wakeup") is True and (
        body.get("msg_id") is not None or body.get("event_id") is not None
    ):
        raise ValidationError(
            "invalid_source", "Wakeup messages cannot borrow a passive source."
        )
    for name in ("msg_id", "event_id"):
        if name in body:
            text_id(body[name])
    if "msg_seq" in body and (
        type(body["msg_seq"]) is not int or not 1 <= body["msg_seq"] <= 2**31 - 1
    ):
        raise ValidationError("invalid_sequence", "msg_seq must be a positive integer.")
    if "is_wakeup" in body and type(body["is_wakeup"]) is not bool:
        raise ValidationError("invalid_request", "is_wakeup must be a boolean.")
    return body


_MESSAGE_FIELDS = frozenset(
    (
        "group_openid",
        "openid",
        "user_openid",
        "channel_id",
        "guild_id",
        "msg_type",
        "content",
        "suggest_prompt",
        "embed",
        "ark",
        "message_reference",
        "media",
        "msg_id",
        "msg_seq",
        "event_id",
        "markdown",
        "keyboard",
        "card",
        "file_image",
        "image",
        "is_wakeup",
        "input_notify",
        "input_mode",
        "input_state",
        "index",
        "content_type",
        "content_raw",
        "stream_msg_id",
        "extra_body",
    )
)


def _chat_request(
    scene: str,
    target: str,
    environment: str,
    extra_body: dict[str, object] | None,
    *,
    msg_type: int,
    card: dict | TuwenCard | None,
    **values: Any,
) -> RequestSpec:
    if msg_type == 2 and values.get("markdown") is None:
        raise ValidationError("invalid_message", "msg_type=2 requires markdown.")
    if msg_type == 8:
        if any(
            values.get(name) is not None
            for name in ("content", "embed", "ark", "media", "markdown", "input_notify")
        ):
            raise ValidationError(
                "invalid_message",
                "Image-text cards cannot mix content, Markdown or media.",
            )
        card = (
            card.to_dict() if isinstance(card, TuwenCard) else official_tuwen_card(card)
        )
    elif card is not None:
        raise ValidationError("invalid_message", "card is only valid for msg_type=8.")
    body = _message_fields(scene, msg_type=msg_type, card=card, **values)
    resource = "groups" if scene == "group" else "users"
    return _message_request(
        environment, f"/v2/{resource}/{segment(target)}/messages", body, extra_body
    )


def _message_request(
    environment: str,
    path: str,
    body: dict,
    extra_body: dict[str, object] | None,
    *,
    file_image: bytes | FilePart | None = None,
) -> RequestSpec:
    if file_image is not None:
        merge_extra(body, extra_body, _MESSAGE_FIELDS)
    elif extra_body is not None:
        extensions = merge_extra({}, extra_body, _MESSAGE_FIELDS)
        body.update(_json_snapshot(extensions))
    source_fields(body)
    if file_image is None:
        return RequestSpec(environment, "POST", path, json_body=body)
    if not isinstance(file_image, (bytes, FilePart)):
        raise ValidationError(
            "invalid_media_input", "file_image requires bytes or a FilePart."
        )
    try:
        form: dict[str, str | bytes | FilePart] = {
            k: v
            if isinstance(v, str)
            else json.dumps(v, ensure_ascii=False, allow_nan=False)
            for k, v in body.items()
        }
    except (TypeError, ValueError, OverflowError, RecursionError):
        raise ValidationError(
            "invalid_request",
            "Multipart message fields must contain finite JSON values.",
        ) from None
    form["file_image"] = file_image
    return RequestSpec(environment, "POST", path, multipart=form)


def build_group_message_request(
    group_openid: str,
    msg_type: int = 0,
    content: str | None = None,
    embed: dict | Embed | None = None,
    ark: dict | Ark | None = None,
    message_reference: dict | None = None,
    media: dict | None = None,
    msg_id: str | None = None,
    msg_seq: int | None = None,
    event_id: str | None = None,
    markdown: dict | Markdown | None = None,
    keyboard: dict | KeyboardBuilder | None = None,
    *,
    card: dict | TuwenCard | None = None,
    extra_body: dict[str, object] | None = None,
    environment: str = "production",
) -> RequestSpec:
    """Build a group message without sending it or reserving a reply sequence."""
    if type(msg_type) is not int or msg_type not in (0, 2, 7, 8):
        raise ValidationError("invalid_message", "Group msg_type must be 0, 2, 7 or 8.")
    return _chat_request(
        "group",
        group_openid,
        environment,
        extra_body,
        msg_type=msg_type,
        content=content,
        embed=embed,
        ark=ark,
        message_reference=message_reference,
        media=media,
        msg_id=msg_id,
        msg_seq=msg_seq,
        event_id=event_id,
        markdown=markdown,
        keyboard=keyboard,
        card=card,
    )


def build_c2c_message_request(
    openid: str,
    msg_type: int = 0,
    content: str | None = None,
    embed: dict | Embed | None = None,
    ark: dict | Ark | None = None,
    message_reference: dict | None = None,
    media: dict | None = None,
    msg_id: str | None = None,
    msg_seq: int | None = None,
    event_id: str | None = None,
    markdown: dict | Markdown | None = None,
    keyboard: dict | KeyboardBuilder | None = None,
    *,
    is_wakeup: bool | None = None,
    input_notify: dict | None = None,
    suggest_prompt: list[SuggestPrompt] | None = None,
    card: dict | TuwenCard | None = None,
    extra_body: dict[str, object] | None = None,
    environment: str = "production",
) -> RequestSpec:
    """Build a C2C message without sending it or reserving a reply sequence."""
    if type(msg_type) is not int or msg_type not in (0, 2, 6, 7, 8):
        raise ValidationError(
            "invalid_message", "C2C msg_type must be 0, 2, 6, 7 or 8."
        )
    if suggest_prompt is not None:
        _validate_suggest_prompt(suggest_prompt)
        if msg_type not in (0, 2):
            raise ValidationError(
                "invalid_message",
                "suggest_prompt is only valid for text or Markdown messages.",
            )
    return _chat_request(
        "c2c",
        openid,
        environment,
        extra_body,
        msg_type=msg_type,
        content=content,
        embed=embed,
        ark=ark,
        message_reference=message_reference,
        media=media,
        msg_id=msg_id,
        msg_seq=msg_seq,
        event_id=event_id,
        markdown=markdown,
        keyboard=keyboard,
        is_wakeup=is_wakeup,
        input_notify=input_notify,
        suggest_prompt=suggest_prompt,
        card=card,
    )


def build_c2c_stream_message_request(
    openid: str,
    content_raw: str,
    index: int,
    *,
    input_mode: str = "append",
    input_state: int = 1,
    content_type: str = "text",
    msg_id: str | None = None,
    event_id: str | None = None,
    msg_seq: int | None = None,
    stream_msg_id: str | None = None,
    is_wakeup: bool | None = None,
    suggest_prompt: list[SuggestPrompt] | None = None,
    extra_body: dict[str, object] | None = None,
    environment: str = "production",
) -> RequestSpec:
    """Build a C2C stream fragment with an explicit index and continuation ID."""
    if (
        type(index) is not int
        or index < 0
        or type(input_state) is not int
        or input_state not in (1, 10, 11, 20)
    ):
        raise ValidationError("invalid_stream", "Stream index or state is invalid.")
    if suggest_prompt is not None:
        _validate_suggest_prompt(suggest_prompt, error_code="invalid_stream")
        if input_state != 20:
            raise ValidationError(
                "invalid_stream",
                "suggest_prompt is only valid when input_state is 20.",
            )
    if (
        input_mode not in ("append", "replace")
        or content_type not in ("text", "markdown")
        or not isinstance(content_raw, str)
    ):
        raise ValidationError(
            "invalid_stream", "Native stream mode, format or content is invalid."
        )
    if index > 0 and stream_msg_id is None or index == 0 and stream_msg_id is not None:
        raise ValidationError(
            "invalid_stream", "Only continuation fragments carry a stream_msg_id."
        )
    if stream_msg_id is not None:
        text_id(stream_msg_id)
    body = fields(
        input_mode=input_mode,
        input_state=input_state,
        index=index,
        content_type=content_type,
        content_raw=content_raw,
        msg_id=msg_id,
        event_id=event_id,
        msg_seq=msg_seq,
        stream_msg_id=stream_msg_id,
        is_wakeup=is_wakeup,
        suggest_prompt=suggest_prompt,
    )
    body = _json_snapshot(body)
    return _message_request(
        environment, f"/v2/users/{segment(openid)}/stream_messages", body, extra_body
    )


def build_channel_message_request(
    channel_id: str,
    content: str | None = None,
    embed: dict | Embed | None = None,
    ark: dict | Ark | None = None,
    message_reference: dict | None = None,
    image: str | None = None,
    file_image: bytes | FilePart | None = None,
    msg_id: str | None = None,
    event_id: str | None = None,
    markdown: dict | Markdown | None = None,
    keyboard: dict | KeyboardBuilder | None = None,
    *,
    extra_body: dict[str, object] | None = None,
    environment: str = "production",
) -> RequestSpec:
    """Build a channel message using either JSON or a multipart image."""
    if image is not None:
        media_url(image)
    if markdown is not None and file_image is not None:
        raise ValidationError("invalid_message", "Use Markdown on its own.")
    body = _message_fields(
        "channel",
        multipart=file_image is not None,
        content=content,
        embed=embed,
        ark=ark,
        message_reference=message_reference,
        image=image,
        msg_id=msg_id,
        event_id=event_id,
        markdown=markdown,
        keyboard=keyboard,
    )
    if image is not None and file_image is not None:
        raise ValidationError("invalid_message", "Choose one image source.")
    return _message_request(
        environment,
        f"/channels/{segment(channel_id)}/messages",
        body,
        extra_body,
        file_image=file_image,
    )


def build_dm_message_request(
    guild_id: str,
    content: str | None = None,
    embed: dict | Embed | None = None,
    ark: dict | Ark | None = None,
    message_reference: dict | None = None,
    image: str | None = None,
    file_image: bytes | FilePart | None = None,
    msg_id: str | None = None,
    event_id: str | None = None,
    markdown: dict | Markdown | None = None,
    keyboard: dict | KeyboardBuilder | None = None,
    *,
    extra_body: dict[str, object] | None = None,
    environment: str = "production",
) -> RequestSpec:
    """Build a guild direct message using a DM guild ID and optional image URL."""
    if file_image is not None:
        raise V2Error(
            "unsupported_media",
            "DM supports documented image URLs, not local multipart images.",
        )
    if image is not None:
        media_url(image)
    body = _message_fields(
        "dm",
        content=content,
        embed=embed,
        ark=ark,
        message_reference=message_reference,
        image=image,
        msg_id=msg_id,
        event_id=event_id,
        markdown=markdown,
        keyboard=keyboard,
    )
    return _message_request(
        environment, f"/dms/{segment(guild_id)}/messages", body, extra_body
    )


def validate_response(kind: str, result: object) -> None:
    """Treat malformed write receipts as unknown outcomes."""
    if kind == "create_dms":
        if not isinstance(result, dict) or not isinstance(result.get("guild_id"), str):
            raise APIError(
                "invalid_native_response",
                "QQ returned no usable DM guild ID.",
                phase="result_unknown",
                status=502,
            )
    elif kind == "upload_prepare":
        if (
            not isinstance(result, dict)
            or not isinstance(result.get("upload_id"), str)
            or not result["upload_id"]
        ):
            raise APIError(
                "invalid_upload_response",
                "QQ returned no upload task ID.",
                phase="result_unknown",
                status=502,
            )
    elif kind == "media_image_prepare":
        if (
            not isinstance(result, dict)
            or not isinstance(result.get("upload_id"), str)
            or not result["upload_id"]
            or not isinstance(result.get("presigned_url"), str)
            or not result["presigned_url"]
        ):
            raise APIError(
                "invalid_upload_response",
                "QQ returned no usable media image upload task.",
                phase="result_unknown",
                status=502,
            )
    elif kind == "media_image_complete":
        if (
            not isinstance(result, dict)
            or not isinstance(result.get("image_id"), str)
            or not result["image_id"]
            or not isinstance(result.get("url"), str)
            or not result["url"].startswith("qqbot-media://")
            or type(result.get("ttl")) is not int
            or result["ttl"] < 0
        ):
            raise APIError(
                "invalid_upload_response",
                "QQ returned no usable media image reference.",
                phase="result_unknown",
                status=502,
            )
    elif kind == "upload_files":
        if (
            not isinstance(result, dict)
            or not isinstance(result.get("file_info"), str)
            or not result["file_info"]
            or type(result.get("ttl")) is not int
            or result["ttl"] < 0
        ):
            raise APIError(
                "invalid_upload_response",
                "QQ did not return a usable file_info.",
                phase="result_unknown",
                status=502,
            )
    elif result is not None and not isinstance(result, dict):
        raise APIError(
            "invalid_native_response",
            "QQ returned an invalid mutation result.",
            phase="result_unknown",
            status=502,
        )


class _NativeWrites:
    """Share validated requests and operation IDs across native write endpoints."""

    http: HTTPTransport
    identity: TransportIdentity
    options: CallOptions

    def _operation_id(self, value: str | None) -> str | None:
        value = self.options.operation_id if value is None else value
        return text_id(value) if value is not None else None

    async def _native_write(
        self,
        method,
        path,
        body,
        *,
        kind,
        operation_id=None,
        params=None,
        multipart=None,
        response_check=None,
        before_send=None,
    ) -> Any:
        """Validate the response for the caller's write kind, including empty replies."""
        operation_id = self._operation_id(operation_id)
        spec = RequestSpec(
            self.identity.robot.environment,
            method,
            path,
            params=params,
            json_body=body,
            multipart=multipart,
        )
        try:
            options = {"before_send": before_send} if before_send is not None else {}
            result = (await self.http.request(spec, **options)).data
            if response_check is not None:
                response_check(result)
            validate_response(kind, result)
            return result
        except V2Error as exc:
            exc.operation_id = operation_id
            raise


class NativeMessageMixin(_NativeWrites):
    """Send and manage messages in groups, C2C chats and guilds.

    A write with an unknown outcome is never retried automatically.
    """

    async def _send_message_request(
        self,
        build: Callable[..., RequestSpec],
        target: str,
        *,
        operation_id: str | None,
        before_send: Callable[[], None] | None = None,
        **fields: Any,
    ) -> Any:
        """Route prepared messages through the host's native write policy."""
        try:
            spec = build(target, environment=self.identity.robot.environment, **fields)
        except ValidationError as exc:
            if exc.code == "invalid_request":
                exc.operation_id = self._operation_id(operation_id)
            raise
        options = (
            {"multipart": spec.multipart}
            if spec.multipart is not None
            else {"before_send": before_send}
        )
        return await self._native_write(
            spec.method,
            spec.path,
            spec.json_body,
            kind="message",
            operation_id=operation_id,
            **options,
        )

    async def post_group_message(
        self,
        group_openid: str,
        msg_type: int = 0,
        content: str | None = None,
        embed: dict | Embed | None = None,
        ark: dict | Ark | None = None,
        message_reference: dict | None = None,
        media: dict | None = None,
        msg_id: str | None = None,
        msg_seq: int | None = None,
        event_id: str | None = None,
        markdown: dict | Markdown | None = None,
        keyboard: dict | KeyboardBuilder | None = None,
        *,
        card: dict | TuwenCard | None = None,
        operation_id: str | None = None,
        extra_body: dict[str, object] | None = None,
    ) -> MessageResponse:
        """Send a group message or reply to a group event.

        For a passive reply, set `msg_id` to the incoming message ID and use a
        distinct `msg_seq` for each reply; use `event_id` instead for event replies.

        Args:
            msg_type: Use 0 for text, 2 for Markdown, 7 for media or 8 for a tuwen card.
        """
        return await self._send_message_request(
            build_group_message_request,
            group_openid,
            msg_type=msg_type,
            content=content,
            embed=embed,
            ark=ark,
            message_reference=message_reference,
            media=media,
            msg_id=msg_id,
            msg_seq=msg_seq,
            event_id=event_id,
            markdown=markdown,
            keyboard=keyboard,
            card=card,
            extra_body=extra_body,
            operation_id=operation_id,
        )

    async def post_c2c_message(
        self,
        openid: str,
        msg_type: int = 0,
        content: str | None = None,
        embed: dict | Embed | None = None,
        ark: dict | Ark | None = None,
        message_reference: dict | None = None,
        media: dict | None = None,
        msg_id: str | None = None,
        msg_seq: int | None = None,
        event_id: str | None = None,
        markdown: dict | Markdown | None = None,
        keyboard: dict | KeyboardBuilder | None = None,
        *,
        is_wakeup: bool | None = None,
        input_notify: dict | None = None,
        suggest_prompt: list[SuggestPrompt] | None = None,
        card: dict | TuwenCard | None = None,
        operation_id: str | None = None,
        extra_body: dict[str, object] | None = None,
    ) -> MessageResponse:
        """Send a C2C message to a user OpenID.

        For passive replies, pass the incoming message ID as `msg_id` and give
        each reply a distinct `msg_seq`.

        Args:
            msg_type: Use 6 for typing notifications, 7 for media or 8 for a tuwen card.
            is_wakeup: Omit both `msg_id` and `event_id` for wakeup messages.
        """
        return await self._send_message_request(
            build_c2c_message_request,
            openid,
            msg_type=msg_type,
            content=content,
            embed=embed,
            ark=ark,
            message_reference=message_reference,
            media=media,
            msg_id=msg_id,
            msg_seq=msg_seq,
            event_id=event_id,
            markdown=markdown,
            keyboard=keyboard,
            is_wakeup=is_wakeup,
            input_notify=input_notify,
            suggest_prompt=suggest_prompt,
            card=card,
            extra_body=extra_body,
            operation_id=operation_id,
        )

    async def post_c2c_stream_message(
        self,
        openid: str,
        content_raw: str,
        index: int,
        *,
        input_mode: str = "append",
        input_state: int = 1,
        content_type: str = "text",
        msg_id: str | None = None,
        event_id: str | None = None,
        msg_seq: int | None = None,
        stream_msg_id: str | None = None,
        is_wakeup: bool | None = None,
        operation_id: str | None = None,
        suggest_prompt: list[SuggestPrompt] | None = None,
        extra_body: dict[str, object] | None = None,
    ) -> dict:
        """Send one fragment of a C2C stream.

        Start at index 0 without `stream_msg_id` and supply it on every continuation.
        """
        return await self._send_message_request(
            build_c2c_stream_message_request,
            openid,
            content_raw=content_raw,
            index=index,
            input_mode=input_mode,
            input_state=input_state,
            content_type=content_type,
            msg_id=msg_id,
            event_id=event_id,
            msg_seq=msg_seq,
            stream_msg_id=stream_msg_id,
            is_wakeup=is_wakeup,
            suggest_prompt=suggest_prompt,
            extra_body=extra_body,
            operation_id=operation_id,
        )

    async def post_message(
        self,
        channel_id: str,
        content: str | None = None,
        embed: dict | Embed | None = None,
        ark: dict | Ark | None = None,
        message_reference: dict | None = None,
        image: str | None = None,
        file_image: bytes | FilePart | None = None,
        msg_id: str | None = None,
        event_id: str | None = None,
        markdown: dict | Markdown | None = None,
        keyboard: dict | KeyboardBuilder | None = None,
        *,
        operation_id: str | None = None,
        extra_body: dict[str, object] | None = None,
    ) -> dict:
        """Send a channel message using an image URL or a multipart image, not both.

        QQ requires an active WebSocket connection and permission to send in the channel.
        """
        return await self._send_message_request(
            build_channel_message_request,
            channel_id,
            content=content,
            embed=embed,
            ark=ark,
            message_reference=message_reference,
            image=image,
            file_image=file_image,
            msg_id=msg_id,
            event_id=event_id,
            markdown=markdown,
            keyboard=keyboard,
            extra_body=extra_body,
            operation_id=operation_id,
        )

    async def post_keyboard_message(
        self,
        channel_id: str,
        keyboard: dict | KeyboardBuilder | None = None,
        markdown: dict | Markdown | None = None,
        *,
        operation_id: str | None = None,
        extra_body: dict[str, object] | None = None,
    ) -> dict:
        """Send a keyboard to a channel while the bot is connected over WebSocket."""
        return await self._send_message_request(
            build_channel_message_request,
            channel_id,
            keyboard=keyboard,
            markdown=markdown,
            extra_body=extra_body,
            operation_id=operation_id,
        )

    async def on_interaction_result(
        self, interaction_id: str, code: int, *, operation_id: str | None = None
    ) -> dict | None:
        """Acknowledge an interaction with a result code from 0 to 5."""
        if type(code) is not int or code not in range(6):
            raise ValidationError(
                "invalid_interaction_code", "Interaction result must be 0..5."
            )
        return await self._native_write(
            "PUT",
            f"/interactions/{segment(interaction_id)}",
            {"code": code},
            kind="interaction",
            operation_id=operation_id,
        )

    async def create_dms(
        self, guild_id: str, user_id: str, *, operation_id: str | None = None
    ) -> dict:
        """Open a direct conversation with a member of a shared guild."""
        return await self._native_write(
            "POST",
            "/users/@me/dms",
            {"recipient_id": text_id(user_id), "source_guild_id": text_id(guild_id)},
            kind="create_dms",
            operation_id=operation_id,
        )

    async def post_dms(
        self,
        guild_id: str,
        content: str | None = None,
        embed: dict | Embed | None = None,
        ark: dict | Ark | None = None,
        message_reference: dict | None = None,
        image: str | None = None,
        file_image: bytes | FilePart | None = None,
        msg_id: str | None = None,
        event_id: str | None = None,
        markdown: dict | Markdown | None = None,
        keyboard: dict | KeyboardBuilder | None = None,
        *,
        operation_id: str | None = None,
        extra_body: dict[str, object] | None = None,
    ) -> dict:
        """Send a direct message using the DM guild ID from `create_dms`.

        Supply an image URL instead of a multipart upload.
        """
        return await self._send_message_request(
            build_dm_message_request,
            guild_id,
            content=content,
            embed=embed,
            ark=ark,
            message_reference=message_reference,
            image=image,
            file_image=file_image,
            msg_id=msg_id,
            event_id=event_id,
            markdown=markdown,
            keyboard=keyboard,
            extra_body=extra_body,
            operation_id=operation_id,
        )

    async def recall_group_message(
        self, group_openid: str, message_id: str, *, operation_id: str | None = None
    ) -> dict | None:
        """Recall a group message by ID.

        Only group administrators can recall messages from ordinary members.
        """
        return await self._native_write(
            "DELETE",
            f"/v2/groups/{segment(group_openid)}/messages/{segment(message_id)}",
            None,
            kind="recall_group_message",
            operation_id=operation_id,
        )

    async def recall_c2c_message(
        self, openid: str, message_id: str, *, operation_id: str | None = None
    ) -> dict | None:
        """Recall a C2C message by user OpenID and message ID."""
        return await self._native_write(
            "DELETE",
            f"/v2/users/{segment(openid)}/messages/{segment(message_id)}",
            None,
            kind="recall_c2c_message",
            operation_id=operation_id,
        )

    async def recall_message(
        self,
        channel_id: str,
        message_id: str,
        hidetip: bool = False,
        *,
        operation_id: str | None = None,
    ) -> dict | None:
        """Recall a channel message and optionally hide the recall notice."""
        if type(hidetip) is not bool:
            raise ValidationError("invalid_params", "hidetip must be a boolean.")
        return await self._native_write(
            "DELETE",
            f"/channels/{segment(channel_id)}/messages/{segment(message_id)}",
            None,
            kind="recall_message",
            operation_id=operation_id,
            params={"hidetip": str(hidetip).lower()},
        )

    async def recall_dms(
        self,
        guild_id: str,
        message_id: str,
        hidetip: bool = False,
        *,
        operation_id: str | None = None,
    ) -> dict | None:
        """Recall a direct message using the DM guild ID."""
        if type(hidetip) is not bool:
            raise ValidationError("invalid_params", "hidetip must be a boolean.")
        return await self._native_write(
            "DELETE",
            f"/dms/{segment(guild_id)}/messages/{segment(message_id)}",
            None,
            kind="recall_dms",
            operation_id=operation_id,
            params={"hidetip": str(hidetip).lower()},
        )

    async def patch_guild_message(
        self,
        channel_id: str,
        patch_msg_id: str,
        msg_id: str | None = None,
        event_id: str | None = None,
        markdown: dict | Markdown | None = None,
        keyboard: dict | KeyboardBuilder | None = None,
        *,
        operation_id: str | None = None,
    ) -> dict | None:
        """Update the Markdown or keyboard of a channel message."""
        try:
            body = source_fields(
                _message_fields(
                    "channel",
                    msg_id=msg_id,
                    event_id=event_id,
                    markdown=markdown,
                    keyboard=keyboard,
                )
            )
        except ValidationError as exc:
            if exc.code == "invalid_request":
                exc.operation_id = self._operation_id(operation_id)
            raise
        return await self._native_write(
            "PATCH",
            f"/channels/{segment(channel_id)}/messages/{segment(patch_msg_id)}",
            body,
            kind="patch_guild_message",
            operation_id=operation_id,
        )
