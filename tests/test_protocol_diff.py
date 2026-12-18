"""Offline protocol diff CLI against small independent official snapshots."""

import json
import subprocess
import sys
from pathlib import Path

from qq_v2_sdk.http_catalog import HTTP_TARGETS

ROOT = Path(__file__).resolve().parents[1]


def diff(*args: str):
    return subprocess.run(
        [sys.executable, "tools/protocol_diff.py", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def api_page(timestamp, method, url):
    return (
        f"<!-- 来源: https://bot.q.qq.com/wiki/develop/api-v2/autogen/api/new.html · 抓取 {timestamp} -->\n"
        f"| HTTP URL | {url} |\n| HTTP Method | {method} |\n"
    )


def event_page(timestamp, name, expression):
    return f"<!-- 抓取 {timestamp} -->\n| 事件名 | {name} |\n| Intent | FUTURE ({expression}) |\n"


def permission_page(timestamp, bit):
    return (
        f"<!-- 抓取 {timestamp} -->\n| 事件名 | GROUP_BOT_PERMISSION_CHANGE |\n"
        f"| Intent | GROUP_AND_C2C_EVENT (1<<{bit}) |\n"
    )


def write_snapshot(root: Path, files: dict[str, str]):
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return root


def test_snapshot_diff_reports_added_events_and_intent_changes(tmp_path):
    snapshot = write_snapshot(
        tmp_path / "snap",
        {
            "autogen/api/new.md": api_page(
                "2026-12-18T18:00:00+08:00", "get", "/v3/new"
            ),
            "autogen/event/next.md": event_page(
                "2026-12-18T18:00:00+08:00", "FUTURE_EVENT", "1<<20"
            ),
            "autogen/event/permission.md": permission_page(
                "2026-12-18T18:00:00+08:00", 26
            ),
            "autogen/event/ready.md": event_page(
                "2026-12-18T18:00:00+08:00", "READY", "1<<30"
            ),
            "server-inter/channel/content/forum/open_forum.md": "- OPEN_FORUM_THREAD_CREATE\n",
            "server-inter/channel/role/audio_or_live_channel_member.md": "## AUDIO_OR_LIVE_CHANNEL_MEMBER_EXIT\n",
        },
    )

    proc = diff(str(snapshot))

    assert proc.returncode == 0, proc.stderr
    result = json.loads(proc.stdout)
    assert result["new_http"] == ["GET /v3/new"]
    assert result["new_events"] == ["FUTURE_EVENT"]
    assert result["intent_changes"] == [
        {
            "event": "GROUP_BOT_PERMISSION_CHANGE",
            "sdk_bit": 25,
            "doc_bit": 26,
        }
    ]
    assert "OPEN_FORUM_THREAD_CREATE" not in result["undocumented_events"]
    assert "AUDIO_OR_LIVE_CHANNEL_MEMBER_EXIT" not in result["undocumented_events"]
    assert result["pages"] == {}
    assert "POST /channels/{channel_id}/announces" in result["undocumented_http"]


def test_payload_only_snapshot(tmp_path):
    snapshot = write_snapshot(
        tmp_path / "snap",
        {
            "dev-prepare/event-emit/payload.md": (
                "```\nGUILDS (1 << 0)\n  - CHANNEL_CREATE\n"
                "  - FUTURE_GUILD_EVENT\n```\n"
            ),
        },
    )

    proc = diff(str(snapshot))

    assert proc.returncode == 0, proc.stderr
    result = json.loads(proc.stdout)
    assert result["new_events"] == ["FUTURE_GUILD_EVENT"]
    assert "CHANNEL_CREATE" not in result["undocumented_events"]
    assert result["intent_changes"] == []


def test_malformed_intent_declaration_invalidates_payload_snapshot(tmp_path):
    snapshot = write_snapshot(
        tmp_path / "snap",
        {
            "dev-prepare/event-emit/payload.md": (
                "```\nGUILDS (1 << 0)\n  - CHANNEL_CREATE\n"
                "GUILD_MEMBERS (1 << x)\n  - GUILD_MEMBER_ADD\n```\n"
            ),
        },
    )

    proc = diff(str(snapshot))

    assert proc.returncode == 2
    assert proc.stdout == ""
    assert "payload.md" in proc.stderr

    write_snapshot(
        snapshot,
        {
            "dev-prepare/event-emit/payload.md": (
                "```\nGUILDS (1 << 0)\n  - CHANNEL_CREATE\n"
                "GUILD_MEMBERS (1 << 1) // members\n  - GUILD_MEMBER_ADD\n```\n"
            ),
        },
    )
    proc = diff(str(snapshot))

    assert proc.returncode == 0, proc.stderr
    result = json.loads(proc.stdout)
    assert result["intent_changes"] == []
    assert "GUILD_MEMBER_ADD" not in result["undocumented_events"]


def test_previous_snapshot_ignores_timestamps_and_reports_page_changes(tmp_path):
    legacy = {
        "openapi/keep.md": "GET /gateway/bot\n",
        "server-inter/old.md": "`POST /channels/{channel_id}/messages`\n",
        "autogen/api/same.md": api_page("old", "GET", "/same"),
        "autogen/api/gone.md": api_page("old", "POST", "/gone"),
        "openapi/change.md": "before",
    }
    updated = {
        **legacy,
        "autogen/api/same.md": api_page("new", "GET", "/same"),
        "openapi/change.md": "after",
        "openapi/new.md": "GET /fresh\n",
    }
    del updated["autogen/api/gone.md"]
    older = write_snapshot(tmp_path / "old", legacy)
    newer = write_snapshot(tmp_path / "new", updated)

    proc = diff(str(newer), "--previous", str(older))

    assert proc.returncode == 0, proc.stderr
    result = json.loads(proc.stdout)
    assert result["pages"] == {
        "added": ["openapi/new.md"],
        "removed": ["autogen/api/gone.md"],
        "changed": ["openapi/change.md"],
    }
    assert "GET /gateway/bot" not in result["undocumented_http"]
    assert "POST /channels/{channel_id}/messages" not in result["undocumented_http"]
    assert "GET /fresh" in result["new_http"]


def test_empty_snapshot_fails(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()

    proc = diff(str(empty))

    assert proc.returncode == 2
    assert proc.stderr.strip()
    assert proc.stdout == ""


def test_malformed_api_page_fails_snapshot(tmp_path):
    snapshot = write_snapshot(
        tmp_path / "snap",
        {
            "autogen/api/good.md": api_page(
                "2026-12-18T18:00:00+08:00", "GET", "/v3/good"
            ),
            "autogen/api/broken.md": "| HTTP URL | /incomplete |\n",
        },
    )

    proc = diff(str(snapshot))

    assert proc.returncode == 2
    assert "broken.md" in proc.stderr
    assert proc.stdout == ""


def test_catalog_sources():
    announces = HTTP_TARGETS["A104"]
    assert announces.source.endswith("/v2_groups_group_openid_announces.get.html")
    assert announces.since == "0.1.0"
    assert "tencent-connect/botpy" in HTTP_TARGETS["A011"].source
    assert HTTP_TARGETS["A079"].deprecated
