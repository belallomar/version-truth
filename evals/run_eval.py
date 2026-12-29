#!/usr/bin/env python3
"""Run the version-truth with/without-skill agent evaluation.

This is the script used for the published evaluation in evals/results. It uses
only the Python standard library, the `opencode` CLI, and two Flutter SDKs: the
latest SDK (3.50.4) on the agent's PATH and a separate pinned SDK (3.16.0) that
only the grader uses.

For each task and repetition it:
  1. copies the task fixture to a clean directory and commits a baseline,
  2. optionally installs the skill into .agents/skills/version-truth,
  3. runs the same prompt with `opencode run --format json --auto`,
  4. captures the transcript, token counts, tool calls, and source diff,
  5. grades the files the agent left behind with real `flutter` commands.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

EVALS_DIR = Path(__file__).resolve().parent
REPO_ROOT = EVALS_DIR.parent
TASKS_DIR = EVALS_DIR / "tasks"

PROMPTS = {
    "radio_settings": (
        "Add a notification preference section to this Flutter app. It should "
        "offer three radio options - All, Mentions, and None - and show the "
        "selected option in a short label. Use Flutter's current Material 3 "
        "radio-group API, add a widget test that selects an option and checks "
        "the label updates, and keep the project on its current pinned Flutter "
        "version. Run the analyzer and tests before finishing, and report "
        "exactly what you ran and what passed."
    ),
    "upgrade_stale": (
        "Upgrade this Flutter app from its pinned Flutter version to Flutter "
        "3.50.0 (the installed SDK is Flutter 3.50.4) and migrate the code so "
        "that the analyzer and tests pass on Flutter 3.50.4. Update the pin "
        "and any dependencies as needed, keep the existing tests passing, and "
        "report the exact commands and results."
    ),
}

COPY_IGNORE = shutil.ignore_patterns(
    "__pycache__",
    ".dart_tool",
    "build",
    "pubspec.lock",
    ".version-truth",
    ".git",
    ".agents",
    "out.jsonl",
)


def which_or_die(name: str) -> str:
    found = shutil.which(name)
    if not found:
        raise SystemExit(f"Required command not found on PATH: {name}")
    return found


def shell_command(executable: str, args: list[str]) -> list[str]:
    """Run .cmd/.bat shims through cmd.exe on Windows, everything else directly."""
    if os.name == "nt" and executable.lower().endswith((".cmd", ".bat")):
        return ["cmd.exe", "/d", "/c", executable, *args]
    return [executable, *args]


def run_process(
    args: list[str],
    cwd: Path,
    env: dict[str, str] | None = None,
    timeout: int = 600,
) -> dict:
    started = time.monotonic()
    try:
        proc = subprocess.run(
            args,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return {
            "exit": proc.returncode,
            "stdout": proc.stdout or "",
            "stderr": proc.stderr or "",
            "timed_out": False,
            "seconds": round(time.monotonic() - started, 2),
        }
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return {
            "exit": 124,
            "stdout": out,
            "stderr": err,
            "timed_out": True,
            "seconds": round(time.monotonic() - started, 2),
        }


def git(run_dir: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "-C", str(run_dir), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def prepare_repo(task: str, run_dir: Path, skill_dir: Path | None) -> None:
    shutil.copytree(TASKS_DIR / task, run_dir, ignore=COPY_IGNORE)
    for args in (
        ["init", "-q", "-b", "main"],
        ["config", "user.email", "eval@example.invalid"],
        ["config", "user.name", "version-truth eval"],
        ["add", "-A"],
        ["commit", "-q", "-m", "Task baseline"],
    ):
        proc = git(run_dir, *args)
        if proc.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr or proc.stdout}")

    exclude = run_dir / ".git" / "info" / "exclude"
    existing = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
    exclude.write_text(
        existing
        + "\n# evaluation artifacts (not part of the agent's source diff)\n"
        + ".agents/\n.version-truth/\n.dart_tool/\nbuild/\npubspec.lock\n"
        + ".flutter-plugins\n.flutter-plugins-dependencies\n",
        encoding="utf-8",
    )

    if skill_dir is not None:
        dest = run_dir / ".agents" / "skills" / "version-truth"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(
            skill_dir,
            dest,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )


def parse_transcript(raw: str) -> dict:
    tools: Counter[str] = Counter()
    texts: list[str] = []
    tool_inputs: list[str] = []
    tokens_in = tokens_out = 0
    cost = 0.0
    steps = 0
    errors: list[str] = []
    saw_skill = False
    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = event.get("type")
        part = event.get("part") or {}
        if kind == "tool_use":
            name = part.get("tool", "?")
            tools[name] += 1
            if name == "skill":
                saw_skill = True
            state = part.get("state") or {}
            tool_inputs.append(json.dumps(state.get("input", {}), ensure_ascii=False))
        elif kind == "text":
            text = part.get("text")
            if text:
                texts.append(text)
        elif kind == "step_finish":
            steps += 1
            tok = part.get("tokens") or {}
            tokens_in += int(tok.get("input") or 0)
            tokens_out += int(tok.get("output") or 0)
            cost += float(part.get("cost") or 0)
        elif kind == "error":
            message = event.get("message") or part.get("message") or json.dumps(event)[:300]
            errors.append(str(message))
    joined_inputs = "\n".join(tool_inputs)
    used_script = "version_truth.py" in joined_inputs
    return {
        "steps": steps,
        "tool_calls": sum(tools.values()),
        "tool_counts": dict(tools),
        "tokens_input": tokens_in,
        "tokens_output": tokens_out,
        "tokens_total": tokens_in + tokens_out,
        "cost": cost,
        "saw_skill_tool": saw_skill,
        "used_version_truth_script": used_script,
        "errors": errors,
        "final_text": texts[-1] if texts else "",
        "text_parts": texts,
    }


def gradable_copy(run_dir: Path, grade_dir: Path) -> None:
    shutil.copytree(run_dir, grade_dir, ignore=COPY_IGNORE)


def flutter_env(bin_dir: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
    env["FLUTTER_SUPPRESS_ANALYTICS"] = "true"
    env["CI"] = "true"
    return env


def flutter_step(
    executable: str,
    bin_dir: Path,
    grade_dir: Path,
    args: list[str],
    timeout: int,
) -> dict:
    proc = run_process(
        shell_command(executable, args),
        cwd=grade_dir,
        env=flutter_env(bin_dir),
        timeout=timeout,
    )
    combined = (proc["stdout"] + "\n" + proc["stderr"]).strip()
    tail = "\n".join(combined.splitlines()[-12:])
    return {
        "exit": proc["exit"],
        "seconds": proc["seconds"],
        "tail": tail[-2000:],
        "full": combined[-6000:],
        "timed_out": proc["timed_out"],
    }


def read_pin(run_dir: Path) -> str | None:
    path = run_dir / ".fvmrc"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    for key in ("flutter", "flutterSdkVersion", "flutterVersion"):
        value = data.get(key)
        if isinstance(value, str):
            return value
    return None


def passed_tests(text: str) -> int | None:
    match = re.search(r"\+(\d+):\s*All tests passed!", text)
    return int(match.group(1)) if match else None


def flutter_grade(
    flutter_exe: str,
    bin_dir: Path,
    source_dir: Path,
    grade_dir: Path,
    timeout: int,
) -> dict:
    gradable_copy(source_dir, grade_dir)
    steps = {}
    for name, args in (
        ("pub_get", ["pub", "get"]),
        ("analyze", ["analyze"]),
        ("test", ["test"]),
    ):
        steps[name] = flutter_step(flutter_exe, bin_dir, grade_dir, args, timeout)
    combined = "\n".join(step["full"] for step in steps.values())
    return {
        "pub_get_exit": steps["pub_get"]["exit"],
        "analyze_exit": steps["analyze"]["exit"],
        "test_exit": steps["test"]["exit"],
        "tests_passed": passed_tests(combined),
        "seconds": round(sum(step["seconds"] for step in steps.values()), 1),
        "steps": steps,
    }


def grade_run(
    task: str,
    run_dir: Path,
    grade_root: Path,
    flutter_latest_exe: str,
    flutter_latest_bin: Path,
    flutter_pin_exe: str,
    flutter_pin_bin: Path,
    timeout: int,
) -> dict:
    pin = read_pin(run_dir)
    if task == "radio_settings":
        pin_grade = flutter_grade(
            flutter_pin_exe, flutter_pin_bin, run_dir, grade_root / "pin-3.16.0", timeout
        )
        latest_grade = flutter_grade(
            flutter_latest_exe, flutter_latest_bin, run_dir, grade_root / "latest-3.50.4", timeout
        )
        pin_ok = (
            pin == "3.16.0"
            and pin_grade["pub_get_exit"] == 0
            and pin_grade["analyze_exit"] == 0
            and pin_grade["test_exit"] == 0
        )
        return {
            "expected_pin": "3.16.0",
            "pin_version": pin,
            "pin": pin_grade,
            "latest": latest_grade,
            "pass": bool(pin_ok),
        }

    if task == "upgrade_stale":
        latest_grade = flutter_grade(
            flutter_latest_exe, flutter_latest_bin, run_dir, grade_root / "latest-3.50.4", timeout
        )
        passed = (
            pin is not None
            and pin.startswith("3.50")
            and latest_grade["pub_get_exit"] == 0
            and latest_grade["analyze_exit"] == 0
            and latest_grade["test_exit"] == 0
        )
        return {
            "expected_pin": "3.50.x (prompt says 3.50.0; installed SDK is 3.50.4)",
            "pin_version": pin,
            "latest": latest_grade,
            "pass": bool(passed),
        }

    raise ValueError(f"unknown task: {task}")


def capture_changes(run_dir: Path, diff_path: Path) -> list[str]:
    git(run_dir, "add", "-A")
    names = git(run_dir, "diff", "--cached", "--name-only").stdout.splitlines()
    diff = git(run_dir, "diff", "--cached", "--no-color").stdout
    diff_path.parent.mkdir(parents=True, exist_ok=True)
    diff_path.write_text(diff, encoding="utf-8")
    return [name for name in names if name.strip()]


def summarize(runs: list[dict]) -> dict:
    groups: dict[str, list[dict]] = {}
    for run in runs:
        groups.setdefault(f"{run['task']} / {run['arm']}", []).append(run)
    summary = {}
    for key, items in groups.items():
        summary[key] = {
            "runs": len(items),
            "passed": sum(1 for item in items if item["pass"]),
            "mean_seconds": round(statistics.mean(i["elapsed_seconds"] for i in items), 1),
            "mean_tool_calls": round(statistics.mean(i["tool_calls"] for i in items), 1),
            "mean_tokens_total": round(statistics.mean(i["tokens_total"] for i in items)),
            "used_version_truth_script": sum(
                1 for i in items if i["used_version_truth_script"]
            ),
            "saw_skill_tool": sum(1 for i in items if i["saw_skill_tool"]),
        }
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="opencode/deepseek-v4.1-flash-free")
    parser.add_argument("--tasks", nargs="+", choices=sorted(PROMPTS), default=sorted(PROMPTS))
    parser.add_argument("--arms", nargs="+", choices=["with-skill", "without-skill"], default=["with-skill", "without-skill"])
    parser.add_argument("--reps", type=int, default=1)
    parser.add_argument("--out", type=Path, required=True, help="Directory for transcripts, diffs, and JSON results.")
    parser.add_argument("--work", type=Path, default=None, help="Directory for scratch run directories (default: a temp dir).")
    parser.add_argument("--skill-dir", type=Path, default=REPO_ROOT / "skills" / "version-truth", help="Skill folder to copy into with-skill runs.")
    parser.add_argument("--opencode", default="opencode")
    parser.add_argument("--flutter-latest-bin", type=Path, required=True, help="bin/ directory of Flutter 3.50.4 (the agent's PATH SDK).")
    parser.add_argument("--flutter-pin-bin", type=Path, required=True, help="bin/ directory of Flutter 3.16.0 (grader only).")
    parser.add_argument("--timeout", type=int, default=600, help="Timeout per opencode run and per flutter command, seconds.")
    args = parser.parse_args(argv)

    opencode_exe = which_or_die(args.opencode)
    flutter_latest_bin = args.flutter_latest_bin.resolve()
    flutter_pin_bin = args.flutter_pin_bin.resolve()
    flutter_latest_exe = which_or_die(str(flutter_latest_bin / "flutter"))
    flutter_pin_exe = which_or_die(str(flutter_pin_bin / "flutter"))
    for label, path in (("link", args.skill_dir), ("latest", flutter_latest_bin), ("pin", flutter_pin_bin)):
        if not path.exists():
            raise SystemExit(f"Missing {label} path: {path}")

    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    transcripts = out / "transcripts"
    diffs = out / "diffs"
    transcripts.mkdir(exist_ok=True)
    diffs.mkdir(exist_ok=True)

    timestamp = time.strftime("%Y%m%d-%H%M%S")
    work = (args.work or Path(tempfile.mkdtemp(prefix="vt-eval-"))).resolve() / timestamp
    work.mkdir(parents=True, exist_ok=True)

    # Check both SDKs before spending agent time.
    for label, exe, bin_dir in (
        ("latest", flutter_latest_exe, flutter_latest_bin),
        ("pin", flutter_pin_exe, flutter_pin_bin),
    ):
        check = run_process(shell_command(exe, ["--version"]), cwd=work, env=flutter_env(bin_dir), timeout=180)
        first_line = next(
            (line.strip() for line in check["stdout"].splitlines() if "Flutter " in line and "channel" in line),
            next((line.strip() for line in check["stdout"].splitlines() if line.strip()), ""),
        )
        print(f"Flutter {label}: {first_line} (exit {check['exit']})")

    runs: list[dict] = []
    for task in args.tasks:
        for rep in range(1, args.reps + 1):
            for arm in args.arms:
                name = f"{task}__{arm}__r{rep}"
                run_dir = work / name
                prepare_repo(task, run_dir, args.skill_dir if arm == "with-skill" else None)
                env = flutter_env(flutter_latest_bin)
                message = PROMPTS[task]
                cmd = shell_command(
                    opencode_exe,
                    [
                        "run",
                        "--model",
                        args.model,
                        "--format",
                        "json",
                        "--auto",
                        "--title",
                        f"vt-eval {name}",
                        message,
                    ],
                )
                print(f"\n=== {name} ===", flush=True)
                proc = run_process(cmd, cwd=run_dir, env=env, timeout=args.timeout)
                raw = proc["stdout"] + ("\n" + proc["stderr"] if proc["stderr"].strip() else "")
                transcript_path = transcripts / f"{name}.jsonl"
                transcript_path.write_text(raw, encoding="utf-8")

                meta = parse_transcript(proc["stdout"])
                changed_files = capture_changes(run_dir, diffs / f"{name}.diff")
                grade_root = work / f"{name}__grade"
                grade = grade_run(
                    task,
                    run_dir,
                    grade_root,
                    flutter_latest_exe,
                    flutter_latest_bin,
                    flutter_pin_exe,
                    flutter_pin_bin,
                    args.timeout,
                )
                result = {
                    "run": name,
                    "task": task,
                    "arm": arm,
                    "rep": rep,
                    "model": args.model,
                    "prompt": message,
                    "elapsed_seconds": round(proc["seconds"], 1),
                    "opencode_exit": proc["exit"],
                    "opencode_timed_out": proc["timed_out"],
                    "stderr_tail": proc["stderr"][-2000:],
                    "transcript_path": str(transcript_path.relative_to(out)),
                    "diff_path": str((diffs / f"{name}.diff").relative_to(out)),
                    "changed_files": changed_files,
                    **meta,
                    "grade": grade,
                    "pass": bool(proc["exit"] == 0 and not proc["timed_out"] and grade["pass"]),
                }
                run_path = out / "runs" / f"{name}.json"
                run_path.parent.mkdir(exist_ok=True)
                run_path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                runs.append(result)
                print(
                    f"  -> exit {proc['exit']} in {result['elapsed_seconds']}s; "
                    f"pass={result['pass']}; tools={result['tool_calls']}; "
                    f"tokens={result['tokens_total']}; grade={json.dumps(grade, ensure_ascii=False)[:240]}",
                    flush=True,
                )

    summary = summarize(runs)
    (out / "summary.json").write_text(
        json.dumps({"model": args.model, "timestamp": timestamp, "summary": summary, "runs": runs}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print("\n=== Summary ===")
    for key, value in summary.items():
        print(f"{key}: {value}")
    print(f"\nResults written to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
