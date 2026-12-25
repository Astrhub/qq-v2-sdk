from collections import UserList
from types import MappingProxyType

import pytest
from aiohttp import web
from test_transport_http import MappedSession, upstream

from qq_v2_sdk import (
    Ark,
    Button,
    Client,
    Embed,
    KeyboardBuilder,
    Markdown,
    RequestSpec,
    TuwenCard,
    V2Error,
    ValidationError,
    build_c2c_message_request,
    build_c2c_stream_message_request,
    build_channel_message_request,
    build_dm_message_request,
    build_group_message_request,
)


def test_chat_requests_preserve_reply_context_and_snapshot_fields():
    extra = {"future": {"flags": [0]}}
    spec = build_group_message_request(
        "g/1", content="hi", msg_id="m", msg_seq=2, extra_body=extra
    )
    extra["future"]["flags"].append(1)
    assert spec == RequestSpec(
        "production",
        "POST",
        "/v2/groups/g%2F1/messages",
        json_body={
            "msg_type": 0,
            "content": "hi",
            "msg_id": "m",
            "msg_seq": 2,
            "future": {"flags": [0]},
        },
    )
    keys = KeyboardBuilder().row(Button("Go", "/go", type=2, enter=True))
    spec = build_c2c_message_request(
        "u", 2, markdown=Markdown("hi"), keyboard=keys, event_id="e", is_wakeup=False
    )
    assert spec.path == "/v2/users/u/messages"
    assert spec.json_body == {
        "msg_type": 2,
        "markdown": {"content": "hi"},
        "keyboard": keys.to_dict(),
        "event_id": "e",
        "is_wakeup": False,
    }


def test_chat_requests_reject_conflicting_sources_and_extensions():
    with pytest.raises(ValidationError, match="mutually exclusive"):
        build_group_message_request("g", msg_id="m", event_id="e")
    with pytest.raises(ValidationError, match="conflicts"):
        build_c2c_message_request("u", extra_body={"MSG_SEQ": 0})


def test_message_request_rejects_unserializable_extensions():
    with pytest.raises(ValidationError) as exc:
        build_c2c_message_request(
            "u", extra_body={"future": MappingProxyType({"k": "v"})}
        )
    assert exc.value.code == "invalid_request"
    assert exc.value.phase == "not_sent"


def test_markdown_messages_require_markdown_even_with_keyboard():
    keys = KeyboardBuilder().row(Button("Go", "/go", type=2))
    for build in (build_group_message_request, build_c2c_message_request):
        with pytest.raises(ValidationError, match="requires markdown") as exc:
            build("target", msg_type=2, keyboard=keys)
        assert exc.value.code == "invalid_message"
        assert exc.value.phase == "not_sent"


def test_message_targets_reject_dot_segments():
    for target in (".", ".."):
        with pytest.raises(ValidationError) as exc:
            build_group_message_request(target, content="hi")
        assert exc.value.code == "invalid_id"
    assert (
        build_c2c_message_request("a.b", content="hi").path == "/v2/users/a.b/messages"
    )


def test_stream_requests_distinguish_initial_and_final_fragments():
    first = build_c2c_stream_message_request("u", "start", 0, msg_id="m", msg_seq=1)
    assert first == RequestSpec(
        "production",
        "POST",
        "/v2/users/u/stream_messages",
        json_body={
            "input_mode": "append",
            "input_state": 1,
            "content_type": "text",
            "index": 0,
            "content_raw": "start",
            "msg_id": "m",
            "msg_seq": 1,
        },
    )
    with pytest.raises(ValidationError, match="stream_msg_id"):
        build_c2c_stream_message_request("u", "end", 1)
    final = build_c2c_stream_message_request(
        "u", "end", 1, stream_msg_id="s", input_state=10
    )
    assert isinstance(final.json_body, dict)
    assert final.json_body["stream_msg_id"] == "s"
    assert final.json_body["input_state"] == 10


def test_stream_suggest_prompts_reject_non_json_values():
    for value in (float("nan"), b"binary"):
        with pytest.raises(ValidationError) as exc:
            build_c2c_stream_message_request(
                "u",
                "",
                0,
                input_state=20,
                suggest_prompt=[{"text": "ok", "future": value}],
            )
        assert exc.value.code == "invalid_request"
        assert exc.value.phase == "not_sent"


def test_channel_and_dm_requests_keep_distinct_image_formats():
    channel = build_channel_message_request(
        "c",
        content="hi",
        message_reference={"message_id": "m"},
        file_image=b"image",
        extra_body={"flag": False},
    )
    assert channel == RequestSpec(
        "production",
        "POST",
        "/channels/c/messages",
        multipart={
            "content": "hi",
            "message_reference": '{"message_id": "m"}',
            "file_image": b"image",
            "flag": "false",
        },
    )
    url = "https://qq.com/img.png"
    with pytest.raises(ValidationError, match="one image source"):
        build_channel_message_request("c", image=url, file_image=b"image")
    with pytest.raises(V2Error) as exc:
        build_dm_message_request("d", file_image=b"image")
    assert exc.value.code == "unsupported_media"
    assert build_dm_message_request("d", image=url) == RequestSpec(
        "production", "POST", "/dms/d/messages", json_body={"image": url}
    )


def test_channel_multipart_rejects_non_json_fields():
    for value in (float("nan"), b"binary", memoryview(b"data")):
        with pytest.raises(ValidationError) as exc:
            build_channel_message_request(
                "c", file_image=b"img", message_reference={"future": value}
            )
        assert exc.value.code == "invalid_request"
        assert exc.value.phase == "not_sent"


def test_non_multipart_keyboard_rejects_non_json_permission_fields():
    for value in (float("nan"), b"binary"):
        keyboard = KeyboardBuilder().row(
            Button("Go", "/go", type=2, permission={"type": 2, "future": value})
        )
        with pytest.raises(ValidationError) as exc:
            build_channel_message_request("c", keyboard=keyboard)
        assert exc.value.code == "invalid_request"
        assert exc.value.phase == "not_sent"


def test_channel_markdown_rejects_file_image_for_dict_and_builder():
    for markdown in ({"content": "hi"}, Markdown("hi")):
        with pytest.raises(ValidationError, match="Markdown on its own") as exc:
            build_channel_message_request("c", markdown=markdown, file_image=b"image")
        assert exc.value.code == "invalid_message"


async def test_message_builders_use_scene_fields():
    received = []

    async def serve(request):
        if request.path == "/app/getAppAccessToken":
            return web.json_response({"access_token": "fixture", "expires_in": 7200})
        received.append(await request.json())
        return web.json_response({"id": "sent"})

    async with upstream(serve) as base:
        client = Client("app", "fixture-secret")
        client.http._factory = lambda: MappedSession(base)
        async with client:
            api = client.api
            for send in (api.post_group_message, api.post_c2c_message):
                with pytest.raises(ValidationError, match="msg_type=2"):
                    await send("id", markdown=Markdown("hi"))
                with pytest.raises(ValidationError, match="on its own"):
                    await send("id", 2, content="text", markdown=Markdown("hi"))
            keys = KeyboardBuilder().row(
                Button("Go", "/go", type=2),
                Button("More", "info", type=1, unsupport_tips="Please update QQ"),
            )
            await api.post_group_message("g", 2, markdown=Markdown("hi"), keyboard=keys)
            card = TuwenCard("Title", "Text", "https://qq.com", "https://qq.com/p")
            await api.post_c2c_message("u", 8, card=card)
            await api.post_message("c", embed=Embed("Title", fields=["one"]))
            await api.post_dms("d", ark=Ark(24, {"#TITLE#": "Hi"}))
            raw = {"content": "ok", "future": {"field": 1}}
            await api.post_group_message("g", 2, markdown=raw)
            with pytest.raises(ValidationError):
                await api.post_group_message("g", embed=Embed("Title"))
            keys = KeyboardBuilder().row(Button("Go", "/go", type=2, enter=True))
            with pytest.raises(ValidationError):
                await api.post_group_message(
                    "g", 2, markdown=Markdown("hi"), keyboard=keys
                )

            picker = KeyboardBuilder().row(Button("Photo", "/photo", type=2, anchor=1))
            with pytest.raises(ValidationError, match="anchor"):
                await api.post_group_message(
                    "g", 2, markdown=Markdown("hi"), keyboard=picker
                )
            for send in (api.post_message, api.post_keyboard_message, api.post_dms):
                with pytest.raises(ValidationError, match="anchor"):
                    await send("id", markdown=Markdown("hi"), keyboard=picker)
            await api.post_c2c_message("u", 2, markdown=Markdown("hi"), keyboard=picker)

            # Raw dictionaries deliberately skip scene validation.
            raw_picker = picker.to_dict()
            await api.post_group_message(
                "g", 2, markdown=Markdown("hi"), keyboard=raw_picker
            )

    group, c2c, channel, dm, extended, photo, raw_group = received
    assert raw_group["keyboard"] == raw_picker
    assert (
        photo["keyboard"]["content"]["rows"][0]["buttons"][0]["action"]["anchor"] == 1
    )
    assert group["markdown"] == {"content": "hi"}
    button, more = group["keyboard"]["content"]["rows"][0]["buttons"]
    assert more["action"]["unsupport_tips"] == "Please update QQ"
    assert button["action"] == {"type": 2, "data": "/go", "permission": {"type": 2}}
    assert c2c["card"]["type"] == "tuwen"
    assert channel["embed"]["fields"] == [{"name": "one"}]
    assert dm["ark"]["kv"] == [{"key": "#TITLE#", "value": "Hi"}]
    assert extended["markdown"] == raw


def test_callback_group_and_confirmation_payload():
    modal = {"content": "Continue?", "confirm_text": "Yes", "cancel_text": ""}
    button = Button("Allow", "yes", type=1, group_id="choice", modal=modal)
    payload = button.to_dict()
    assert payload["group_id"] == "choice"
    assert payload["render_data"]["visited_label"] == "Allow"
    custom = Button("Allow", "yes", type=1, visited_label="Allowed").to_dict()
    assert custom["render_data"]["visited_label"] == "Allowed"
    assert payload["action"]["modal"] == modal
    modal["content"] = "Changed"
    assert payload["action"]["modal"]["content"] == "Continue?"


@pytest.mark.parametrize(
    "content", ["   ", "\n", "联系 MailTo:help@example.org", "tel:123", "sms:123"]
)
def test_confirmation_rejects_blank_prompts_and_links(content):
    with pytest.raises(ValidationError, match="Confirmation content"):
        Button("Go", "go", type=1, modal={"content": content}).to_dict()


def test_button_text_rejects_invisible_only_values_and_preserves_emoji():
    for invisible in ("\u200b", "\x00", " \ufeff\u2060 ", "\ufe0f"):
        with pytest.raises(ValidationError, match="Confirmation content"):
            Button("Go", "go", type=1, modal={"content": invisible}).to_dict()
        with pytest.raises(ValidationError, match="group_id"):
            Button("Go", "go", type=1, group_id=invisible).to_dict()

    emoji = "👩\u200d💻"
    payload = Button(
        "Go", "go", type=1, group_id=emoji, modal={"content": emoji}
    ).to_dict()
    assert payload["group_id"] == payload["action"]["modal"]["content"] == emoji


def test_confirmation_accepts_inclusive_limits():
    modal = {
        "content": "确" * 40,
        "confirm_text": "继续执行",
        "cancel_text": "取消执行",
    }
    assert Button("Go", "go", type=1, modal=modal).to_dict()["action"]["modal"] == modal


def test_callback_group_id_limits():
    for group_id in ("", "  ", "a\tb", "a\x7fb", "x" * 513):
        with pytest.raises(ValidationError, match="group_id"):
            Button("Go", "go", type=1, group_id=group_id).to_dict()
    group_id = "x" * 512
    assert (
        Button("Go", "go", type=1, group_id=group_id).to_dict()["group_id"] == group_id
    )


def test_invalid_button_options():
    for options in (
        {"group_id": "choice"},
        {"anchor": True},
        {"anchor": 1, "enter": True},
        {"modal": {"content": "https://example.org"}},
        {"modal": {"content": "x" * 41}},
        {"modal": {"content": "?", "confirm_text": "Agree"}},
    ):
        with pytest.raises(ValidationError):
            Button("Go", "/go", type=2, **options).to_dict()
    with pytest.raises(ValidationError):
        Button("Go", "yes", type=1, anchor=1).to_dict()


def test_template_parameters_and_keyboard_limits():
    md = Markdown(template_id=1, params=MappingProxyType({"k": ("a", "b")}))
    assert md.to_dict()["params"] == [{"key": "k", "values": ["a", "b"]}]
    assert Embed("T", fields=UserList(["F"])).to_dict()["fields"] == [{"name": "F"}]
    ark = Ark(1, {"k": (MappingProxyType({"a": "b"}),)})
    assert ark.to_dict()["kv"][0]["obj"][0]["obj_kv"] == [{"key": "a", "value": "b"}]
    with pytest.raises(ValidationError):
        Markdown(template_id=1, params={"k": "Alice"}).to_dict()
    with pytest.raises(ValidationError):
        Embed("T", fields=b"").to_dict()
    with pytest.raises(ValidationError):
        Markdown("hi", template_id=1).to_dict()
    with pytest.raises(ValidationError):
        Button("Go", "data", type=1, unsupport_tips="").to_dict()
    button = Button("Go", "data", type=1, id="go")
    with pytest.raises(ValidationError):
        KeyboardBuilder().row(button).row(button).to_dict()
    with pytest.raises(ValidationError):
        KeyboardBuilder().row(*([button] * 6))
    keys = KeyboardBuilder()
    for _ in range(5):
        keys.row(Button("Go", "data", type=1))
    with pytest.raises(ValidationError):
        keys.row(button)
