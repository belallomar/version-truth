"""Read, refresh, and query the official Flutter breaking-change index."""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from . import ConfigError, GUIDE_BASE, INDEX_URL, SCHEMA_VERSION, USER_AGENT
from .versions import Version

_SECTION_RE = re.compile(r"^### Released in Flutter\s+(.+?)\s*$")
_REF_DEF_RE = re.compile(r"^\[([^\]]+)\]:\s*(\S+)\s*$")
_BULLET_RE = re.compile(r"^\s*[*-]\s+(.*)$")
_INLINE_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_REF_LINK_RE = re.compile(r"\[([^\]]+)\]\[([^\]]*)\]")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _norm_label(label: str) -> str:
    return re.sub(r"\s+", " ", label.strip()).casefold()


def _absolute_url(url: str) -> str:
    if url.startswith("http://") or url.startswith("https://"):
        return url
    if url.startswith("/"):
        return "https://docs.flutter.dev" + url
    return GUIDE_BASE + url.lstrip("./")


def _guide_slug(url: str) -> str | None:
    marker = "/release/breaking-changes/"
    if marker not in url:
        return None
    slug = url.split(marker, 1)[1].split("#", 1)[0].split("?", 1)[0].strip("/")
    return slug or None


def parse_breaking_changes_markdown(
    text: str,
    *,
    source_url: str = INDEX_URL,
    fetched_at: str | None = None,
) -> dict:
    """Parse docs.flutter.dev/release/breaking-changes.md into releases.

    Only sections headed "Released in Flutter X" are included. The unreleased
    section and reverted-change notes are skipped.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    refs: dict[str, str] = {}
    for match in re.finditer(r"^\[([^\]]+)\]:\s*(\S+)\s*$", text, re.MULTILINE):
        refs.setdefault(_norm_label(match.group(1)), match.group(2))

    lines = text.splitlines()
    releases: list[dict] = []
    i = 0
    while i < len(lines):
        heading = _SECTION_RE.match(lines[i])
        if not heading:
            i += 1
            continue
        version = Version.try_parse(heading.group(1).strip())
        i += 1
        section: list[str] = []
        while i < len(lines) and not lines[i].startswith("### "):
            section.append(lines[i])
            i += 1
        if version is None:
            continue

        changes: list[dict] = []
        block: list[str] = []

        def flush() -> None:
            nonlocal block
            if not block:
                return
            raw = " ".join(part.strip() for part in block).strip()
            block = []
            bullet = _BULLET_RE.match(raw)
            if not bullet:
                return
            item = bullet.group(1).strip()
            title = ""
            url = None
            inline = _INLINE_LINK_RE.search(item)
            ref = _REF_LINK_RE.search(item)
            if ref:
                label = ref.group(2) or ref.group(1)
                url = refs.get(_norm_label(label))
                title = ref.group(1)
            elif inline:
                title = inline.group(1)
                url = inline.group(2)
            if not url:
                return
            url = _absolute_url(url)
            change = {
                "title": re.sub(r"\s+", " ", title.replace("`", "")).strip(),
                "url": url,
                "guide": _guide_slug(url),
            }
            if change not in changes:
                changes.append(change)

        for line in section + [""]:
            stripped = line.strip()
            if stripped == "":
                flush()
                continue
            if _REF_DEF_RE.match(stripped) or stripped.startswith("<"):
                flush()
                continue
            if _BULLET_RE.match(line):
                flush()
                block = [line]
            elif block:
                block.append(line)
            # Free prose before the first bullet is ignored.
        flush()
        if changes:
            releases.append({"version": str(version), "changes": changes})

    # If the same release appears twice, keep the first section order but merge.
    merged: dict[str, dict] = {}
    for release in releases:
        existing = merged.setdefault(release["version"], {"version": release["version"], "changes": []})
        for change in release["changes"]:
            if change not in existing["changes"]:
                existing["changes"].append(change)
    ordered = sorted(merged.values(), key=lambda item: Version.parse(item["version"]))
    if not ordered:
        raise ConfigError("No 'Released in Flutter' sections found in the breaking-change index.")

    return {
        "schema_version": SCHEMA_VERSION,
        "framework": "flutter",
        "source_url": source_url,
        "source_title": "Breaking changes and migration guides",
        "license": "Flutter documentation is CC BY 4.0 (https://docs.flutter.dev/license)",
        "fetched_at": fetched_at or _now(),
        "latest_stable": ordered[-1]["version"],
        "releases": ordered,
    }


def sync_index(url: str = INDEX_URL, timeout: int = 25) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/markdown,text/plain,*/*"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed docs URL or explicit --url
            raw = response.read(5_000_000)
            charset = response.headers.get_content_charset() or "utf-8"
            text = raw.decode(charset, errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ConfigError(f"Could not fetch {url}: {exc}") from exc
    return parse_breaking_changes_markdown(text, source_url=url)


def save_index(data: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def load_index(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"Could not read index {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ConfigError(f"Index {path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        raise ConfigError(f"Index {path} has an unsupported schema.")
    if data.get("framework") != "flutter":
        raise ConfigError(f"Index {path} is not a Flutter index.")
    try:
        Version.parse(data["latest_stable"])
        for release in data["releases"]:
            Version.parse(release["version"])
            for change in release["changes"]:
                if not change.get("title") or not change.get("url"):
                    raise ValueError("change is missing title or url")
    except (KeyError, TypeError, ValueError) as exc:
        raise ConfigError(f"Index {path} is malformed: {exc}") from exc
    return data


def index_guides(index: dict) -> set[str]:
    guides: set[str] = set()
    for release in index.get("releases", []):
        for change in release.get("changes", []):
            if change.get("guide"):
                guides.add(change["guide"])
    return guides


def build_delta(index: dict, pinned: Version, target: Version) -> dict:
    releases = []
    for release in index.get("releases", []):
        version = Version.parse(release["version"])
        if pinned < version <= target:
            releases.append(release)
    return {
        "from": str(pinned),
        "to": str(target),
        "release_count": len(releases),
        "change_count": sum(len(release["changes"]) for release in releases),
        "releases": releases,
    }
