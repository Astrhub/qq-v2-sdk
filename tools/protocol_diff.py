"""Compare a QQ Bot API v2 Markdown snapshot against the SDK catalog."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from qq_v2_sdk import CONNECTION_EVENTS, EVENT_INTENTS, HTTP_TARGETS

_METHOD = re.compile(r"[A-Z]+")
_SOURCE_LINE = re.compile(r"^<!--\s*来源:.*-->$")
_API_URL = re.compile(r"^\|\s*HTTP URL\s*\|(.*)\|\s*$")
_API_METHOD = re.compile(r"^\|\s*HTTP Method\s*\|(.*)\|\s*$")
_ROUTE_LINE = re.compile(r"^`?([A-Z]+)\s+(\S+?)`?\s*$")
_EVENT_ROW = re.compile(r"^\|\s*事件名\s*\|(.*)\|\s*$")
_INTENT_ROW = re.compile(r"^\|\s*Intent\s*\|(.*)\|\s*$")
_FAMILY = re.compile(r"^([A-Z][A-Z0-9_]*)\s*\(\s*1\s*<<\s*(\d{1,2})\s*\)$")
_EVENT_ITEM = re.compile(r"^\s+-\s+([A-Z0-9_]+)$")
_INTENT_BIT = re.compile(r"(?:[A-Z][A-Z0-9_]*\s*)?\(\s*1\s*<<\s*(\d{1,2})\s*\)")
_DECLARATION = re.compile(r"[A-Z0-9_]+\s*\(")
_EVENT_NAME = re.compile(r"[A-Z][A-Z0-9_]*")
_LEGACY_EVENT_NAME = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+")
_LEGACY_HEADING = re.compile(r"^#{1,6}\s+([A-Z0-9_]+)\s*$")
_LEGACY_LIST = re.compile(r"^-\s+([A-Z0-9_]+)\s*$")
_PATH = re.compile(r"/(?!/)[^\s`]+")
_EXAMPLE_ID = re.compile(r"(?<=/)\d+(?=/|$)")
_API_DIR = "autogen/api"
_EVENT_DIR = "autogen/event"
_INTENT_PAGE = "dev-prepare/event-emit/payload.md"
_LEGACY_EVENT_DIR = "server-inter/channel/"


class SnapshotError(Exception):
    """Report a missing or malformed snapshot."""


def _body(text: str) -> str:
    """Strip the leading source comment line used to date a snapshot page."""
    lines = text.splitlines(keepends=True)
    if lines and _SOURCE_LINE.match(lines[0].strip()):
        return "".join(lines[1:])
    return text


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise SnapshotError(f"cannot read {path}: {exc}") from exc


def _route(method: str, url: str, page: str) -> str:
    """Validate one documented route and return it as ``METHOD /path``."""
    if not _METHOD.fullmatch(method):
        raise SnapshotError(f"{page}: invalid HTTP method {method!r}")
    path = url.split("?", 1)[0].split("#", 1)[0]
    if not _PATH.fullmatch(path):
        raise SnapshotError(f"{page}: invalid HTTP URL {url!r}")
    return f"{method} {path}"


def _api_routes(lines: list[str], page: str) -> set[str]:
    """Extract routes from one autogen API page and reject incomplete or duplicate rows."""
    method = url = None
    routes: set[str] = set()
    for line in lines:
        stripped = line.strip()
        if match := _API_URL.match(stripped):
            if url is not None:
                raise SnapshotError(f"{page}: duplicate HTTP URL row")
            url = match.group(1).strip()
        elif match := _API_METHOD.match(stripped):
            if method is not None:
                raise SnapshotError(f"{page}: duplicate HTTP Method row")
            method = match.group(1).strip().upper()
        if method is not None and url is not None:
            route = _route(method, url, page)
            if route in routes:
                raise SnapshotError(f"{page}: duplicate route {route}")
            routes.add(route)
            method = url = None
    if method is not None or url is not None:
        raise SnapshotError(f"{page}: incomplete HTTP URL and HTTP Method rows")
    if not routes:
        raise SnapshotError(f"{page}: no HTTP URL and HTTP Method rows")
    return routes


def _legacy_path(raw: str) -> str | None:
    """Return a template path for one legacy route, or ``None`` for an example."""
    path = raw.strip("`").split("?", 1)[0].split("#", 1)[0]
    if not _PATH.fullmatch(path):
        return None
    if _EXAMPLE_ID.search(path):
        return None
    return path


def _legacy_routes(lines: list[str]) -> set[str]:
    """Extract template routes from a legacy page that lists one row per route."""
    routes: set[str] = set()
    for line in lines:
        match = _ROUTE_LINE.match(line.strip())
        if not match:
            continue
        path = _legacy_path(match.group(2))
        if path is not None:
            routes.add(f"{match.group(1)} {path}")
    return routes


def _legacy_events(lines: list[str], found: set[str]) -> None:
    """Collect legacy event names listed as headings or bare list items."""
    for line in lines:
        stripped = line.strip()
        match = _LEGACY_HEADING.match(stripped) or _LEGACY_LIST.match(stripped)
        if match and _LEGACY_EVENT_NAME.fullmatch(match.group(1)):
            found.add(match.group(1))


def _set_intent(events: dict[str, int], name: str, bit: int, page: str) -> None:
    if not _EVENT_NAME.fullmatch(name):
        raise SnapshotError(f"{page}: invalid event name {name!r}")
    if not 0 <= bit <= 31:
        raise SnapshotError(f"{page}: intent bit {bit} out of range for {name}")
    if name in events and events[name] != bit:
        raise SnapshotError(f"{page}: {name} has conflicting intent bits")
    events[name] = bit


def _event_page(lines: list[str], page: str, events: dict[str, int]) -> None:
    """Parse one autogen event page whose 事件名 and Intent rows may appear in either order."""
    name = intent = None
    for line in lines:
        stripped = line.strip()
        if match := _EVENT_ROW.match(stripped):
            if name is not None:
                raise SnapshotError(f"{page}: duplicate event name row")
            name = match.group(1).strip()
        elif match := _INTENT_ROW.match(stripped):
            if intent is not None:
                raise SnapshotError(f"{page}: duplicate Intent row")
            intent = match.group(1).strip()
    if name is None:
        raise SnapshotError(f"{page}: missing event name row")
    if intent is None:
        raise SnapshotError(f"{page}: missing Intent row")
    if not (bits := _INTENT_BIT.fullmatch(intent)):
        raise SnapshotError(f"{page}: invalid Intent {intent!r}")
    _set_intent(events, name, int(bits.group(1)), page)


def _intent_block(lines: list[str], page: str, events: dict[str, int]) -> None:
    """Parse intent families and their event items from fenced blocks."""
    in_fence = False
    bit = None
    for lineno, line in enumerate(lines, 1):
        if line.strip().startswith("```"):
            in_fence = not in_fence
            bit = None
            continue
        if not in_fence:
            continue
        content = line.partition("//")[0].rstrip()
        stripped = content.strip()
        if not stripped:
            continue
        if match := _FAMILY.fullmatch(stripped):
            kind, digit = match.groups()
            bit = int(digit)
            if not 0 <= bit <= 31:
                raise SnapshotError(f"{page}:{lineno}: invalid intent bit for {kind}")
            continue
        event = _EVENT_ITEM.fullmatch(content)
        if event and bit is not None:
            _set_intent(events, event.group(1), bit, f"{page}:{lineno}")
            continue
        if event or bit is not None or _DECLARATION.match(stripped):
            raise SnapshotError(
                f"{page}:{lineno}: malformed intent block line {stripped!r}"
            )


def collect(root: Path) -> tuple[set[str], set[str], dict[str, int], dict[str, str]]:
    """Extract documented routes, events and normalized page bodies from a snapshot."""
    http: set[str] = set()
    discovered: set[str] = set()
    intents: dict[str, int] = {}
    pages: dict[str, str] = {}
    for path in sorted(root.rglob("*.md")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        text = _read(path)
        pages[rel] = _body(text)
        lines = text.splitlines()
        parent = Path(rel).parent.as_posix()
        if Path(rel).name == "index.md" and parent in (_API_DIR, _EVENT_DIR):
            continue
        routes = _api_routes(lines, rel) if parent == _API_DIR else set()
        if parent == _EVENT_DIR:
            _event_page(lines, rel, intents)
        if rel == _INTENT_PAGE:
            _intent_block(lines, rel, intents)
        if rel.startswith(("server-inter/", "openapi/")):
            routes |= _legacy_routes(lines)
        if rel.startswith(_LEGACY_EVENT_DIR):
            _legacy_events(lines, discovered)
        http |= routes
    discovered.update(intents)
    if not (http or discovered):
        raise SnapshotError(f"{root}: no recognizable API documentation")
    events = discovered - CONNECTION_EVENTS
    intents = {k: v for k, v in intents.items() if k in events}
    return http, events, intents, pages


def compare(snapshot: Path, previous: Path | None) -> dict:
    """Build the difference report between a snapshot, the SDK and an optional prior snapshot."""
    doc_http, doc_events, doc_intents, pages = collect(snapshot)
    sdk_http = {
        f"{endpoint.method} {endpoint.path}" for endpoint in HTTP_TARGETS.values()
    }
    sdk_excluded = {
        f"{endpoint.method} {endpoint.path}"
        for endpoint in HTTP_TARGETS.values()
        if endpoint.support == "excluded"
    }
    sdk_bits = {name: mask.bit_length() - 1 for name, mask in EVENT_INTENTS.items()}
    changes = sorted(
        (
            {"event": name, "sdk_bit": sdk_bits[name], "doc_bit": doc_intents[name]}
            for name in doc_intents.keys() & sdk_bits.keys()
            if doc_intents[name] != sdk_bits[name]
        ),
        key=lambda item: item["event"],
    )
    page_diff: dict[str, list[str]] = {}
    if previous is not None:
        _, _, _, old = collect(previous)
        page_diff = {
            "added": sorted(pages.keys() - old.keys()),
            "removed": sorted(old.keys() - pages.keys()),
            "changed": sorted(
                k for k in pages.keys() & old.keys() if pages[k] != old[k]
            ),
        }
    return {
        "new_http": sorted(doc_http - sdk_http),
        "undocumented_http": sorted(sdk_http - doc_http),
        "new_events": sorted(doc_events - sdk_bits.keys()),
        "undocumented_events": sorted(sdk_bits.keys() - doc_events),
        "intent_changes": changes,
        "excluded_http": sorted(doc_http & sdk_excluded),
        "pages": page_diff,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args(argv)
    for root in (args.snapshot, args.previous):
        if root is not None and not root.is_dir():
            print(f"error: {root}: not a directory", file=sys.stderr)
            return 2
    try:
        report = compare(args.snapshot, args.previous)
    except SnapshotError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
