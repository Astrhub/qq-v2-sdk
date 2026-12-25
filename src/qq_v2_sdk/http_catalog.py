"""Describe the HTTP endpoints in the QQ Bot API v2."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Endpoint:
    """Record the route, side effects, pagination and access requirements of an endpoint."""

    identifier: str
    method: str
    path: str
    stage: str
    effect: str
    pagination: str | None
    support: str
    permission: str = "qq_response_required"
    source: str | None = None
    since: str | None = None
    deprecated: bool = False


_TARGETS = """
A001 GET /gateway M4 autogen/api/gateway.get 0.1.0
A002 GET /gateway/bot M4 openapi/wss/shard_url_get 0.1.0
A003 GET /users/@me M4 autogen/api/users_me.get 0.1.0
A004 GET /users/@me/guilds M4 autogen/api/users_me_guilds.get 0.1.0
A005 POST /v2/generate_url_link M6 autogen/api/v2_generate_url_link.post 0.1.0
A006 POST /v2/groups/{group_openid}/messages M5 autogen/api/v2_groups_group_openid_messages.post 0.1.0
A007 DELETE /v2/groups/{group_openid}/messages/{message_id} M5 autogen/api/v2_groups_group_openid_messages_message_id.delete 0.1.0
A008 POST /v2/users/{user_openid}/messages M5 autogen/api/v2_users_user_openid_messages.post 0.1.0
A009 DELETE /v2/users/{user_openid}/messages/{message_id} M5 autogen/api/v2_users_user_openid_messages_message_id.delete 0.1.0
A010 POST /v2/users/{user_openid}/stream_messages M5 autogen/api/v2_users_user_openid_stream_messages.post 0.1.0
A011 GET /channels/{channel_id}/messages/{message_id} M4 botpy 0.1.0
A012 POST /channels/{channel_id}/messages M5 server-inter/channel/message/send 0.1.0
A013 PATCH /channels/{channel_id}/messages/{message_id} M5 botpy 0.1.0
A014 DELETE /channels/{channel_id}/messages/{message_id} M5 server-inter/channel/message/recall 0.1.0
A015 POST /users/@me/dms M5 server-inter/channel/message/dms 0.1.0
A016 POST /dms/{guild_id}/messages M5 server-inter/channel/message/dms 0.1.0
A017 DELETE /dms/{guild_id}/messages/{message_id} M5 server-inter/channel/message/dms 0.1.0
A018 POST /v2/groups/{group_openid}/files M5 autogen/api/v2_groups_group_openid_files.post 0.1.0
A019 POST /v2/users/{user_openid}/files M5 autogen/api/v2_users_user_openid_files.post 0.1.0
A020 POST /v2/groups/{group_id}/upload_prepare M5 autogen/api/v2_groups_group_id_upload_prepare.post 0.1.0
A021 POST /v2/groups/{group_id}/upload_part_finish M5 autogen/api/v2_groups_group_id_upload_part_finish.post 0.1.0
A022 POST /v2/users/{user_id}/upload_prepare M5 autogen/api/v2_users_user_id_upload_prepare.post 0.1.0
A023 POST /v2/users/{user_id}/upload_part_finish M5 autogen/api/v2_users_user_id_upload_part_finish.post 0.1.0
A024 GET /v2/groups/{group_openid}/info M4 autogen/api/v2_groups_group_openid_info.get 0.1.0
A025 GET /v2/groups/{group_openid}/bot_state M4 autogen/api/v2_groups_group_openid_bot_state.get 0.1.0
A026 GET /v2/groups/{group_openid}/members/{member_openid} M3 autogen/api/v2_groups_group_openid_members_member_openid.get 0.1.0
A027 GET /v2/groups/{group_openid}/members M3 autogen/api/v2_groups_group_openid_members.get 0.1.0
A028 GET /v2/groups/{group_openid}/restrict_chat_setting M4 autogen/api/v2_groups_group_openid_restrict_chat_setting.get 0.1.0
A029 POST /v2/groups/{group_openid}/restrict_chat_setting M6 autogen/api/v2_groups_group_openid_restrict_chat_setting.post 0.1.0
A030 POST /v2/groups/{group_openid}/batch_remove_members M6 autogen/api/v2_groups_group_openid_batch_remove_members.post 0.1.0
A031 GET /v2/groups/{group_openid}/member_blacklist M4 autogen/api/v2_groups_group_openid_member_blacklist.get 0.1.0
A032 POST /v2/groups/{group_openid}/member_blacklist M6 autogen/api/v2_groups_group_openid_member_blacklist.post 0.1.0
A033 GET /v2/groups/{group_openid}/join_request_list M4 autogen/api/v2_groups_group_openid_join_request_list.get 0.1.0
A034 POST /v2/groups/{group_openid}/approval_join_request/{member_openid} M6 autogen/api/v2_groups_group_openid_approval_join_request_member_openid.post 0.1.0
A035 GET /v2/groups/join_approval_strategy M4 autogen/api/v2_groups_join_approval_strategy.get 0.1.0
A036 POST /v2/groups/join_approval_strategy M6 autogen/api/v2_groups_join_approval_strategy.post 0.1.0
A037 PATCH /v2/groups/join_approval_strategy/{strategy_id} M6 autogen/api/v2_groups_join_approval_strategy_strategy_id.patch 0.1.0
A038 DELETE /v2/groups/join_approval_strategy/{strategy_id} M6 autogen/api/v2_groups_join_approval_strategy_strategy_id.delete 0.1.0
A039 POST /v2/groups/join_approval_strategy/{strategy_id}/execute M6 autogen/api/v2_groups_join_approval_strategy_strategy_id_execute.post 0.1.0
A040 POST /v2/groups/join_approval_strategy/{strategy_id}/whitelist_users M6 autogen/api/v2_groups_join_approval_strategy_strategy_id_whitelist_users.post 0.1.0
A041 GET /v2/menu M4 autogen/api/v2_menu.get 0.1.0
A042 PUT /v2/menu M6 autogen/api/v2_menu.put 0.1.0
A043 GET /v2/panels M4 autogen/api/v2_panels.get 0.1.0
A044 POST /v2/panels M6 autogen/api/v2_panels.post 0.1.0
A045 GET /v2/panels/{panel_id} M4 autogen/api/v2_panels_panel_id.get 0.1.0
A046 PUT /v2/panels/{panel_id} M6 autogen/api/v2_panels_panel_id.put 0.1.0
A047 DELETE /v2/panels/{panel_id} M6 autogen/api/v2_panels_panel_id.delete 0.1.0
A048 PUT /v2/panels/{panel_id}/target M6 autogen/api/v2_panels_panel_id_target.put 0.1.0
A049 PUT /interactions/{interaction_id} M5 autogen/api/interactions_interaction_id.put 0.1.0
A050 GET /guilds/{guild_id} M4 autogen/api/guilds_guild_id.get 0.1.0
A051 GET /guilds/{guild_id}/channels M4 autogen/api/guilds_guild_id_channels.get 0.1.0
A052 POST /guilds/{guild_id}/channels M6 autogen/api/guilds_guild_id_channels.post 0.1.0
A053 GET /channels/{channel_id} M4 autogen/api/channels_channel_id.get 0.1.0
A054 PATCH /channels/{channel_id} M6 autogen/api/channels_channel_id.patch 0.1.0
A055 DELETE /channels/{channel_id} M6 autogen/api/channels_channel_id.delete 0.1.0
A056 GET /guilds/{guild_id}/members M4 openapi/member/get_members 0.1.0
A057 GET /guilds/{guild_id}/members/{user_id} M4 openapi/member/get_member 0.1.0
A058 DELETE /guilds/{guild_id}/members/{user_id} M6 openapi/member/delete_member 0.1.0
A059 GET /guilds/{guild_id}/roles/{role_id}/members M4 server-inter/channel/role/member/get_role_members 0.1.0
A060 GET /channels/{channel_id}/voice/members M4 botpy 0.1.0
A061 GET /channels/{channel_id}/online_nums M4 server-inter/channel/role/get_online_nums 0.1.0
A062 PATCH /guilds/{guild_id}/mute M6 server-inter/channel/speak/patch_guild_mute 0.1.0
A063 PATCH /guilds/{guild_id}/members/{user_id}/mute M6 server-inter/channel/speak/patch_guild_member_mute 0.1.0
A064 GET /guilds/{guild_id}/message/setting M4 server-inter/channel/speak/setting/message_setting 0.1.0
A065 GET /guilds/{guild_id}/roles M4 server-inter/channel/role-group/get_guild_roles 0.1.0
A066 POST /guilds/{guild_id}/roles M6 server-inter/channel/role-group/post_guild_role 0.1.0
A067 PATCH /guilds/{guild_id}/roles/{role_id} M6 server-inter/channel/role-group/patch_guild_role 0.1.0
A068 DELETE /guilds/{guild_id}/roles/{role_id} M6 server-inter/channel/role-group/delete_guild_role 0.1.0
A069 PUT /guilds/{guild_id}/members/{user_id}/roles/{role_id} M6 server-inter/channel/role-group/put_guild_member_role 0.1.0
A070 DELETE /guilds/{guild_id}/members/{user_id}/roles/{role_id} M6 server-inter/channel/role-group/delete_guild_member_role 0.1.0
A071 GET /channels/{channel_id}/members/{user_id}/permissions M4 server-inter/channel/role-group/channel_permissions/get_channel_permissions 0.1.0
A072 PUT /channels/{channel_id}/members/{user_id}/permissions M6 server-inter/channel/role-group/channel_permissions/put_channel_permissions 0.1.0
A073 GET /channels/{channel_id}/roles/{role_id}/permissions M4 server-inter/channel/role-group/channel_permissions/get_channel_roles_permissions 0.1.0
A074 PUT /channels/{channel_id}/roles/{role_id}/permissions M6 server-inter/channel/role-group/channel_permissions/put_channel_roles_permissions 0.1.0
A075 GET /guilds/{guild_id}/api_permission M4 server-inter/channel/api_permissions/get_guild_api_permission 0.1.0
A076 POST /guilds/{guild_id}/api_permission/demand M6 server-inter/channel/api_permissions/post_api_permission_demand 0.1.0
A077 POST /guilds/{guild_id}/announces M6 server-inter/channel/content/announces/post_guild_announces 0.1.0
A078 DELETE /guilds/{guild_id}/announces/{message_id} M6 server-inter/channel/content/announces/delete_guild_announces 0.1.0
A079 POST /channels/{channel_id}/announces X server-inter/channel/content/announces/post_channel_announces 0.1.0
A080 DELETE /channels/{channel_id}/announces/{message_id} X server-inter/channel/content/announces/delete_channel_announces 0.1.0
A081 GET /channels/{channel_id}/pins M4 server-inter/channel/content/pins/get_pins_message 0.1.0
A082 PUT /channels/{channel_id}/pins/{message_id} M6 server-inter/channel/content/pins/put_pins_message 0.1.0
A083 DELETE /channels/{channel_id}/pins/{message_id} M6 server-inter/channel/content/pins/delete_pins_message 0.1.0
A084 PUT /channels/{channel_id}/messages/{message_id}/reactions/{type}/{id} M6 server-inter/message/trans/emoji 0.1.0
A085 DELETE /channels/{channel_id}/messages/{message_id}/reactions/{type}/{id} M6 server-inter/message/trans/emoji 0.1.0
A086 GET /channels/{channel_id}/messages/{message_id}/reactions/{type}/{id} M4 server-inter/message/trans/emoji 0.1.0
A087 GET /channels/{channel_id}/schedules X server-inter/channel/content/schedule/get_schedules 0.1.0
A088 GET /channels/{channel_id}/schedules/{schedule_id} X server-inter/channel/content/schedule/get_schedule 0.1.0
A089 POST /channels/{channel_id}/schedules X server-inter/channel/content/schedule/post_schedule 0.1.0
A090 PATCH /channels/{channel_id}/schedules/{schedule_id} X server-inter/channel/content/schedule/patch_schedule 0.1.0
A091 DELETE /channels/{channel_id}/schedules/{schedule_id} X server-inter/channel/content/schedule/delete_schedule 0.1.0
A092 POST /channels/{channel_id}/audio M6 server-inter/channel/content/audio/audio_control 0.1.0
A093 PUT /channels/{channel_id}/mic M6 server-inter/channel/content/audio/put_mic 0.1.0
A094 DELETE /channels/{channel_id}/mic M6 server-inter/channel/content/audio/delete_mic 0.1.0
A095 GET /channels/{channel_id}/threads M4 server-inter/channel/content/forum/get_threads_list 0.1.0
A096 GET /channels/{channel_id}/threads/{thread_id} M4 server-inter/channel/content/forum/get_thread 0.1.0
A097 PUT /channels/{channel_id}/threads M6 server-inter/channel/content/forum/put_thread 0.1.0
A098 DELETE /channels/{channel_id}/threads/{thread_id} M6 server-inter/channel/content/forum/delete_thread 0.1.0
A099 POST /v2/media-images/prepare M5 server-inter/message/material-management 0.1.0
A100 POST /v2/media-images/complete M5 server-inter/message/material-management 0.1.0
A101 GET /v2/media-images M4 server-inter/message/material-management 0.1.0
A102 DELETE /v2/media-images/{image_id}/delete M5 server-inter/message/material-management 0.1.0
A103 GET /v2/users/{user_openid}/info M4 autogen/api/v2_users_user_openid_info.get 0.1.0
A104 GET /v2/groups/{group_openid}/announces M4 autogen/api/v2_groups_group_openid_announces.get 0.1.0
"""

_PAGES = {
    "A004": "limit",
    "A027": "cursor",
    "A031": "cursor",
    "A033": "cursor",
    "A035": "cursor",
    "A043": "cursor",
    "A056": "after",
    "A059": "start_index",
    "A086": "cookie",
    "A104": "cursor",
}
_INVITED = frozenset(
    [
        "A026",
        "A027",
        "A029",
        "A030",
        "A031",
        "A032",
        "A033",
        "A034",
        "A035",
        "A036",
        "A037",
        "A038",
        "A039",
        "A040",
        "A104",
    ]
)


_WIKI_PREFIX = "https://bot.q.qq.com/wiki/develop/api-v2/"
_BOTPY_API = "https://github.com/tencent-connect/botpy/blob/e25f3e84bad7217357d8200a9d12939b58285b84/botpy/api.py"

_DEPRECATED = frozenset(["A079", "A080", "A087", "A088", "A089", "A090", "A091"])


def _build():
    result = {}
    for identifier, method, path, stage, origin, since in (
        line.split() for line in _TARGETS.strip().splitlines()
    ):
        if identifier in result:
            raise ValueError(f"duplicate endpoint identifier: {identifier}")
        support = "excluded" if stage == "X" else "native"
        result[identifier] = Endpoint(
            identifier,
            method,
            path,
            stage,
            "read" if method == "GET" else "write",
            _PAGES.get(identifier),
            support,
            "invitation_only_unverified"
            if identifier in _INVITED
            else "qq_response_required",
            _BOTPY_API if origin == "botpy" else f"{_WIKI_PREFIX}{origin}.html",
            since,
            identifier in _DEPRECATED,
        )
    return result


HTTP_TARGETS = _build()
