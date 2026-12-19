import ast
from importlib.util import resolve_name
from pathlib import Path
from typing import get_type_hints

from qq_v2_sdk import QQAPI, SentMessage, api, models, responses
from qq_v2_sdk.models import sent


def test_sent_message_exports_and_api_annotations():
    assert (
        SentMessage is models.SentMessage is sent.SentMessage is responses.SentMessage
    )
    for send in (QQAPI.send_group_media, QQAPI.send_c2c_media):
        assert get_type_hints(send)["return"] is SentMessage


def test_api_does_not_import_event_models_or_client():
    root = Path(api.__file__).parent
    for path in root.rglob("*.py"):
        package = ".".join((api.__name__, *path.parent.relative_to(root).parts))
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                name = "." * node.level + (node.module or "")
                names = [resolve_name(name, package)]
            else:
                continue
            for name in names:
                assert name != "qq_v2_sdk" and not name.startswith(
                    ("qq_v2_sdk.models", "qq_v2_sdk.client")
                ), f"{path.name}:{node.lineno} imports {name}"
