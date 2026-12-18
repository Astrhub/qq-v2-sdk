"""Mention the bot with /demo to receive a card and an uploaded image."""

import os

from qq_v2_sdk import Client, Intents, RawEnvelope

image_url = os.environ["QQ_IMAGE_URL"]
client = Client(
    os.environ["QQ_APP_ID"],
    os.environ["QQ_APP_SECRET"],
    intents=Intents.from_events("GROUP_AT_MESSAGE_CREATE"),
)


@client.event
async def on_group_at_message_create(event: RawEnvelope) -> None:
    data = event.payload["d"]
    if not data.get("content", "").strip().endswith("/demo"):
        return
    group = data["group_openid"]
    card = {
        "type": "tuwen",
        "content": {
            "title": "QQ Bot API v2",
            "description": "Read the QQ developer guide.",
            "url": "https://bot.q.qq.com/wiki/develop/api-v2/",
            "pic_url": image_url,
        },
    }
    await client.api.post_group_message(
        group, msg_type=8, card=card, msg_id=data["id"], msg_seq=1
    )
    upload = await client.api.post_group_file(
        group, file_type=1, url=image_url, srv_send_msg=False
    )
    await client.api.post_group_message(
        group,
        msg_type=7,
        media={"file_info": upload["file_info"]},
        msg_id=data["id"],
        msg_seq=2,
    )


if __name__ == "__main__":
    client.run()
