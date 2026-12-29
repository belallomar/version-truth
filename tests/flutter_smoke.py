"""Real-toolchain smoke test for the two example packages.

Requires Flutter on PATH. Copies the examples to a temporary directory, runs
`flutter analyze` and `flutter test` through `version-truth verify --check`,
and then applies the full migration to the stale example and checks that the
same gate passes. It takes a few minutes on a cold pub cache.

Run from the repository root:

    python tests/flutter_smoke.py

If Flutter is not installed, the script prints SKIP and exits 0.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "skills" / "version-truth" / "scripts" / "version_truth.py"
EXAMPLES = ROOT / "examples"


def run(argv: list[str], cwd: Path, *, env: dict[str, str] | None = None, check: bool = False) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        argv,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
    )
    if check and proc.returncode != 0:
        sys.stdout.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        raise SystemExit(f"Command failed ({proc.returncode}): {' '.join(argv)}")
    return proc


def last_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def replace_once(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    if text.count(old) != 1:
        raise SystemExit(f"Expected exactly one match in {path.name} for:\n{old}")
    path.write_text(text.replace(old, new), encoding="utf-8")


def migrate_stale_app(root: Path) -> None:
    replace_once(
        root / "lib" / "main.dart",
        "return describeEnum(theme);",
        "return theme.name;",
    )
    replace_once(
        root / "lib" / "theme.dart",
        "    dialogBackgroundColor: Colors.white,\n    indicatorColor: Colors.blue,\n",
        "    dialogTheme: const DialogThemeData(backgroundColor: Colors.white),\n",
    )
    replace_once(
        root / "lib" / "settings.dart",
        "    return ButtonBar(\n      children: [\n",
        "    return OverflowBar(\n      alignment: MainAxisAlignment.end,\n      spacing: 8.0,\n      overflowSpacing: 8.0,\n      children: [\n",
    )
    replace_once(
        root / "lib" / "settings.dart",
        "child: const Text('Save', textScaleFactor: 1.0),",
        "child: const Text('Save'),",
    )
    # Flutter 3.50 formally deprecates the in-framework design libraries in
    # favor of the standalone packages (material-ui-and-cupertino-ui).
    # lib/main.dart no longer uses any Material symbol after the fix above, so
    # its import is removed instead of replaced.
    replace_once(
        root / "lib" / "main.dart",
        "import 'package:flutter/material.dart';\n\n",
        "",
    )
    for rel in ("lib/settings.dart", "lib/theme.dart", "test/app_test.dart"):
        replace_once(
            root / rel,
            "import 'package:flutter/material.dart';",
            "import 'package:material_ui/material_ui.dart';",
        )
    replace_once(
        root / "pubspec.yaml",
        "dependencies:\n  flutter:\n    sdk: flutter\n",
        "dependencies:\n  flutter:\n    sdk: flutter\n  material_ui: ^1.0.0\n",
    )
    # Migrating to material_ui also means moving the project's pin forward.
    fvmrc = json.loads((root / ".fvmrc").read_text(encoding="utf-8"))
    fvmrc["flutter"] = "3.50.0"
    (root / ".fvmrc").write_text(json.dumps(fvmrc, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    flutter = shutil.which("flutter")
    if not flutter:
        print("SKIP: flutter is not on PATH; real-toolchain smoke test not run.")
        return 0

    env = os.environ.copy()
    env["FLUTTER_SUPPRESS_ANALYTICS"] = "true"
    env["CI"] = "true"

    version = run([flutter, "--version"], ROOT, env=env)
    if version.returncode != 0:
        sys.stdout.write(version.stdout)
        sys.stderr.write(version.stderr)
        return 1
    print("Flutter: " + (version.stdout.splitlines()[0] if version.stdout else "unknown"))

    with tempfile.TemporaryDirectory(prefix="vt-flutter-smoke-") as tmp:
        tmp_path = Path(tmp)
        too_new = tmp_path / "too_new_flutter_app"
        stale = tmp_path / "stale_flutter_app"
        shutil.copytree(EXAMPLES / "too_new_flutter_app", too_new)
        shutil.copytree(EXAMPLES / "stale_flutter_app", stale)

        # 1. The too-new example uses APIs that exist by Flutter 3.35+, so it
        #    should analyze and test cleanly on the installed 3.50.x SDK.
        run([flutter, "pub", "get"], too_new, env=env, check=True)
        analyze = run([flutter, "analyze"], too_new, env=env)
        print(f"too_new_flutter_app: flutter analyze -> exit {analyze.returncode}; {last_line(analyze.stdout)}")
        if analyze.returncode != 0:
            sys.stdout.write(analyze.stdout)
            sys.stderr.write(analyze.stderr)
            return 1
        test = run([flutter, "test"], too_new, env=env)
        print(f"too_new_flutter_app: flutter test -> exit {test.returncode}; {last_line(test.stdout)}")
        if test.returncode != 0:
            sys.stdout.write(test.stdout)
            sys.stderr.write(test.stderr)
            return 1

        # 2. The stale example fails the real toolchain before migration. The
        #    baseline is saved with the checker; verify runs both real commands.
        baseline = stale / ".version-truth" / "plan.json"
        run(
            [sys.executable, str(CLI), "plan", "--root", ".", "--target", "latest", "--json", "--out", str(baseline)],
            stale,
            check=True,
        )
        plan = json.loads(baseline.read_text(encoding="utf-8"))
        print(
            "stale_flutter_app: baseline "
            f"{plan['pinned']['version']} -> {plan['target']['version']}: "
            f"{plan['summary']['blockers']} blocker(s), {plan['summary']['warnings']} warning(s)"
        )
        run([flutter, "pub", "get"], stale, env=env, check=True)
        verify_args = [
            sys.executable,
            str(CLI),
            "verify",
            "--root",
            ".",
            "--before",
            ".version-truth/plan.json",
            "--check",
            "flutter analyze",
            "--check",
            "flutter test",
            "--json",
        ]
        before = run(verify_args, stale, env=env)
        before_report = json.loads(before.stdout)
        print(
            "stale_flutter_app: before migration, verify -> "
            f"exit {before.returncode}; unresolved blockers={before_report['summary']['unresolved_blockers']}; "
            f"checks failed={before_report['summary']['checks_failed']}"
        )
        if before.returncode != 1:
            sys.stdout.write(before.stdout)
            sys.stderr.write(before.stderr)
            return 1

        # 3. Apply the migration (the blocker, the four API deprecations, and
        #    the 3.50 move to material_ui), refresh dependencies, then run the
        #    exact same gate again.
        migrate_stale_app(stale)
        run([flutter, "pub", "get"], stale, env=env, check=True)
        after = run(verify_args, stale, env=env)
        after_report = json.loads(after.stdout)
        print(
            "stale_flutter_app: after migration, verify -> "
            f"exit {after.returncode}; changed files={len(after_report['changed_files'])}; "
            f"checks passed={after_report['summary']['checks_passed']}"
        )
        if after.returncode != 0:
            sys.stdout.write(after.stdout)
            sys.stderr.write(after.stderr)
            return 1

    print("Flutter smoke checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
