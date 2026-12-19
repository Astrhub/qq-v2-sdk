"""Call QQ endpoints that the typed QQAPI methods do not cover."""

from urllib.parse import quote

from qq_v2_sdk import Client, HTTPResult


async def list_group_announces(client: Client, group_openid: str) -> HTTPResult:
    """List recent group announcements through a raw QQ OpenAPI request."""
    return await client.api.request(
        "GET",
        f"/v2/groups/{quote(group_openid, safe='')}/announces",
        params={"limit": 10},
    )
