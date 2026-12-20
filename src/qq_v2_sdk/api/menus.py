"""Configure the bot menu and command panels."""

from ..errors import APIError, ValidationError
from .group_admin import ids
from .messages import _NativeWrites, segment


def returned_field(data: dict, field: str, kind: type = str) -> None:
    """Require QQ to confirm a menu or panel change."""
    if (
        not isinstance(data, dict)
        or type(data.get(field)) is not kind
        or kind is str
        and not data[field]
    ):
        raise APIError(
            "invalid_panel_response",
            "QQ did not confirm the requested panel or menu.",
            phase="result_unknown",
            status=502,
        )


def panel_body(panel: dict) -> dict:
    """Validate a panel of up to 20 items."""
    if (
        not isinstance(panel, dict)
        or not isinstance(panel.get("items", []), list)
        or len(panel.get("items", [])) > 20
    ):
        raise ValidationError("invalid_panel", "A panel needs at most 20 items.")
    return panel


class NativeMenuMixin(_NativeWrites):
    """Manage menu items, panels and their audiences."""

    async def put_menu(self, menu: dict, *, operation_id: str | None = None) -> dict:
        """Replace the bot menu with up to 10 items and 5 subitems per item."""
        if (
            not isinstance(menu, dict)
            or not isinstance(menu.get("items", []), list)
            or len(menu.get("items", [])) > 10
        ):
            raise ValidationError("invalid_menu", "Menu requires at most ten items.")
        for item in menu.get("items", []):
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("sub_menu_items", []), list)
                or len(item.get("sub_menu_items", [])) > 5
            ):
                raise ValidationError(
                    "invalid_menu", "A menu item has at most five subitems."
                )
        return await self._native_write(
            "PUT",
            "/v2/menu",
            {"menu": menu},
            kind="put_menu",
            operation_id=operation_id,
            response_check=lambda data: returned_field(data, "version", int),
        )

    async def create_panel(
        self,
        scope: str,
        panel: dict,
        *,
        target_type: str = "all",
        user_openids: list[str] | None = None,
        group_openids: list[str] | None = None,
        operation_id: str | None = None,
    ) -> dict:
        """Create a command panel for a conversation type.

        Only group and C2C panels can target specific OpenIDs.
        """
        if scope not in ("group", "c2c", "channel", "dm") or target_type not in (
            "all",
            "specific",
        ):
            raise ValidationError(
                "invalid_panel", "Use a documented scope and target type."
            )
        body = {"scope": scope, "target_type": target_type, "panel": panel_body(panel)}
        if target_type == "specific":
            key = (
                "group_openids"
                if scope == "group"
                else "user_openids"
                if scope == "c2c"
                else None
            )
            if key is None or (user_openids is None) == (group_openids is None):
                raise ValidationError(
                    "invalid_panel", "Only group or C2C may select matching targets."
                )
            body[key] = ids(group_openids if key == "group_openids" else user_openids)
        elif user_openids is not None or group_openids is not None:
            raise ValidationError(
                "invalid_panel", "An all-target panel cannot select identities."
            )
        return await self._native_write(
            "POST",
            "/v2/panels",
            body,
            kind="create_panel",
            operation_id=operation_id,
            response_check=lambda data: returned_field(data, "panel_id"),
        )

    async def update_panel(
        self, panel_id: str, panel: dict, *, operation_id: str | None = None
    ) -> dict:
        """Replace the contents of an existing panel."""
        return await self._native_write(
            "PUT",
            f"/v2/panels/{segment(panel_id)}",
            {"panel": panel_body(panel)},
            kind="update_panel",
            operation_id=operation_id,
            response_check=lambda data: returned_field(data, "version", int),
        )

    async def delete_panel(
        self, panel_id: str, *, operation_id: str | None = None
    ) -> dict | None:
        """Remove a panel by its QQ panel ID."""
        return await self._native_write(
            "DELETE",
            f"/v2/panels/{segment(panel_id)}",
            None,
            kind="delete_panel",
            operation_id=operation_id,
        )

    async def set_panel_target(
        self,
        panel_id: str,
        op: str,
        *,
        user_openids: list[str] | None = None,
        group_openids: list[str] | None = None,
        operation_id: str | None = None,
    ) -> dict | None:
        """Add or remove up to 20 users or groups without mixing target types."""
        if op not in ("add", "del") or (user_openids is None) == (
            group_openids is None
        ):
            raise ValidationError(
                "invalid_panel", "Choose add or del and exactly one target kind."
            )
        body = (
            {"op": op, "user_openids": ids(user_openids)}
            if user_openids is not None
            else {"op": op, "group_openids": ids(group_openids)}
        )
        return await self._native_write(
            "PUT",
            f"/v2/panels/{segment(panel_id)}/target",
            body,
            kind="set_panel_target",
            operation_id=operation_id,
        )
