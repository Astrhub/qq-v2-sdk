"""Benchmark local Webhook verification and duplicate delivery."""

import asyncio
import json
import time

from _measure import arguments, measure

from qq_v2_sdk.transport.webhook import Webhook, signing_key

APPID = "fixture-app"
SECRET = "fixture-secret"
NOW = 1000
KEY = signing_key(SECRET)


class Request:
    """Provide a signed streaming request without network I/O."""

    def __init__(self, raw: bytes, signature: str) -> None:
        self.raw = raw
        self.method = "POST"
        self.headers = {
            "X-Bot-Appid": APPID,
            "X-Signature-Timestamp": str(NOW),
            "X-Signature-Ed25519": signature,
        }

    async def stream(self):
        yield self.raw


class Receiver:
    def __init__(self):
        self.accepted = 0

    async def accept(self, envelope):
        if envelope.payload["s"] != self.accepted + 1:
            raise RuntimeError("out-of-order or duplicate delivery")
        self.accepted += 1


def sample(seq: int) -> Request:
    """Prepare a signed request outside the timed batch."""
    payload = {"op": 0, "s": seq, "t": "FUTURE_EVENT", "d": {"extra": [1, 2]}}
    raw = json.dumps(payload, separators=(",", ":")).encode()
    return Request(raw, KEY.sign(str(NOW).encode() + raw).hex())


async def main(args):
    samples = [sample(i + 1) for i in range(max(args.count, args.warmup))]

    async def run(count, record):
        receiver = Receiver()
        hook = Webhook(APPID, SECRET, receiver, clock=lambda: NOW)

        async def deliver(index):
            response = await hook.handle(samples[index])
            if response != ({"op": 12}, 200) or receiver.accepted != index + 1:
                raise RuntimeError(f"wrong or premature acknowledgement: {response}")

        try:
            for i in range(count):
                start = time.perf_counter()
                if copies == 1:
                    await deliver(i)
                else:
                    await asyncio.gather(*(deliver(i) for _ in range(copies)))
                record(time.perf_counter() - start)
            return {"accepted": receiver.accepted, "requests": count * copies}
        finally:
            await hook.aclose()

    copies = 1
    await measure("verify_webhook", args, run)
    if hasattr(Webhook, "_deliver"):
        copies = 4
        await measure("webhook_duplicate", args, run)


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(main(arguments(1000)), 180))
