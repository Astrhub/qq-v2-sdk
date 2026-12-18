import pytest

from qq_v2_sdk import RobotKey, TransportIdentity, V2Error


@pytest.fixture
def config():
    identity = TransportIdentity(RobotKey("fixture-app"), intents=1 << 25)
    return {"identity": identity, "secret": "fixture-secret"}


class Receiver:
    def __init__(self):
        self.events = []
        self.full = False

    async def accept(self, envelope):
        if self.full:
            raise V2Error("queue_full", "Receiver is full.", status=503)
        self.events.append(envelope)


@pytest.fixture
def receiver():
    return Receiver()
