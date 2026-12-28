"""Command-line interface for version-truth."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import ConfigError, INDEX_URL, TOOL_NAME, TOOL_VERSION, UnpinnedError, VersionError
from .index import save_index, sync_index
from .reports import (
    DEFAULT_INDEX,
    DEFAULT_RULES,
    build_plan,
    build_verify,
    render_plan_md,
    render_verify_md,
)


def _emit(data: dict, markdown: str, *, as_json: bool, out: str | None) -> None:
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n" if as_json else markdown
    if out:
        path = Path(out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    sys.stdout.write(text)


def _cmd_plan(args: argparse.Namespace) -> int:
    report = build_plan(args.root, args.pinned, args.target, DEFAULT_INDEX, DEFAULT_RULES)
    _emit(report, render_plan_md(report), as_json=args.json, out=args.out)
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    report = build_verify(
        args.root,
        before_path=args.before,
        pinned_arg=args.pinned,
        target_arg=args.target,
        checks=args.check,
        strict=args.strict,
        index_path=DEFAULT_INDEX,
        rules_path=DEFAULT_RULES,
        explicit_files=args.files,
    )
    _emit(report, render_verify_md(report), as_json=args.json, out=args.out)
    return 0 if report["passed"] else 1


def _cmd_sync(args: argparse.Namespace) -> int:
    data = sync_index(args.url)
    out = Path(args.out) if args.out else DEFAULT_INDEX
    save_index(data, out)
    changes = sum(len(release["changes"]) for release in data["releases"])
    print(
        f"Synced {len(data['releases'])} Flutter releases ({changes} guides); "
        f"latest stable {data['latest_stable']} -> {out}"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=TOOL_NAME,
        description="Version-aware guardrails for coding agents in Flutter repositories.",
    )
    parser.add_argument("--version", action="version", version=f"{TOOL_NAME} {TOOL_VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    plan = sub.add_parser("plan", help="detect pins, narrow the changelog delta, and scan for affected code")
    plan.add_argument("--root", default=".", help="project root (default: current directory)")
    plan.add_argument("--pinned", help="override the detected Flutter version")
    plan.add_argument("--target", help="target Flutter version, or 'latest' (default: same as pinned)")
    plan.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    plan.add_argument("--out", help="also write the output to this file")
    plan.set_defaults(func=_cmd_plan)

    verify = sub.add_parser("verify", help="re-scan after edits and optionally run checks")
    verify.add_argument("--root", default=".", help="project root (default: current directory)")
    verify.add_argument("--pinned", help="override the detected Flutter version")
    verify.add_argument("--target", help="target Flutter version, or 'latest' (default: baseline target or pin)")
    verify.add_argument("--before", help="baseline JSON created by `plan --json --out`")
    verify.add_argument("--check", action="append", default=[], help="command to run and record; repeatable")
    verify.add_argument("--strict", action="store_true", help="treat warnings in changed files as failures")
    verify.add_argument("--files", nargs="+", help="explicit changed files (relative to --root)")
    verify.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    verify.add_argument("--out", help="also write the output to this file")
    verify.set_defaults(func=_cmd_verify)

    sync = sub.add_parser("sync", help="refresh the bundled Flutter breaking-change index")
    sync.add_argument("--url", default=INDEX_URL, help="index URL (must be Markdown in the official format)")
    sync.add_argument("--out", help="output JSON path (default: bundled data file)")
    sync.set_defaults(func=_cmd_sync)
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except UnpinnedError:
        print(
            f"{TOOL_NAME}: no usable Flutter version pin found in {args.root}.\n"
            "Add .fvmrc (for example {\"flutter\": \"3.29.0\"}) or pass --pinned 3.29.0.",
            file=sys.stderr,
        )
        return 3
    except (ConfigError, VersionError) as exc:
        print(f"{TOOL_NAME}: error: {exc}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 0
    except OSError as exc:
        print(f"{TOOL_NAME}: error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
