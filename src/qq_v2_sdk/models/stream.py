"""Send a passive C2C reply as a sequence of streamed fragments."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from ..api import QQAPI
from ..api._send import reserve_reply
from ..api.messages import _validate_suggest_prompt
from ..errors import APIError, V2Error, ValidationError
from ..events import freeze
from ..identifiers import text_id
from ..replies import _write_not_applied
from ..types import SuggestPrompt

InputMode = Literal["append", "replace"]
ContentType = Literal["text", "markdown"]


@dataclass(slots=True, repr=False)
class StreamReply:
    """Track one streamed C2C reply and its latest receipt."""

    _api: QQAPI
    _target_id: str
    _msg_id: str
    _msg_seq: int
    _operation_id: str | None
    _input_mode: InputMode
    _content_type: ContentType
    _id: str
    _raw: Mapping[str, Any]
    _index: int = 0
    _busy: bool = False
    _closed: bool = False
    _last_content: str = ""

    @property
    def id(self) -> str:
        """Return the stream message ID assigned by QQ."""
        return self._id

    @property
    def msg_seq(self) -> int:
        """Return the reply sequence shared by every fragment."""
        return self._msg_seq

    @property
    def index(self) -> int:
        """Return the index of the most recently accepted fragment."""
        return self._index

    @property
    def closed(self) -> bool:
        """Report whether no further fragment may be sent."""
        return self._closed

    @property
    def raw(self) -> Mapping[str, Any]:
        """Return the read-only receipt of the most recent accepted fragment."""
        return self._raw

    @classmethod
    async def _start(
        cls,
        api: QQAPI,
        target_id: str,
        msg_id: str,
        content: str,
        *,
        input_mode: InputMode = "append",
        content_type: ContentType = "text",
        msg_seq: int | None = None,
        operation_id: str | None = None,
    ) -> "StreamReply":
        """Send the first fragment and return a stream bound to its reply."""
        text_id(target_id)
        text_id(msg_id)
        _check_content(content)
        _check_options(input_mode, content_type)
        operation_id = api._operation_id(operation_id)
        seq = await reserve_reply(
            api,
            msg_id,
            msg_seq,
            operation_id,
            {
                "input_mode": input_mode,
                "content_type": content_type,
                "index": 0,
                "input_state": 1,
                "content_raw": content,
            },
        )
        result = await api.post_c2c_stream_message(
            target_id,
            content,
            0,
            input_mode=input_mode,
            input_state=1,
            content_type=content_type,
            msg_id=msg_id,
            msg_seq=seq,
            operation_id=operation_id,
        )
        raw, stream_id = _check_result(result, None, operation_id)
        return cls(
            api,
            target_id,
            msg_id,
            seq,
            operation_id,
            input_mode,
            content_type,
            stream_id,
            raw,
            _last_content=content,
        )

    async def send(
        self,
        content: str,
        *,
        final: bool = False,
        suggest_prompt: list[SuggestPrompt] | None = None,
    ) -> Mapping[str, Any]:
        """Send the next fragment, or the final one when `final` is set."""
        if self._busy:
            raise V2Error(
                "stream_busy",
                "A stream fragment is already in flight.",
                phase="not_sent",
                operation_id=self._operation_id,
            )
        if self._closed:
            raise V2Error(
                "stream_closed",
                "This stream reply is closed.",
                phase="not_sent",
                operation_id=self._operation_id,
            )
        _check_content(content)
        if type(final) is not bool:
            raise ValidationError("invalid_stream", "Expected a boolean final flag.")
        if suggest_prompt is not None:
            _validate_suggest_prompt(suggest_prompt, error_code="invalid_stream")
        if self._input_mode == "replace" and not content.startswith(self._last_content):
            raise ValidationError(
                "invalid_stream",
                "Replace-mode stream content must preserve the previous body prefix.",
                phase="not_sent",
                operation_id=self._operation_id,
            )
        self._busy = True

        try:
            index = self._index + 1
            state = 20 if suggest_prompt is not None else 10 if final else 1
            result = await self._api.post_c2c_stream_message(
                self._target_id,
                content,
                index,
                input_mode=self._input_mode,
                input_state=state,
                content_type=self._content_type,
                msg_id=self._msg_id,
                msg_seq=self._msg_seq,
                stream_msg_id=self._id,
                operation_id=self._operation_id,
                suggest_prompt=suggest_prompt,
            )
            raw, _ = _check_result(result, self._id, self._operation_id)
            self._raw = raw
            self._last_content = content
            self._index = index
            self._closed = final or suggest_prompt is not None
            return raw
        except BaseException as exc:
            if not _write_not_applied(exc):
                self._closed = True
            raise
        finally:
            self._busy = False


def _check_content(content: str) -> None:
    """Reject content that is not a string."""
    if not isinstance(content, str):
        raise ValidationError("invalid_stream", "Stream content must be a string.")


def _check_options(input_mode: str, content_type: str) -> None:
    """Reject unsupported stream input modes or content types."""
    if input_mode not in ("append", "replace"):
        raise ValidationError("invalid_stream", "Unsupported stream input mode.")
    if content_type not in ("text", "markdown"):
        raise ValidationError("invalid_stream", "Unsupported stream content type.")


def _check_result(
    result: object, expected_id: str | None, operation_id: str | None
) -> tuple[Mapping[str, Any], str]:
    """Validate a receipt and keep every field as read-only data."""
    usable = result if isinstance(result, dict) else None
    try:
        stream_id = text_id(usable.get("id") if usable else None)
    except ValidationError:
        stream_id = None
    if stream_id is None or (expected_id is not None and stream_id != expected_id):
        raise APIError(
            "invalid_native_response",
            "QQ returned no usable stream message ID.",
            status=502,
            phase="result_unknown",
            operation_id=operation_id,
        )
    return freeze(usable), stream_id
