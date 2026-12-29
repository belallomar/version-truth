"""Rule loading, Dart comment/string scrubbing, and lifecycle evaluation."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import ConfigError, GUIDE_BASE, SCHEMA_VERSION
from .versions import Version

_FLAGS = re.MULTILINE | re.DOTALL
_IGNORE_RE = re.compile(r"//\s*version-truth:\s*ignore\s+(.+?)\s*$")


@dataclass
class Rule:
    id: str
    kind: str  # "lifecycle" or "too_new"
    api: str
    guide: str
    title: str
    patterns: list[str]
    compiled: list[re.Pattern] = field(default_factory=list)
    fix: str = ""
    deprecated_in: Version | None = None
    removed_in: Version | None = None
    available_from: Version | None = None
    context: re.Pattern | None = None
    files: list[str] | None = None
    match: str = "code"

    @property
    def docs_url(self) -> str:
        return GUIDE_BASE + self.guide


def _require_str(raw: dict, key: str, rule_id: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"Rule {rule_id!r} is missing a non-empty {key!r}.")
    return value.strip()


def load_rules(path: Path) -> tuple[list[Rule], dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"Could not read rules {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ConfigError(f"Rules file {path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        raise ConfigError(f"Rules file {path} has an unsupported schema.")
    if data.get("framework") != "flutter":
        raise ConfigError(f"Rules file {path} is not for Flutter.")
    raw_rules = data.get("rules")
    if not isinstance(raw_rules, list) or not raw_rules:
        raise ConfigError(f"Rules file {path} has no rules.")

    rules: list[Rule] = []
    seen: set[str] = set()
    for raw in raw_rules:
        if not isinstance(raw, dict):
            raise ConfigError("Each rule must be an object.")
        rule_id = _require_str(raw, "id", "?")
        if rule_id in seen:
            raise ConfigError(f"Duplicate rule id: {rule_id!r}")
        seen.add(rule_id)
        kind = raw.get("kind", "lifecycle")
        if kind not in {"lifecycle", "too_new"}:
            raise ConfigError(f"Rule {rule_id!r} has unknown kind {kind!r}.")
        api = _require_str(raw, "api", rule_id)
        guide = _require_str(raw, "guide", rule_id)
        title = _require_str(raw, "title", rule_id)
        fix = _require_str(raw, "fix", rule_id)
        patterns = raw.get("patterns")
        if not isinstance(patterns, list) or not patterns or not all(isinstance(p, str) and p for p in patterns):
            raise ConfigError(f"Rule {rule_id!r} must have a non-empty list of regex patterns.")
        try:
            compiled = [re.compile(pattern, _FLAGS) for pattern in patterns]
            context = re.compile(raw["context"], _FLAGS) if raw.get("context") else None
        except re.error as exc:
            raise ConfigError(f"Rule {rule_id!r} has an invalid regex: {exc}") from exc

        deprecated_in = removed_in = available_from = None
        if kind == "lifecycle":
            try:
                deprecated_in = Version.parse(raw["deprecated_in"])
                removed_in = Version.parse(raw["removed_in"]) if raw.get("removed_in") else None
            except (KeyError, ValueError) as exc:
                raise ConfigError(f"Lifecycle rule {rule_id!r} needs deprecated_in (and valid removed_in): {exc}") from exc
            if removed_in is not None and removed_in < deprecated_in:
                raise ConfigError(f"Rule {rule_id!r} has removed_in older than deprecated_in.")
        else:
            try:
                available_from = Version.parse(raw["available_from"])
            except (KeyError, ValueError) as exc:
                raise ConfigError(f"too_new rule {rule_id!r} needs available_from: {exc}") from exc

        files = raw.get("files")
        if files is not None and (not isinstance(files, list) or not all(isinstance(f, str) for f in files)):
            raise ConfigError(f"Rule {rule_id!r} has an invalid files list.")
        rules.append(
            Rule(
                id=rule_id,
                kind=kind,
                api=api,
                guide=guide,
                title=title,
                patterns=patterns,
                compiled=compiled,
                fix=fix,
                deprecated_in=deprecated_in,
                removed_in=removed_in,
                available_from=available_from,
                context=context,
                files=files,
                match=raw.get("match", "code"),
            )
        )
    return rules, data


def evaluate_rule(rule: Rule, pinned: Version, target: Version) -> tuple[str, str] | None:
    """Return (severity, message) for a rule at pinned/target, or None."""
    if rule.kind == "too_new":
        assert rule.available_from is not None
        if pinned < rule.available_from:
            return (
                "unavailable",
                f"{rule.api} needs Flutter {rule.available_from} or newer, but the project is pinned to "
                f"{pinned}. Code copied from newer docs or examples will not compile.",
            )
        return None

    assert rule.deprecated_in is not None

    def state(version: Version) -> str:
        if rule.removed_in is not None and version >= rule.removed_in:
            return "removed"
        if version >= rule.deprecated_in:  # type: ignore[operator]
            return "deprecated"
        return "ok"

    at_pin = state(pinned)
    at_target = state(target)

    if at_pin == "removed":
        return (
            "error",
            f"{rule.api} was removed in Flutter {rule.removed_in}, but the project is pinned to {pinned}.",
        )
    if at_pin == "deprecated":
        if at_target == "removed":
            return (
                "upgrade-blocker",
                f"{rule.api} is deprecated since {rule.deprecated_in} and removed in {rule.removed_in}. "
                f"It still runs on the pinned {pinned}, but the upgrade to {target} will break this code.",
            )
        return (
            "deprecated",
            f"{rule.api} is deprecated since Flutter {rule.deprecated_in}; the project is pinned to {pinned}.",
        )
    # Still valid on the pinned version. Only report if the target makes it worse.
    if at_target == "removed":
        return (
            "upgrade-blocker",
            f"{rule.api} is still valid on the pinned {pinned}, but it is removed in {rule.removed_in}. "
            f"It blocks the planned upgrade to {target}.",
        )
    if at_target == "deprecated":
        return (
            "upgrade-impact",
            f"{rule.api} is valid on the pinned {pinned}, but deprecated since Flutter {rule.deprecated_in}. "
            f"It affects the planned upgrade to {target}.",
        )
    return None


def _scrub_dart(source: str) -> tuple[str, list[int]]:
    """Return (scrubbed source, start offsets of real // line comments)."""
    out = list(source)
    n = len(source)
    i = 0
    line_comments: list[int] = []

    def blank(index: int) -> None:
        if out[index] != "\n":
            out[index] = " "

    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""

        if ch == "/" and nxt == "/":
            line_comments.append(i)
            j = i
            while j < n and source[j] != "\n":
                blank(j)
                j += 1
            i = j
            continue

        if ch == "/" and nxt == "*":
            depth = 0
            j = i
            while j < n:
                if source[j] == "/" and j + 1 < n and source[j + 1] == "*":
                    blank(j)
                    blank(j + 1)
                    depth += 1
                    j += 2
                elif source[j] == "*" and j + 1 < n and source[j + 1] == "/":
                    blank(j)
                    blank(j + 1)
                    depth -= 1
                    j += 2
                    if depth == 0:
                        break
                else:
                    blank(j)
                    j += 1
            i = j
            continue

        prev_is_ident = i > 0 and (source[i - 1].isalnum() or source[i - 1] in "_$")
        raw_prefix = ch in "rR" and nxt in "'\"" and not prev_is_ident
        if raw_prefix or ch in "'\"":
            raw = raw_prefix
            if raw_prefix:
                blank(i)
                i += 1
            quote = source[i]
            triple = source.startswith(quote * 3, i)
            delimiter = quote * 3 if triple else quote
            for k in range(len(delimiter)):
                blank(i + k)
            i += len(delimiter)
            while i < n:
                if not raw and source[i] == "\\":
                    blank(i)
                    i += 1
                    if i < n:
                        blank(i)
                        i += 1
                    continue
                if source.startswith(delimiter, i):
                    for k in range(len(delimiter)):
                        blank(i + k)
                    i += len(delimiter)
                    break
                if not triple and source[i] == "\n":
                    # Recover from an unterminated single-line string.
                    i += 1
                    break
                blank(i)
                i += 1
            continue

        i += 1

    return "".join(out), line_comments


def scrub_dart(source: str) -> str:
    """Blank comments and string literals while preserving newlines and offsets.

    Dart nested block comments, line comments, raw strings, and triple-quoted
    strings are handled. String interpolation is blanked with the string, so an
    API call inside '${...}' is not scanned.
    """
    return _scrub_dart(source)[0]


def parse_ignore_markers(
    lines: list[str],
    scrubbed_lines: list[str],
    rule_ids: set[str],
) -> tuple[dict[int, set[str]], list[dict]]:
    """Parse '// version-truth: ignore <id>[,<id>] -- <reason>' markers.

    Returns ({target_line_number: rule_ids}, warnings). A marker at the end of a
    code line suppresses that line. A standalone marker comment suppresses the
    next line. Markers without a reason are reported as warnings and suppress
    nothing. Only real // comments count; marker-like text inside strings, block
    comments, or code is ignored.
    """
    del scrubbed_lines  # Kept in the signature for callers that already have it.
    markers: dict[int, set[str]] = {}
    warnings: list[dict] = []
    _scrubbed, comment_starts = _scrub_dart("\n".join(lines))
    comment_starts_set = set(comment_starts)
    offset = 0
    for line_no, line in enumerate(lines, start=1):
        line_offset = offset
        offset += len(line) + 1
        match = _IGNORE_RE.search(line)
        if not match:
            continue
        slash = line.rfind("//", 0, match.start() + 2)
        # The marker must sit inside a real // comment, not a string or block comment.
        if slash < 0 or not any(
            line_offset <= start <= line_offset + slash for start in comment_starts_set
        ):
            continue
        body = match.group(1).strip()
        if "--" not in body:
            warnings.append(
                {"line": line_no, "message": "Malformed ignore marker: add '-- <reason>' after the rule id(s)."}
            )
            continue
        ids_part, reason = body.split("--", 1)
        ids = [part for part in re.split(r"[,\s]+", ids_part.strip()) if part]
        if not ids or not reason.strip():
            warnings.append(
                {"line": line_no, "message": "Malformed ignore marker: rule id(s) and a reason are required."}
            )
            continue
        unknown = [rule_id for rule_id in ids if rule_id not in rule_ids]
        if unknown:
            warnings.append(
                {"line": line_no, "message": f"Ignore marker names unknown rule id(s): {', '.join(unknown)}."}
            )
        known = [rule_id for rule_id in ids if rule_id in rule_ids]
        if known:
            target_line = line_no + 1 if line[:slash].strip() == "" else line_no
            markers.setdefault(target_line, set()).update(known)
    return markers, warnings
