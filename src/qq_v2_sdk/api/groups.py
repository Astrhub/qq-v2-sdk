"""Query group membership with invitation-only access."""

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from urllib.parse import quote

from ..errors import APIError, V2Error, ValidationError
from ..identifiers import text_id
from ..pagination import page_deadline
from ..ports import HTTPPort
from ..protocol import RequestSpec, TransportIdentity


def segment(value: str) -> str:
    """Validate and escape one opaque identifier as a URL segment."""
    return quote(text_id(value), safe="")


def _valid_cursor(value: object) -> bool:
    return isinstance(value, str) and len(value) <= 4096


class GroupReads:
    """Fetch individual group members or traverse the roster."""

    def __init__(
        self,
        identity: TransportIdentity,
        http: HTTPPort,
        request_spec: type[RequestSpec],
    ) -> None:
        """Use the supplied request factory and transport for group queries."""
        self.identity, self.http, self.request_spec = identity, http, request_spec

    async def get_group_member_info(
        self,
        group_openid: str,
        member_openid: str,
        *,
        guard: Callable[[], None] | None = None,
    ) -> dict:
        """Look up one group member by OpenID (invitation only)."""
        group, user = segment(group_openid), segment(member_openid)
        spec = self.request_spec(
            self.identity.robot.environment, "GET", f"/v2/groups/{group}/members/{user}"
        )
        response = await self.http.request(
            spec, **({"before_send": guard} if guard is not None else {})
        )
        data = response.data
        if not isinstance(data, dict) or data.get("member_openid") != member_openid:
            raise APIError(
                "invalid_management_response",
                "QQ member response does not match the requested member.",
                status=502,
            )
        return data

    async def get_group_member_list(
        self,
        group_openid: str,
        cursor: str = "",
        *,
        guard: Callable[[], None] | None = None,
    ) -> dict:
        """Fetch a page of up to 30 group members (invitation only).

        Pass `next_cursor` unchanged to fetch the next page.
        """
        group = segment(group_openid)
        if not _valid_cursor(cursor):
            raise ValidationError("invalid_cursor", "Expected a bounded cursor string.")
        spec = self.request_spec(
            self.identity.robot.environment,
            "GET",
            f"/v2/groups/{group}/members",
            params={"cursor": cursor},
        )
        response = await self.http.request(
            spec, **({"before_send": guard} if guard is not None else {})
        )
        data = response.data
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("members"), list)
            or len(data["members"]) > 30
            or not _valid_cursor(data.get("next_cursor"))
        ):
            raise APIError(
                "invalid_management_response",
                "QQ returned an incomplete member page.",
                status=502,
                phase="response_received",
            )
        return data

    async def iter_group_members(
        self,
        group_openid: str,
        *,
        fetch: Callable[[str, str], Awaitable[dict]] | None = None,
    ) -> AsyncIterator[dict]:
        """Iterate over group members across pages (invitation only).

        A repeated cursor or traversal limit can raise `pagination_incomplete`
        after some members have already been yielded.
        """
        cursor, visited, count, size = "", set(), 0, 0
        async with page_deadline():
            for _ in range(200):
                page = await (fetch or self.get_group_member_list)(group_openid, cursor)
                size += len(json.dumps(page, ensure_ascii=False).encode())
                if count + len(page["members"]) > 5000 or size > 4 * 1024 * 1024:
                    raise V2Error(
                        "pagination_incomplete",
                        "Member list exceeds its bounded result size.",
                        status=413,
                    )
                for member in page["members"]:
                    count += 1
                    yield member
                cursor = page.get("next_cursor")
                if not _valid_cursor(cursor):
                    raise APIError(
                        "invalid_management_response",
                        "QQ returned an invalid member cursor.",
                        status=502,
                        phase="response_received",
                    )
                if not cursor:
                    return
                if cursor in visited:
                    raise V2Error(
                        "pagination_incomplete",
                        "QQ repeated a member cursor.",
                        status=502,
                    )
                visited.add(cursor)
        raise V2Error(
            "pagination_incomplete", "Member list exceeded the page limit.", status=502
        )
