"""Build plan/verify reports and render them as Markdown."""
from __future__ import annotations

import json
import subprocess
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from . import (
    BLOCKER_SEVERITIES,
    ConfigError,
    FRAMEWORK,
    SCHEMA_VERSION,
    TOOL_NAME,
    TOOL_VERSION,
    UnpinnedError,
    WARNING_SEVERITIES,
)
from .index import build_delta, index_guides, load_index
from .manifests import detect_pin
from .rules import load_rules
from .scanner import scan_project
from .versions import Version

SKILL_DIR = Path(__file__).resolve().parents[2]
DEFAULT_INDEX = SKILL_DIR / "data" / "flutter_breaking_changes.json"
DEFAULT_RULES = SKILL_DIR / "rules" / "flutter.json"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _resolve_target(
    target_arg: str | None, pinned: Version, latest: Version, default_to_pin: bool = True
) -> tuple[Version, str]:
    if target_arg is None:
        if default_to_pin:
            return pinned, "default (same as pin)"
        raise ConfigError("No target version available; pass --target.")
    if target_arg.strip().lower() == "latest":
        return latest, "latest indexed"
    return Version.parse(target_arg), "cli"


def _findings_by_severity(findings: list[dict]) -> tuple[list[dict], list[dict]]:
    blockers = [f for f in findings if f["severity"] in BLOCKER_SEVERITIES]
    warnings = [f for f in findings if f["severity"] in WARNING_SEVERITIES]
    return blockers, warnings


def _load_project_inputs(index_path: Path, rules_path: Path) -> tuple[dict, list, dict]:
    index = load_index(Path(index_path))
    rules, rules_meta = load_rules(Path(rules_path))
    return index, rules, rules_meta


def build_plan(
    root: Path | str,
    pinned_arg: str | None = None,
    target_arg: str | None = None,
    index_path: Path | str = DEFAULT_INDEX,
    rules_path: Path | str = DEFAULT_RULES,
    selected_files: list[str] | None = None,
) -> dict:
    root_path = Path(root).resolve()
    index, rules, rules_meta = _load_project_inputs(Path(index_path), Path(rules_path))
    pin = detect_pin(root_path, pinned_arg)
    if not pin["version"]:
        raise UnpinnedError(pin)
    pinned = Version.parse(pin["version"])
    latest = Version.parse(index["latest_stable"])
    target, target_source = _resolve_target(target_arg, pinned, latest)
    if target < pinned:
        raise ConfigError(f"Target {target} is older than pinned Flutter {pinned}.")

    warnings = list(pin["warnings"])
    known = index_guides(index)
    for rule in rules:
        if rule.guide not in known:
            warnings.append(
                f"Rule {rule.id!r} points to guide {rule.guide!r}, which is not in the bundled index. "
                "Run `sync` or update the rule."
            )

    scanned = scan_project(root_path, rules, pinned, target, selected_files)
    blockers, warning_findings = _findings_by_severity(scanned["findings"])
    delta = build_delta(index, pinned, target)
    severity_counts = Counter(f["severity"] for f in scanned["findings"])
    notes: list[str] = []
    if scanned["skipped_generated"]:
        notes.append(f"Skipped {scanned['skipped_generated']} generated Dart file(s).")

    return {
        "schema_version": SCHEMA_VERSION,
        "tool": TOOL_NAME,
        "tool_version": TOOL_VERSION,
        "kind": "plan",
        "generated_at": _now(),
        "framework": FRAMEWORK,
        "root": str(root_path),
        "mode": "upgrade" if target > pinned else "current",
        "pinned": pin,
        "target": {"version": str(target), "source": target_source, "requires_upgrade": target > pinned},
        "latest_indexed": str(latest),
        "index": {"source_url": index.get("source_url"), "fetched_at": index.get("fetched_at")},
        "rules_version": rules_meta.get("version"),
        "delta": delta,
        "findings": scanned["findings"],
        "files": scanned["file_hashes"],
        "summary": {
            "files_scanned": scanned["files_scanned"],
            "skipped_generated": scanned["skipped_generated"],
            "total": len(scanned["findings"]),
            "blockers": len(blockers),
            "warnings": len(warning_findings),
            "suppressed": scanned["suppressed"],
            "by_severity": dict(sorted(severity_counts.items())),
        },
        "warnings": warnings,
        "notes": notes,
        "ignore_warnings": scanned["ignore_warnings"],
        "read_warnings": scanned["read_warnings"],
    }


def _tail(text: str, max_lines: int = 15, max_chars: int = 3000) -> str:
    lines = text.rstrip().splitlines()
    tail = "\n".join(lines[-max_lines:])
    if len(tail) > max_chars:
        tail = "..." + tail[-max_chars:]
    return tail


def run_check(command: str, root: Path, timeout: int = 300) -> dict:
    started = time.monotonic()
    try:
        proc = subprocess.run(
            command,
            cwd=str(root),
            shell=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        output = (proc.stdout or "") + (proc.stderr or "")
        code: int | None = proc.returncode
        ok = code == 0
    except subprocess.TimeoutExpired as exc:
        output = ""
        for stream in (exc.stdout, exc.stderr):
            if isinstance(stream, bytes):
                output += stream.decode("utf-8", errors="replace")
            elif isinstance(stream, str):
                output += stream
        output += f"\n[timed out after {timeout}s]"
        code = None
        ok = False
    except OSError as exc:
        output = f"[could not run command: {exc}]"
        code = None
        ok = False
    return {
        "command": command,
        "exit_code": code,
        "ok": ok,
        "duration_ms": int((time.monotonic() - started) * 1000),
        "output_tail": _tail(output),
    }


def _normalize_selected(root: Path, explicit_files: list[str] | None) -> list[str] | None:
    if explicit_files is None:
        return None
    normalized: list[str] = []
    for entry in explicit_files:
        candidate = Path(entry)
        candidate = (candidate if candidate.is_absolute() else root / candidate).resolve()
        try:
            rel = candidate.relative_to(root).as_posix()
        except ValueError as exc:
            raise ConfigError(f"File is outside the project root: {entry}") from exc
        normalized.append(rel)
    return sorted(set(normalized))


def _load_before(before_path: Path | str) -> dict:
    path = Path(before_path)
    try:
        before = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"Could not read baseline {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ConfigError(f"Baseline {path} is not valid JSON. Create it with `plan --json --out <file>`.") from exc
    if not isinstance(before, dict) or before.get("tool") != TOOL_NAME or before.get("kind") != "plan":
        raise ConfigError(f"Baseline {path} is not a version-truth plan report.")
    try:
        Version.parse(before["pinned"]["version"])
        Version.parse(before["target"]["version"])
        if not isinstance(before.get("findings"), list) or not isinstance(before.get("files"), dict):
            raise TypeError("findings/files missing")
    except (KeyError, TypeError, ValueError) as exc:
        raise ConfigError(f"Baseline {path} is missing required plan fields: {exc}") from exc
    return before


def build_verify(
    root: Path | str,
    before_path: Path | str | None = None,
    pinned_arg: str | None = None,
    target_arg: str | None = None,
    checks: list[str] | None = None,
    strict: bool = False,
    index_path: Path | str = DEFAULT_INDEX,
    rules_path: Path | str = DEFAULT_RULES,
    explicit_files: list[str] | None = None,
) -> dict:
    root_path = Path(root).resolve()
    index, rules, _rules_meta = _load_project_inputs(Path(index_path), Path(rules_path))
    pin = detect_pin(root_path, pinned_arg)
    if not pin["version"]:
        raise UnpinnedError(pin)
    pinned = Version.parse(pin["version"])
    latest = Version.parse(index["latest_stable"])
    before = _load_before(before_path) if before_path else None
    verify_warnings: list[str] = []

    if before is not None:
        baseline_pinned = Version.parse(before["pinned"]["version"])
        baseline_target = Version.parse(before["target"]["version"])
        if target_arg is None:
            target = baseline_target
            target_source = "baseline"
        else:
            target, target_source = _resolve_target(target_arg, pinned, latest, default_to_pin=False)
        if target < pinned:
            raise ConfigError(
                f"Target {target} is older than the current pin {pinned}. Pass a newer --target."
            )
        if pinned != baseline_pinned:
            verify_warnings.append(
                f"Pinned version changed since baseline: {baseline_pinned} -> {pinned}."
            )
    else:
        target, target_source = _resolve_target(target_arg, pinned, latest)

    scanned = scan_project(root_path, rules, pinned, target)
    current_blockers, current_warnings = _findings_by_severity(scanned["findings"])
    current_hashes: dict[str, str] = scanned["file_hashes"]
    selected = _normalize_selected(root_path, explicit_files)

    if before is None:
        changed_files = selected if selected is not None else sorted(current_hashes)
        unresolved_blockers = list(current_blockers)
        new_blockers: list[dict] = []
        out_of_scope_blockers: list[dict] = []
        unresolved_warnings: list[dict] = []
        new_warnings = list(current_warnings)
        out_of_scope_warnings: list[dict] = []
        resolved_blockers = 0
    else:
        before_hashes: dict[str, str] = before["files"]
        if selected is not None:
            changed_files = selected
        else:
            changed_files = sorted(
                name
                for name in set(before_hashes) | set(current_hashes)
                if before_hashes.get(name) != current_hashes.get(name)
            )
        changed_set = set(changed_files)
        baseline_findings = before["findings"]
        baseline_blockers = [f for f in baseline_findings if f.get("severity") in BLOCKER_SEVERITIES]
        baseline_warnings = [f for f in baseline_findings if f.get("severity") in WARNING_SEVERITIES]
        baseline_blocker_keys = {(f["rule"], f["file"]) for f in baseline_blockers}
        baseline_warning_keys = {(f["rule"], f["file"]) for f in baseline_warnings}

        # Every baseline blocker that still exists is unresolved, whether or not
        # its file was touched. "We did not edit that file" is not a fix.
        unresolved_blockers = [
            f
            for f in current_blockers
            if (f["rule"], f["file"]) in baseline_blocker_keys
        ]
        unresolved_ids = {id(f) for f in unresolved_blockers}
        new_blockers = [f for f in current_blockers if id(f) not in unresolved_ids]
        out_of_scope_blockers: list[dict] = []

        # Warnings only gate verification (with --strict) when they are in a
        # changed file: pre-existing baseline warnings or new warnings there.
        unresolved_warnings = [
            f
            for f in current_warnings
            if f["file"] in changed_set and (f["rule"], f["file"]) in baseline_warning_keys
        ]
        unresolved_warn_ids = {id(f) for f in unresolved_warnings}
        new_warnings = [
            f
            for f in current_warnings
            if f["file"] in changed_set
            and id(f) not in unresolved_warn_ids
            and (f["rule"], f["file"]) not in baseline_warning_keys
        ]
        new_warn_ids = {id(f) for f in new_warnings}
        out_of_scope_warnings = [
            f for f in current_warnings if id(f) not in unresolved_warn_ids and id(f) not in new_warn_ids
        ]

        current_blocker_keys = {(f["rule"], f["file"]) for f in current_blockers}
        resolved_blocker_keys = baseline_blocker_keys - current_blocker_keys
        resolved_blockers = sum(1 for f in baseline_blockers if (f["rule"], f["file"]) in resolved_blocker_keys)

    check_results = [run_check(command, root_path) for command in (checks or [])]
    failing_checks = [check for check in check_results if not check["ok"]]
    reasons: list[str] = []
    if unresolved_blockers:
        reasons.append(f"{len(unresolved_blockers)} baseline blocker(s) remain unresolved.")
    if new_blockers:
        reasons.append(f"{len(new_blockers)} new blocker(s) were introduced.")
    if strict and (unresolved_warnings or new_warnings):
        reasons.append(
            f"Strict mode: {len(unresolved_warnings) + len(new_warnings)} warning(s) remain or were introduced in changed files."
        )
    for check in failing_checks:
        code = "timeout" if check["exit_code"] is None else f"exit {check['exit_code']}"
        reasons.append(f"Check failed ({code}): {check['command']}")
    passed = not reasons

    return {
        "schema_version": SCHEMA_VERSION,
        "tool": TOOL_NAME,
        "tool_version": TOOL_VERSION,
        "kind": "verify",
        "generated_at": _now(),
        "framework": FRAMEWORK,
        "root": str(root_path),
        "passed": passed,
        "strict": strict,
        "pinned": pin,
        "target": {"version": str(target), "source": target_source},
        "latest_indexed": str(latest),
        "baseline": {
            "path": str(Path(before_path)) if before_path else None,
            "pinned": before["pinned"]["version"] if before else None,
            "target": before["target"]["version"] if before else None,
        },
        "changed_files": changed_files,
        "unresolved_blockers": unresolved_blockers,
        "new_blockers": new_blockers,
        "out_of_scope_blockers": out_of_scope_blockers,
        "unresolved_warnings": unresolved_warnings,
        "new_warnings": new_warnings,
        "out_of_scope_warnings": out_of_scope_warnings,
        "checks": check_results,
        "reasons": reasons,
        "verify_warnings": verify_warnings,
        "ignore_warnings": scanned["ignore_warnings"],
        "summary": {
            "files_scanned": scanned["files_scanned"],
            "suppressed": scanned["suppressed"],
            "current_blockers": len(current_blockers),
            "current_warnings": len(current_warnings),
            "unresolved_blockers": len(unresolved_blockers),
            "new_blockers": len(new_blockers),
            "out_of_scope_blockers": len(out_of_scope_blockers),
            "unresolved_warnings": len(unresolved_warnings),
            "new_warnings": len(new_warnings),
            "out_of_scope_warnings": len(out_of_scope_warnings),
            "resolved_blockers": resolved_blockers,
            "checks_passed": len(check_results) - len(failing_checks),
            "checks_failed": len(failing_checks),
        },
    }


def _format_finding(finding: dict) -> list[str]:
    lines = [
        f"- [{finding['severity']}] `{finding['file']}:{finding['line']}` - {finding['title']}",
        f"  {finding['message']}",
        f"  Fix: {finding['fix']}",
        f"  Docs: {finding['docs']}",
    ]
    evidence = finding.get("evidence", "")
    if evidence:
        lines.append(f"  Code: {evidence}")
    return lines


def _format_checks(checks: list[dict]) -> list[str]:
    lines: list[str] = []
    for check in checks:
        label = "PASS" if check["ok"] else "FAIL"
        code = "timeout" if check["exit_code"] is None else f"exit {check['exit_code']}"
        lines.append(f"- {label} `{check['command']}` ({code}, {check['duration_ms']} ms)")
        tail = check.get("output_tail", "")
        if tail:
            for row in tail.splitlines():
                lines.append(f"    {row}")
    return lines


def render_plan_md(report: dict) -> str:
    pin = report["pinned"]
    target = report["target"]
    summary = report["summary"]
    lines: list[str] = [
        "# version-truth plan",
        "",
        f"Pinned: Flutter {pin['version']} ({pin['kind']}, {pin['source']}: {pin['evidence']})",
        f"Target: Flutter {target['version']} ({target['source']}) | latest indexed: {report['latest_indexed']}",
        f"Files scanned: {summary['files_scanned']} | generated skipped: {summary['skipped_generated']}",
    ]
    if report.get("rules_version"):
        lines.append(f"Rules: {report['rules_version']} | index fetched: {report['index'].get('fetched_at')}")
    blockers = [f for f in report["findings"] if f["severity"] in BLOCKER_SEVERITIES]
    warnings = [f for f in report["findings"] if f["severity"] in WARNING_SEVERITIES]
    lines += [
        "",
        "## Summary",
        f"- Blockers: {summary['blockers']} ({', '.join(f'{k}={v}' for k, v in summary['by_severity'].items() if k in BLOCKER_SEVERITIES) or 'none'})",
        f"- Warnings: {summary['warnings']} ({', '.join(f'{k}={v}' for k, v in summary['by_severity'].items() if k in WARNING_SEVERITIES) or 'none'})",
        f"- Suppressed by valid ignore markers: {summary['suppressed']}",
    ]
    lines.append("")
    lines.append(f"## Blockers ({len(blockers)})")
    if blockers:
        for finding in blockers:
            lines.extend(_format_finding(finding))
    else:
        lines.append("None for these versions.")
    lines += ["", f"## Warnings ({len(warnings)})"]
    if warnings:
        for finding in warnings:
            lines.extend(_format_finding(finding))
    else:
        lines.append("None for these versions.")

    delta = report["delta"]
    if report["mode"] == "upgrade":
        lines += [
            "",
            f"## Delta: {delta['from']} -> {delta['to']} ({delta['release_count']} releases, {delta['change_count']} guides)",
        ]
        for release in delta["releases"]:
            lines.append(f"### Flutter {release['version']} ({len(release['changes'])})")
            for change in release["changes"]:
                lines.append(f"- [{change['title']}]({change['url']})")
    else:
        lines += [
            "",
            "## Delta",
            "No upgrade planned: target equals the pin. Pass `--target latest` to plan an upgrade.",
        ]

    notes = list(report.get("warnings", [])) + list(report.get("notes", []))
    if report.get("ignore_warnings"):
        notes.extend(
            f"{item['file']}:{item['line']}: {item['message']}" for item in report["ignore_warnings"]
        )
    if report.get("read_warnings"):
        notes.extend(f"{item['file']}: {item['message']}" for item in report["read_warnings"])
    if notes:
        lines += ["", "## Notes"] + [f"- {note}" for note in notes]
    return "\n".join(lines) + "\n"


def render_verify_md(report: dict) -> str:
    summary = report["summary"]
    lines: list[str] = [
        "# version-truth verify",
        "",
        f"Result: {'PASSED' if report['passed'] else 'FAILED'}",
        f"Pinned: Flutter {report['pinned']['version']} ({report['pinned']['source']}) | Target: Flutter {report['target']['version']} ({report['target']['source']})",
    ]
    baseline = report["baseline"]
    if baseline.get("path"):
        lines.append(f"Baseline: {baseline['path']} ({baseline['pinned']} -> {baseline['target']})")
    else:
        lines.append("Baseline: none (whole-repo verification)")
    lines.append(
        f"Changed files ({len(report['changed_files'])}): "
        + (", ".join(f"`{name}`" for name in report["changed_files"]) or "none")
    )

    if report["reasons"]:
        lines += ["", "## Why"] + [f"- {reason}" for reason in report["reasons"]]

    lines += ["", f"## Unresolved baseline blockers ({len(report['unresolved_blockers'])})"]
    if report["unresolved_blockers"]:
        for finding in report["unresolved_blockers"]:
            lines.extend(_format_finding(finding))
    else:
        lines.append("None.")
    lines += ["", f"## New blockers ({len(report['new_blockers'])})"]
    if report["new_blockers"]:
        for finding in report["new_blockers"]:
            lines.extend(_format_finding(finding))
    else:
        lines.append("None.")
    if report["out_of_scope_blockers"]:
        lines += [
            "",
            f"## Pre-existing blockers outside changed files ({len(report['out_of_scope_blockers'])})",
            "Not blocking this verification, but still open:",
        ]
        for finding in report["out_of_scope_blockers"]:
            lines.append(f"- [{finding['severity']}] `{finding['file']}:{finding['line']}` - {finding['title']}")

    warn_total = len(report["unresolved_warnings"]) + len(report["new_warnings"])
    lines += ["", f"## Warnings in changed files ({warn_total}; non-blocking unless --strict)"]
    for finding in report["unresolved_warnings"]:
        lines.extend(_format_finding(finding))
    for finding in report["new_warnings"]:
        lines.extend(_format_finding(finding))
    if not warn_total:
        lines.append("None.")
    if report["out_of_scope_warnings"]:
        lines.append(f"- Plus {len(report['out_of_scope_warnings'])} pre-existing warning(s) outside changed files.")

    if report["checks"]:
        lines += ["", "## Checks"] + _format_checks(report["checks"])
    notes = list(report.get("verify_warnings", []))
    if report.get("ignore_warnings"):
        notes.extend(f"{item['file']}:{item['line']}: {item['message']}" for item in report["ignore_warnings"])
    if notes:
        lines += ["", "## Notes"] + [f"- {note}" for note in notes]
    return "\n".join(lines) + "\n"
