import pytest
from test_sdk_event_shapes import DOCUMENTED, SDK_COMPATIBILITY

from qq_v2_sdk import (
    QQAPI,
    C2CMessage,
    C2CNotification,
    ConnectionEvent,
    DirectMessage,
    GenericEvent,
    GroupMessage,
    GroupNotification,
    GuildMessage,
    HTTPTransport,
    Interaction,
    Notification,
    RawEnvelope,
    ValidationError,
    parse_event,
)

SAMPLES = dict(DOCUMENTED + SDK_COMPATIBILITY)


@pytest.fixture
def api(config):
    return QQAPI(HTTPTransport(config["identity"], config["secret"]))


def envelope(name, body):
    payload = {"op": 0, "t": name, "d": body, "id": "outer"}
    return RawEnvelope(payload, 100, "websocket", (0, 1), "session", "gen")


def test_model_selection_and_round_trip(api):
    classes = {
        "GROUP_AT_MESSAGE_CREATE": GroupMessage,
        "GROUP_MESSAGE_CREATE": GroupMessage,
        "C2C_MESSAGE_CREATE": C2CMessage,
        "AT_MESSAGE_CREATE": GuildMessage,
        "MESSAGE_CREATE": GuildMessage,
        "DIRECT_MESSAGE_CREATE": DirectMessage,
        "INTERACTION_CREATE": Interaction,
        "READY": ConnectionEvent,
        "RESUMED": ConnectionEvent,
        "GROUP_ADD_ROBOT": GroupNotification,
        "GROUP_MSG_RECEIVE": GroupNotification,
        "FRIEND_ADD": C2CNotification,
        "C2C_MSG_RECEIVE": C2CNotification,
    }
    for name, body in SAMPLES.items():
        source = envelope(name, body)
        event = parse_event(source, api)
        assert type(event) is classes.get(name, Notification), name
        assert event.envelope == source and event.event_id == "outer"


def test_sender_uses_the_scene_specific_id(api):
    for name, field in (
        ("GROUP_MESSAGE_CREATE", "member_openid"),
        ("C2C_MESSAGE_CREATE", "user_openid"),
        ("AT_MESSAGE_CREATE", "id"),
        ("DIRECT_MESSAGE_CREATE", "id"),
    ):
        body = SAMPLES[name]
        message = parse_event(envelope(name, body), api)
        assert message.author.id == body["author"][field]
        assert message.author.raw is message.data["author"]


def test_malformed_known_events_keep_diagnostics(api):
    group = SAMPLES["GROUP_MESSAGE_CREATE"]
    for body, key in (
        (dict(group, author={"id": "wrong"}), "author.member_openid"),
        (dict(group, content=23), "content"),
    ):
        event = parse_event(envelope("GROUP_MESSAGE_CREATE", body), api)
        assert isinstance(event, GenericEvent)
        assert key in event.schema_missing + event.schema_invalid
        assert event.to_dict()["d"] == body
    assert isinstance(parse_event(envelope("RESUMED", []), api), GenericEvent)

    source = envelope("FRIEND_ADD", SAMPLES["FRIEND_ADD"])
    del source.payload["id"]
    notice = parse_event(source, api)
    assert isinstance(notice, GenericEvent) and notice.schema_missing == ("event_id",)


def test_unknown_dispatch_keeps_nested_values_isolated(api):
    source = envelope("FUTURE_EVENT", {"nested": [{"values": [2**80, None]}]})
    event = parse_event(source, api)
    assert isinstance(event, GenericEvent)
    source.payload["d"]["nested"].clear()
    event.envelope.payload["d"]["nested"][0].clear()
    event.to_dict()["d"]["nested"][0]["values"].clear()
    assert event.data["nested"][0]["values"] == (2**80, None)
    with pytest.raises(TypeError):
        event.data["nested"][0]["values"] = ()


def test_interaction_data_and_dispatch_boundary(api):
    source = envelope("INTERACTION_CREATE", SAMPLES["INTERACTION_CREATE"])
    event = parse_event(source, api)
    assert event.id == "interaction" and event.resolved["button_id"] == "confirm"
    with pytest.raises(TypeError):
        event.resolved["button_id"] = "changed"
    source.payload["op"] = 1
    with pytest.raises(ValidationError):
        parse_event(source, api)
