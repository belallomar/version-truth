---
name: version-truth
description: Keep Flutter code matched to the project's pinned Flutter SDK instead of whatever version the latest docs or model memory assume. Use before editing or adding Dart/Flutter code, when migrating or upgrading Flutter, when an analyzer or user mentions a deprecated or undefined Flutter API, when copying code from current Flutter docs into an older project, or when asked to review version drift or breaking changes in a Flutter repo.
---

# version-truth

Docs tools and model memory tend to give you the newest Flutter API. A real
project is pinned to an older SDK. That causes two opposite failures:

- **Stale code:** an API is deprecated or removed in newer Flutter, so it breaks
  or warns on the current pin or blocks an upgrade.
- **Too-new code:** an API from the latest docs does not exist on the pinned
  SDK, so the code does not compile even though the docs are correct.

This skill checks both directions before and after you edit. The bundled
checker is Python 3 standard library only. No install step is needed.

Let `SKILL_DIR` be the folder containing this file. Run the script from the
project you are working on:

```bash
python "<SKILL_DIR>/scripts/version_truth.py" plan --root . --target latest
```

On Windows, replace `/` with `\` in the script path. If `python` is not on
PATH, try `py -3`.

## Rules for the agent

1. **Pin first.** Run `plan` before editing. It reads `.fvmrc`,
   `.fvm/fvm_config.json`, `.flutter-version`, or `pubspec.yaml`
   `environment.flutter`. If it exits **3**, the project has no usable pin.
   Stop, ask the user which Flutter version the project uses (or pass
   `--pinned X.Y.Z` only when the user supplied that version), and rerun. Do
   not guess a version from `pubspec.lock`, memory, or the latest docs.
2. **Treat the pin as the compiler's version.** Code must be valid on the pin.
   The target version (usually `latest`, or the version the user is upgrading
   to) only tells you what will break or needs migrating during that upgrade.
3. **Read only the delta.** The `Delta` section lists the breaking-change
   guides between the pin and the target. Open those guides for the findings
   you must fix. Do not crawl the latest docs for unrelated APIs and do not
   refactor beyond the finding or the requested task.
4. **Fix in the right direction.**
   - `error` / `deprecated`: migrate stale code forward using the guide's
     "after" example. `dart fix --apply` can handle some of these; review its
     diff.
   - `upgrade-blocker`: the code still runs on the pin but will break on the
     target. Migrate it now as part of the upgrade.
   - `upgrade-impact`: valid on the pin, deprecated on the target. Fix it
     during an upgrade when practical; it is a warning, not a release blocker.
   - `unavailable`: the code uses an API that is too new for the pin. Replace
     it with the pinned-version equivalent from the guide or tell the user the
     Flutter pin must be upgraded first. Never add ignore markers to silence it.
5. **No fake ignores.** `// version-truth: ignore <rule-id> -- <reason>` is only
   for a confirmed false positive or a deliberate, documented exception. The
   reason is required. Never add an ignore marker to make `verify` pass on code
   you could fix. Do not edit generated files (`*.g.dart`, `*.freezed.dart`,
   `*.mocks.dart`); change their source or generator instead.
6. **Verify after editing, with real checks.** Save a baseline before edits:

   ```bash
   python "<SKILL_DIR>/scripts/version_truth.py" plan --root . --target latest --json --out .version-truth/plan.json
   ```

   After edits, run `verify` with the baseline and the project's real checks:

   ```bash
   python "<SKILL_DIR>/scripts/version_truth.py" verify --root . --before .version-truth/plan.json --check "flutter analyze" --check "flutter test"
   ```

   If those tools are not installed, run what is available, then report plainly
   that `flutter analyze` / `flutter test` were not run. Never claim they ran.
7. **Report evidence.** Include the detected pin and its source, what you
   changed, the `verify` result, each check command and exit code, remaining
   blockers/warnings (including pre-existing ones outside changed files), and
   the number of suppressed findings. A passing regex scan is not a substitute
   for the analyzer, tests, or the guide's migration notes.

## Commands

```bash
# Check current code against the detected pin (no target = pin).
python "<SKILL_DIR>/scripts/version_truth.py" plan --root .

# Plan an upgrade: scan and list only the guides in the version gap.
python "<SKILL_DIR>/scripts/version_truth.py" plan --root . --target latest
python "<SKILL_DIR>/scripts/version_truth.py" plan --root . --target 3.44.0

# Machine-readable output for scripts or later comparison.
python "<SKILL_DIR>/scripts/version_truth.py" plan --root . --target latest --json --out .version-truth/plan.json

# Re-scan after edits. Exit 0 = passed, 1 = failed, 2 = bad input/config, 3 = unpinned.
python "<SKILL_DIR>/scripts/version_truth.py" verify --root . --before .version-truth/plan.json --check "flutter analyze" --check "flutter test"

# Refresh the bundled breaking-change index from docs.flutter.dev (needs network).
python "<SKILL_DIR>/scripts/version_truth.py" sync
```

Useful flags: `--pinned 3.29.0` overrides pin detection; `--strict` makes
warnings in changed files fail `verify`; `--files lib/a.dart lib/b.dart`
declares changed files when git or file hashes are not convenient.

## How `verify` decides pass or fail

- A baseline **blocker** (`error`, `unavailable`, `upgrade-blocker`) that still
  exists fails verification, whether or not its file was edited. "I did not
  touch that file" is not a fix.
- Any **new blocker** fails verification, including one introduced in a
  previously clean file.
- Baseline **warnings** outside changed files are listed but do not fail the
  run. Warnings in changed files only fail with `--strict`.
- Any `--check` command that exits non-zero (or times out) fails verification.
- `verify` without `--before` checks the whole scanned project.

## Scope and limits

- The checker is a fast regex scanner for a curated set of Flutter API
  deprecations and additions. It skips comments, strings, and generated files.
  It is not a Dart parser or a compiler.
- It does **not** cover every breaking change in the Flutter index: native
  build changes, behavior changes, and APIs without a rule will appear in the
  delta but not as findings. Read the delta guides for an upgrade.
- The bundled index is a snapshot (see `data/flutter_breaking_changes.json`
  for `fetched_at` and `latest_stable`). Run `sync` before an upgrade if it is
  old, and re-check whether the rule pack needs new entries.
- `plan` and `verify` never use the network.
