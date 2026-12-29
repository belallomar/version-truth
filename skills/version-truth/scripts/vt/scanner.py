"""Scan Dart source files for rule matches and evaluate them at pinned/target."""
from __future__ import annotations

import bisect
import fnmatch
import hashlib
import os
from pathlib import Path

from . import ConfigError, SEVERITY_RANK
from .rules import Rule, evaluate_rule, parse_ignore_markers, scrub_dart
from .versions import Version

EXCLUDED_DIRS = {
    ".git",
    ".dart_tool",
    ".fvm",
    ".gradle",
    ".idea",
    ".version-truth",
    ".vscode",
    "__pycache__",
    "build",
    "node_modules",
    "Pods",
    "vendor",
}
GENERATED_SUFFIXES = (".g.dart", ".freezed.dart", ".mocks.dart")


def _rel(root: Path, path: Path) -> str:
    return path.resolve().relative_to(root).as_posix()


def collect_dart_files(root: Path, selected: list[str] | None = None) -> tuple[list[Path], int]:
    """Return (dart files sorted, skipped generated file count).

    Generated files (*.g.dart, *.freezed.dart, *.mocks.dart) are skipped in a
    full scan because agents should not edit them by hand.
    """
    root = root.resolve()
    if not root.is_dir():
        raise ConfigError(f"Project root does not exist or is not a directory: {root}")
    if selected is not None:
        files: list[Path] = []
        for entry in selected:
            candidate = Path(entry)
            candidate = (candidate if candidate.is_absolute() else root / candidate).resolve()
            try:
                candidate.relative_to(root)
            except ValueError as exc:
                raise ConfigError(f"File is outside the project root: {entry}") from exc
            if not candidate.is_file():
                raise ConfigError(f"Dart file not found: {entry}")
            if candidate.suffix != ".dart":
                raise ConfigError(f"Not a Dart file: {entry}")
            files.append(candidate)
        return sorted(set(files)), 0

    files = []
    skipped_generated = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            name for name in dirnames if name not in EXCLUDED_DIRS and not name.startswith(".")
        )
        for filename in sorted(filenames):
            if not filename.endswith(".dart"):
                continue
            if filename.endswith(GENERATED_SUFFIXES):
                skipped_generated += 1
                continue
            files.append(Path(dirpath) / filename)
    return files, skipped_generated


def scan_project(
    root: Path,
    rules: list[Rule],
    pinned: Version,
    target: Version,
    selected_files: list[str] | None = None,
) -> dict:
    root = root.resolve()
    paths, skipped_generated = collect_dart_files(root, selected_files)
    rule_ids = {rule.id for rule in rules}
    findings: list[dict] = []
    suppressed = 0
    ignore_warnings: list[dict] = []
    read_warnings: list[dict] = []
    file_hashes: dict[str, str] = {}

    for path in paths:
        rel = _rel(root, path)
        raw = path.read_bytes()
        file_hashes[rel] = hashlib.sha256(raw).hexdigest()
        text = raw.decode("utf-8", errors="replace")
        if "\ufffd" in text:
            read_warnings.append({"file": rel, "message": "File is not valid UTF-8; invalid bytes were replaced."})
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        lines = text.split("\n")
        scrubbed = scrub_dart(text)
        scrubbed_lines = scrubbed.split("\n")

        markers, marker_warnings = parse_ignore_markers(lines, scrubbed_lines, rule_ids)
        for warning in marker_warnings:
            ignore_warnings.append({"file": rel, **warning})

        line_starts = [0]
        for index, char in enumerate(scrubbed):
            if char == "\n":
                line_starts.append(index + 1)

        for rule in rules:
            if rule.files and not any(fnmatch.fnmatch(rel, pattern) for pattern in rule.files):
                continue
            if rule.context is not None and not rule.context.search(scrubbed):
                continue
            evaluation = evaluate_rule(rule, pinned, target)
            if evaluation is None:
                continue
            severity, message = evaluation

            hits: list[tuple[int, int, int]] = []
            for pattern in rule.compiled:
                # Import paths live inside strings, so "directive" rules read the raw
                # text and skip matches whose keyword was in a comment or string.
                source = text if rule.match == "directive" else scrubbed
                for match in pattern.finditer(source):
                    keyword = match.start() + len(match[0]) - len(match[0].lstrip())
                    if rule.match == "directive" and scrubbed[keyword].isspace():
                        continue
                    line_no = bisect.bisect_right(line_starts, match.start())
                    column = match.start() - line_starts[line_no - 1] + 1
                    hits.append((line_no, column, match.start()))
            hits.sort()

            seen_lines: set[int] = set()
            for line_no, column, _start in hits:
                if line_no in seen_lines:
                    continue
                seen_lines.add(line_no)
                ignored = markers.get(line_no, set())
                if rule.id in ignored:
                    suppressed += 1
                    continue
                evidence = lines[line_no - 1].strip() if line_no - 1 < len(lines) else ""
                if len(evidence) > 240:
                    evidence = evidence[:237] + "..."
                findings.append(
                    {
                        "rule": rule.id,
                        "title": rule.title,
                        "api": rule.api,
                        "severity": severity,
                        "file": rel,
                        "line": line_no,
                        "column": column,
                        "evidence": evidence,
                        "message": message,
                        "fix": rule.fix,
                        "docs": rule.docs_url,
                        "guide": rule.guide,
                    }
                )

    findings.sort(key=lambda f: (SEVERITY_RANK.get(f["severity"], 99), f["file"], f["line"], f["rule"]))
    return {
        "findings": findings,
        "suppressed": suppressed,
        "ignore_warnings": ignore_warnings,
        "read_warnings": read_warnings,
        "file_hashes": file_hashes,
        "skipped_generated": skipped_generated,
        "files_scanned": len(paths),
    }
