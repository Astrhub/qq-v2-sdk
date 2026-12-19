"""Reply to group mentions and direct messages over the QQ gateway."""

import os

from qq_v2_sdk import (
    C2CMessage,
    Client,
    ConnectionEvent,
    GroupMessage,
    Intents,
    RawEnvelope,
)

intents = Intents.from_events("GROUP_AT_MESSAGE_CREATE", "C2C_MESSAGE_CREATE")
client = Client(
    os.environ["QQ_APP_ID"],
    os.environ["QQ_APP_SECRET"],
    intents=intents,
    event_mode="typed",
)


@client.event
async def on_raw_event(event: RawEnvelope) -> None:
    print("Received event", event.payload.get("t"))


@client.event
async def on_ready(event: ConnectionEvent) -> None:
    print("Connected to QQ, session", event.session_id)


@client.event
async def on_group_at_message_create(event: GroupMessage) -> None:
    await event.reply("Hello, group!")


@client.event
async def on_c2c_message_create(event: C2CMessage) -> None:
    await event.reply("Hello!")


if __name__ == "__main__":
    client.run()
