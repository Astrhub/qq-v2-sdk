"""Named QQ v2 endpoints over a shared HTTP transport."""

from ..identifiers import text_id
from ..protocol import RequestSpec
from ..transport import HTTPTransport
from ..types import CallOptions
from .group_admin import NativeGroupAdminMixin
from .groups import GroupReads
from .guild_admin import NativeGuildAdminMixin
from .material import NativeMaterialMixin
from .media import NativeMediaMixin, NativeUploadHandle
from .menus import NativeMenuMixin
from .messages import NativeMessageMixin
from .reads import NativeReadMixin

__all__ = ("QQAPI", "NativeUploadHandle")


class QQAPI(NativeReadMixin, NativeMessageMixin, NativeMediaMixin, NativeMaterialMixin,
            NativeGroupAdminMixin, NativeGuildAdminMixin, NativeMenuMixin, GroupReads):
    """Call QQ directly; the caller owns the transport and any persistent ledger."""

    def __init__(self, http: HTTPTransport, *, options: CallOptions | None = None) -> None:
        """Bind named endpoints to an existing transport.

        Args:
            http: Caller-owned transport shared by all derived views.
            options: Default operation identifier and optional owner context.
        """
        super().__init__(http.identity, http, RequestSpec)
        self.options = options if options is not None else CallOptions()

    def with_options(self, *, operation_id: str | None = None, owner: object | None = None) -> "QQAPI":
        """Create a view with new call options on the same connection pool.

        Args:
            operation_id: Default correlation ID for writes, not a deduplication key.
            owner: Opaque caller context for this view.

        Returns:
            A separate API view that does not own the transport.
        """
        return QQAPI(self.http, options=CallOptions(operation_id, owner))

    def _operation_id(self, value):
        value = self.options.operation_id if value is None else value
        return text_id(value) if value is not None else None
