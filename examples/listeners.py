"""Wait for a follow-up message from the same member in an independent listener."""

import asyncio
import os

from qq_v2_sdk import Client, GroupMessage, Intents

intents = Intents.from_events("GROUP_AT_MESSAGE_CREATE")
client = Client(
    os.environ["QQ_APP_ID"],
    os.environ["QQ_APP_SECRET"],
    intents=intents,
    event_mode="typed",
)


@client.listen("GROUP_AT_MESSAGE_CREATE", timeout=45)
async def follow_up(event: GroupMessage) -> None:
    if event.content != "/next":
        return
    try:
        next_message = await client.wait_for(
            "GROUP_AT_MESSAGE_CREATE",
            check=lambda other: (
                other.group_openid == event.group_openid
                and other.author.id == event.author.id
            ),
            timeout=30,
        )
    except asyncio.TimeoutError:
        return
    if isinstance(next_message, GroupMessage):
        await next_message.reply("Received.")


if __name__ == "__main__":
    client.run()
