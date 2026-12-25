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
    TuwenCard,
    ValidationError,
)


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
