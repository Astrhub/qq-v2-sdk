"""Reply to group mentions and direct messages over the QQ gateway."""

import os

from qq_v2_sdk import Client, Intents, RawEnvelope

intents = Intents.from_events("GROUP_AT_MESSAGE_CREATE", "C2C_MESSAGE_CREATE")
client = Client(os.environ["QQ_APP_ID"], os.environ["QQ_APP_SECRET"], intents=intents)


@client.event
async def on_raw_event(event: RawEnvelope) -> None:
    print("Received event", event.payload.get("t"))


@client.event
async def on_ready(event: RawEnvelope) -> None:
    print("Connected to QQ on shard", event.shard)


@client.event
async def on_group_at_message_create(event: RawEnvelope) -> None:
    data = event.payload["d"]
    await client.api.post_group_message(
        data["group_openid"],
        content="Hello, group!",
        msg_id=data["id"],
        msg_seq=1,
    )


@client.event
async def on_c2c_message_create(event: RawEnvelope) -> None:
    data = event.payload["d"]
    await client.api.post_c2c_message(
        data["author"]["user_openid"],
        content="Hello!",
        msg_id=data["id"],
        msg_seq=1,
    )


if __name__ == "__main__":
    client.run()
