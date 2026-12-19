"""Call QQ Bot API v2 endpoints over a shared HTTP transport."""

from typing import TYPE_CHECKING

from ..errors import V2Error
from ..identifiers import text_id
from ..media_types import MediaInput
from ..protocol import RequestSpec
from ..replies import ReplySequencer, ReplySequenceStore, _InteractionAcks
from ..transport import HTTPResult, HTTPTransport
from ..types import CallOptions
from .group_admin import NativeGroupAdminMixin
from .groups import GroupReads
from .guild_admin import NativeGuildAdminMixin
from .material import NativeMaterialMixin
from .media import NativeMediaMixin, NativeUploadHandle
from .menus import NativeMenuMixin
from .messages import NativeMessageMixin
from .reads import NativeReadMixin

if TYPE_CHECKING:
    from ..models.sent import SentMessage

__all__ = ("QQAPI", "NativeUploadHandle")


class QQAPI(
    NativeReadMixin,
    NativeMessageMixin,
    NativeMediaMixin,
    NativeMaterialMixin,
    NativeGroupAdminMixin,
    NativeGuildAdminMixin,
    NativeMenuMixin,
    GroupReads,
):
    """Call QQ endpoints through a caller-managed HTTP transport.

    Use `operation_id` to trace write errors, not to deduplicate requests.
    """

    def __init__(
        self,
        http: HTTPTransport,
        *,
        options: CallOptions | None = None,
        reply_sequencer: ReplySequenceStore | None = None,
    ) -> None:
        """Bind default call options without taking ownership of the transport."""
        super().__init__(http.identity, http, RequestSpec)
        self.options = options if options is not None else CallOptions()
        self.reply_sequencer: ReplySequenceStore = (
            ReplySequencer() if reply_sequencer is None else reply_sequencer
        )
        self._interaction_acks = _InteractionAcks()

    def with_options(
        self, *, operation_id: str | None = None, owner: object | None = None
    ) -> "QQAPI":
        """Create an independent API view on the same connection pool.

        Args:
            operation_id: Correlate write failures unless a call supplies its own ID.
            owner: Associate the view with the calling subscriber.
        """
        view = QQAPI(
            self.http,
            options=CallOptions(operation_id, owner),
            reply_sequencer=self.reply_sequencer,
        )
        view._interaction_acks = self._interaction_acks
        return view

    async def send_group_media(
        self,
        group_openid: str,
        file: MediaInput,
        *,
        msg_id: str | None = None,
        event_id: str | None = None,
        msg_seq: int | None = None,
        operation_id: str | None = None,
    ) -> "SentMessage":
        """Upload group media and send a separate message using its receipt."""
        from ..models.media import send_media

        return await send_media(
            self,
            "group",
            group_openid,
            file,
            msg_id=msg_id,
            event_id=event_id,
            msg_seq=msg_seq,
            operation_id=operation_id,
        )

    async def send_c2c_media(
        self,
        openid: str,
        file: MediaInput,
        *,
        msg_id: str | None = None,
        event_id: str | None = None,
        msg_seq: int | None = None,
        operation_id: str | None = None,
    ) -> "SentMessage":
        """Upload C2C media and send a separate message using its receipt."""
        from ..models.media import send_media

        return await send_media(
            self,
            "c2c",
            openid,
            file,
            msg_id=msg_id,
            event_id=event_id,
            msg_seq=msg_seq,
            operation_id=operation_id,
        )

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict | None = None,
        json_body: object = None,
        multipart: dict | None = None,
        operation_id: str | None = None,
    ) -> HTTPResult:
        """Call any relative QQ API path with the shared transport safeguards."""
        operation_id = self._operation_id(operation_id)
        spec = RequestSpec(
            self.identity.robot.environment,
            method,
            path,
            params=params,
            json_body=json_body,
            multipart=multipart,
        )
        try:
            return await self.http.request(spec)
        except V2Error as exc:
            exc.operation_id = operation_id
            raise

    def _operation_id(self, value):
        value = self.options.operation_id if value is None else value
        return text_id(value) if value is not None else None
