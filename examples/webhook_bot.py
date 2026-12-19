"""Serve interaction callbacks behind an HTTPS reverse proxy."""

import os

from qq_v2_sdk import Client, Interaction

client = Client(
    os.environ["QQ_APP_ID"], os.environ["QQ_APP_SECRET"], event_mode="typed"
)


@client.event
async def on_interaction_create(event: Interaction) -> None:
    if event.requires_ack:
        await event.ack()


if __name__ == "__main__":
    client.run_webhook(host="127.0.0.1", port=8080, path="/qq")
