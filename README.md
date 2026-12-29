# version-truth

**Catch AI code that is too old, or too new, for the Flutter version your app is pinned to.**

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Coding agents write Flutter code from two bad sources: training data from older
releases, and docs for the newest release. Your app is pinned somewhere in
between. `version-truth` is an agent skill plus a zero-dependency Python checker
that reads the pin, narrows Flutter's official breaking-change index to the
version gap, and flags both kinds of drift:

- **Too old:** APIs that are deprecated or removed by the time you reach your
  target version.
- **Too new:** APIs copied from newer docs that do not exist on your pinned
  Flutter version.

It plans before edits, then verifies after edits and can run the project's
real analyzer and tests as part of the gate.

Status: v0.1.1, Flutter-first. The bundled index covers Flutter 3.50 docs
(25 releases, 182 guides, synced 2026-12-28) and the rule pack has 28 checks.
Both examples are checked with the real Flutter 3.50.4 toolchain; see
[Real Flutter checks](#real-flutter-checks).

## See it work

The repo has two small broken Flutter packages. This one is pinned to Flutter
3.29.0 and contains `describeEnum(theme)`, which still runs on 3.29 but was
removed in 3.47.

```console
$ python skills/version-truth/scripts/version_truth.py plan --root examples/stale_flutter_app --target latest

Pinned: Flutter 3.29.0 (exact, .fvmrc: flutter: "3.29.0")
Target: Flutter 3.50.0 (latest indexed) | latest indexed: 3.50.0
...
## Blockers (1)
- [upgrade-blocker] `lib/main.dart:8` - describeEnum() removed; use Enum.name
  describeEnum() is deprecated since 3.16.0 and removed in 3.47.0. It still runs on the pinned 3.29.0, but the upgrade to 3.50.0 will break this code.
  Fix: Replace `describeEnum(value)` with `value.name`.
  Docs: https://docs.flutter.dev/release/breaking-changes/remove-describeEnum
  Code: return describeEnum(theme);
```

It also lists the 7 releases and 52 migration guides between 3.29 and 3.50, so
an agent has a short reading list instead of the whole internet.

Now watch the verify gate. Save a baseline first:

```bash
python skills/version-truth/scripts/version_truth.py plan --root . --target latest --json --out .version-truth/plan.json
```

```console
$ python skills/version-truth/scripts/version_truth.py verify --root . --before .version-truth/plan.json
Result: FAILED
Changed files (0): none

## Why
- 1 baseline blocker(s) remain unresolved.
...
```

That run exits `1`. The whole fix is one line:

```diff
-  return describeEnum(theme);
+  return theme.name;
```

Run `verify` again:

```console
$ python skills/version-truth/scripts/version_truth.py verify --root . --before .version-truth/plan.json
Result: PASSED
Changed files (1): `lib/main.dart`

## Unresolved baseline blockers (0)
None.

## New blockers (0)
None.
...
```

This time it exits `0`. Skipping a file does not count as fixing it. A baseline
blocker still fails `verify` until the code changes or a valid ignore marker
explains why it stays.

The second fixture shows the other direction. It is pinned to Flutter 3.16.0
and uses `WidgetStateProperty` and `RadioGroup` from newer docs:

```console
$ python skills/version-truth/scripts/version_truth.py plan --root examples/too_new_flutter_app

Pinned: Flutter 3.16.0 (exact, .fvmrc: flutter: "3.16.0")
Target: Flutter 3.16.0 (default (same as pin)) | latest indexed: 3.50.0
...
## Blockers (4)
- [unavailable] `lib/controls.dart:4` - RadioGroup does not exist before Flutter 3.35
  RadioGroup needs Flutter 3.35.0 or newer, but the project is pinned to 3.16.0. Code copied from newer docs or examples will not compile.
  Fix: On a pin older than 3.35, use Radio.groupValue/onChanged or upgrade Flutter first.
```

The demo output omits `--check`. On a real app, add
`--check "flutter analyze" --check "flutter test"` so verification fails when
the real toolchain fails. The next section shows that on the real SDK. See
[examples/README.md](examples/README.md) to run the before/after flow yourself.

## Real Flutter checks

`tests/flutter_smoke.py` copies both examples to a temporary directory and runs
real Flutter 3.50.4 (Dart 3.14.4) on them. It skips with exit `0` when Flutter
is not on `PATH`. A cold pub cache takes a couple of minutes; the output below
is from Windows:

```console
$ python tests/flutter_smoke.py
Flutter: Flutter 3.50.4 • channel stable • https://github.com/flutter/flutter.git
too_new_flutter_app: flutter analyze -> exit 0; No issues found! (ran in 6.4s)
too_new_flutter_app: flutter test -> exit 0; 00:00 +2: All tests passed!
stale_flutter_app: baseline 3.29.0 -> 3.50.0: 1 blocker(s), 4 warning(s)
stale_flutter_app: before migration, verify -> exit 1; unresolved blockers=1; checks failed=2
stale_flutter_app: after migration, verify -> exit 0; changed files=4; checks passed=2
Flutter smoke checks passed.
```

What that run shows:

- `too_new_flutter_app` is valid for 3.50.4 and fails on its 3.16.0 pin. It
  analyzes with no issues and both widget tests pass on 3.50.4.
- `stale_flutter_app` starts with the 3.29.0 pin. On 3.50.4, both
  `flutter analyze` and `flutter test` exit `1`, so `verify` fails with one
  unresolved blocker and two failed checks even though only one regex finding
  is a blocker.
- The script then applies the migration from the official guides:
  `describeEnum` to `.name`, `ButtonBar` to `OverflowBar`,
  `dialogBackgroundColor` to `DialogThemeData`,
  `indicatorColor` into the existing `TabBarThemeData`,
  `textScaleFactor` removed, and `package:flutter/material.dart` replaced with
  `package:material_ui/material_ui.dart`. It also adds the `material_ui`
  dependency and moves `.fvmrc` to 3.50.0.
- After that, `flutter analyze` reports `No issues found!`, all 3 widget tests
  pass, and the same `verify` command exits `0` with both checks passing.

Two details worth knowing:

- Flutter 3.50 formally deprecates the in-framework `material.dart` and
  `cupertino.dart` libraries in favor of the standalone `material_ui` and
  `cupertino_ui` packages. That guide is in the 3.50 delta and the real
  analyzer flags the imports, but it is not one of the 28 regex rules. The
  `--check` commands caught it. This is exactly why the tool runs them.
- Fixing only `describeEnum` is not enough for a real 3.50.4 build: the
  analyzer still reports the four deprecated APIs until those are migrated too.
  The baseline warnings stay warnings in `version-truth` unless `--strict` is
  used, but `flutter analyze` exits non-zero on them.

## Install

### As an agent skill

```bash
npx skills add belallomar/version-truth
```

That uses the open [`skills` CLI](https://github.com/vercel-labs/skills)
(Node.js 22.20+, one command, works with OpenCode, Claude Code, Codex, Cursor,
Copilot and many others). To pick an agent up front:

```bash
npx skills add belallomar/version-truth --skill version-truth -a claude-code
npx skills add belallomar/version-truth --skill version-truth -a codex
npx skills add belallomar/version-truth --skill version-truth -a opencode
```

No Node? Copy the self-contained skill folder yourself:

- `.agents/skills/version-truth/` for OpenCode, Codex, Cursor, Copilot and
  other agents that read the shared `.agents/skills` folder
- `.claude/skills/version-truth/` for Claude Code

Copy `skills/version-truth` from this repo to one of those paths, restart or
start a new agent session, and give the agent a normal Flutter task. The skill
tells it to run `plan` before editing and `verify` before claiming the work is
done.

### Just the CLI

Python 3.10+ and nothing else. No pip install, no virtualenv.

```bash
git clone https://github.com/belallomar/version-truth.git
cd your-flutter-app
python ../version-truth/skills/version-truth/scripts/version_truth.py plan --root . --target latest
```

On Windows, use backslashes or forward slashes in the script path; both work.
If `python` is missing, try `py -3`.

## Commands

```bash
VT="skills/version-truth/scripts/version_truth.py"

# Check the current code against the detected pin. No target means "target = pin".
python $VT plan --root .

# Plan an upgrade and list only the guides in the version gap.
python $VT plan --root . --target latest
python $VT plan --root . --target 3.44.0

# Save the baseline, then verify after edits, running real checks.
python $VT plan --root . --target latest --json --out .version-truth/plan.json
python $VT verify --root . --before .version-truth/plan.json \
  --check "flutter analyze" --check "flutter test"

# Refresh the bundled Flutter breaking-change index (this is the only command that uses the network).
python $VT sync
```

`plan` prints Markdown by default and JSON with `--json`. It exits `0` when it
produced a report, even if findings exist. `verify` exits `0` on pass, `1` on
failure, `2` on bad input/config, and `3` when no Flutter pin can be found.
`plan --out` and `verify --out` also save the report to a file.

Useful extras:

- `--pinned 3.29.0` overrides pin detection (only use a version the user gave you).
- `--strict` makes warnings in changed files fail `verify`.
- `--files lib/a.dart lib/b.dart` declares the changed files when hashes are not
  what you want (for example in a squash workflow).
- `--check "command"` can be repeated. Output is captured (last 15 lines, up to
  3,000 characters) and a non-zero exit or 300-second timeout fails `verify`.

## What it flags

| Severity | Meaning | `verify` treats it as |
| --- | --- | --- |
| `error` | API was removed at the pinned version. | Blocker |
| `unavailable` | API needs a newer Flutter than the pinned version. | Blocker |
| `upgrade-blocker` | API is deprecated on the pin and removed by the target, or valid on the pin and removed by the target. | Blocker |
| `deprecated` | API is deprecated on the pin but not removed by the target. | Warning |
| `upgrade-impact` | API is valid on the pin but deprecated by the target. | Warning |

The 28 rules (20 lifecycle checks and 8 "too new" checks) cover:

- Removed: `describeEnum`.
- Deprecated: `textScaleFactor` APIs, `MaterialState*`, `ButtonBar`, `ThemeData.dialogBackgroundColor`,
  `ThemeData.indicatorColor`, `InputDecoration.maintainHintHeight`, `ExpansionTileController`,
  `SystemContextMenuController.show`, `markForRemove`, `DropdownButtonFormField(value:)`,
  `AppBarTheme(color:)`, `Radio`/`RadioListTile`/`CupertinoRadio` `groupValue`/`onChanged`,
  `OverlayPortal.targetsRootOverlay`, focusable semantics fields, `containsSemantics`,
  `findChildIndexCallback` on separated lists, `cacheExtent`/`cacheExtentStyle`, `onReorder`,
  `TextInputConnection.setStyle`.
- Too new for older pins: `WidgetState*`, `ExpansibleController`, `RadioGroup`, `overlayLocation`/`OverlayChildLocation`,
  `isSemantics`, `findItemIndexCallback`, `scrollCacheExtent`/`ScrollCacheExtent`, `onReorderItem`.

Each finding includes the file and line, why it matters at the pinned/target
version, a fix hint, the code line, and a link to the official migration guide.
Every rule is tied to a guide slug that must exist in the index; a test checks
that.

The scanner blanks Dart comments and strings before matching, so commented-out
calls and text in string literals do not count. It handles nested block
comments, triple-quoted strings, raw strings, and interpolation. It skips
generated files (`*.g.dart`, `*.freezed.dart`, `*.mocks.dart`) and common build
folders.

## How the pin is found

1. `--pinned X.Y.Z`, if given.
2. `.fvmrc` (`flutter`, `flutterSdkVersion`, or `flutterVersion`).
3. `.fvm/fvm_config.json` (`flutterSdkVersion`).
4. `.flutter-version`.
5. `pubspec.yaml` `environment.flutter`, using its lower bound.

The report records the source and exact evidence. A lower bound from
`pubspec.yaml` is marked as a `constraint`, with a warning that it may not be
the version that actually builds the app; add `.fvmrc` or use `--pinned` for an
exact answer. If the pin disagrees with `environment.flutter`, you get a
conflict warning. No usable pin exits `3`; the tool never guesses.

## Ignore markers

```dart
// version-truth: ignore describe-enum -- legacy export keeps the old name until v2
final label = describeEnum(theme);
```

An inline marker suppresses its own line; a standalone marker comment
suppresses the next line. A reason after `--` is required. Unknown rule IDs or
malformed markers produce warnings in the report, and marker-like text inside
strings, block comments, or code is ignored. Suppressed findings are counted,
not hidden.

Use markers for confirmed false positives or documented exceptions. They are
not a way to make `verify` pass on code that should be migrated.

## Verify rules

With `--before baseline.json`:

- A baseline blocker (`error`, `unavailable`, `upgrade-blocker`) that still
  exists anywhere fails verification, whether or not its file was edited.
- Any new blocker fails, including one introduced in a previously clean file.
- Baseline warnings outside changed files are listed as pre-existing and do not
  fail the run.
- Warnings in changed files (remaining baseline warnings or new ones) fail only
  with `--strict`.
- Any failing `--check` command fails verification.
- If the pin changes from the baseline, verification continues and adds a note.
  This lets you fix code and bump `.fvmrc` in the same run.

Without `--before`, `verify` scans the whole project and treats every current
blocker as blocking.

## Keeping the index fresh

`skills/version-truth/data/flutter_breaking_changes.json` is generated from the
official Markdown index at
<https://docs.flutter.dev/release/breaking-changes.md>. The bundled snapshot
reports `latest_stable: 3.50.0` and `fetched_at: 2026-12-28T15:57:11Z`.

```bash
python skills/version-truth/scripts/version_truth.py sync
```

`sync` reads only sections headed `Released in Flutter X`, skips the
"Not yet released" and reverted sections, deduplicates bullets, and sorts
releases. It keeps the source URL, fetch timestamp, and attribution in the JSON.
`plan` and `verify` never touch the network.

`sync` refreshes the release index, not the regex rule pack. Rules live in
`skills/version-truth/rules/flutter.json`; adding one means adding its official
guide slug, lifecycle versions, patterns, fix hint, and a test.

## Tests

```console
$ python -m unittest discover -s tests -v
...
Ran 28 tests in 4.2s

OK
```

Standard library `unittest` only. The suite covers version and constraint
parsing, pin detection and conflicts, index parsing (fixture), the sync HTTP
path (against a local test server, not the live web), delta computation, Dart
comment/string scrubbing, ignore marker rules, scoped rules, lifecycle
boundaries, too-new checks, generated-file skipping, and end-to-end `plan` and
`verify` runs on the two examples (including failing checks, new blockers,
fixed blockers, strict mode, and pin changes). Tested locally on Python 3.12
and 3.14.

The real Flutter check is a separate script because it needs the SDK:

```console
$ python tests/flutter_smoke.py
...
Flutter smoke checks passed.
```

It needs Flutter on `PATH` and takes a few minutes on a cold pub cache; without
Flutter it prints `SKIP` and exits `0`. The examples also have their own widget
tests under `test/app_test.dart`.

[`ci/tests.yml`](ci/tests.yml) has two ready GitHub Actions jobs: the Python
unit suite on Ubuntu and Windows (Python 3.10 and 3.14), and the Flutter smoke
test on Ubuntu with Flutter 3.50.4. It lives in `ci/` rather than
`.github/workflows/` because the token used to publish this repo did not have
`workflow` scope. Move it to `.github/workflows/tests.yml` to turn it on.

## Honest limits

- **It is a regex checker, not a compiler.** It catches a curated list of API
  patterns. It can miss usages it has no rule for, and a context-scoped rule
  can produce a false positive if a file mixes APIs or reuses a common name
  like `onReorder:`. Check the finding, use an ignore marker with a reason for a
  confirmed false positive, or improve the rule.
- **The delta is complete; the findings are not.** Build changes, native
  changes, and behavior changes (for example a widget's default behavior
  changing) appear in the delta as guides, not as code findings. Read the guides
  in the version gap during an upgrade.
- **The bundled data is a snapshot.** Flutter 3.50 was the latest indexed
  release when it was synced on 2026-12-28. Run `sync` before an upgrade if
  newer Flutter releases exist.
- **Validated on one real Flutter SDK, not every pinned version.** The examples
  were run with Flutter 3.50.4 (Dart 3.14.4). The "too new" and "upgrade
  blocker" claims for older pins (3.16, 3.29) come from Flutter's official
  breaking-change docs, not from running those older SDKs. Do not treat a green
  regex scan as a green build: pass the project's real `flutter analyze` and
  `flutter test` to `verify` so their exit codes are part of the gate.
- **Flutter only, for now.** The data model (index + rules + pin detection) is
  not Flutter-specific, but nothing else ships in v0.1.1.

## Why version drift?

This started from a simple question: what AI coding problem is common, painful,
and narrow enough to fix well with a skill and a small script? I considered
broader ideas (an `AGENTS.md` linter, a generic agent-skill evaluator, a repo
archaeology tool) and picked version drift because the evidence is concrete and
the data is authoritative:

- Flutter maintains a public, release-grouped breaking-change index with
  migration guides: <https://docs.flutter.dev/release/breaking-changes>. That
  makes a version-gap reading list cheap and verifiable.
- APIMatic's 2026 Context Plugins case study (four PayPal/.NET experiments)
  reports that agents without live SDK context produced 16 compile/runtime
  errors versus 1 with context, and needed 11 manual fixes versus 0. It is a
  vendor-run study, not an independent benchmark, but it matches what
  developers see: agents guess versioned APIs.<br>
  <https://www.apimatic.io/product/context-plugins/case-study>
- Docs tools such as [Context7](https://github.com/upstash/context7) are good at
  giving agents current documentation. They do not tell an agent "this repo is
  pinned to 3.29, so the 3.44 docs are wrong for it" or "this old API disappears
  in 3.47, so fix it before upgrading." That gap is what this project targets.
- The two-direction check matters. A checker that only bans deprecated APIs
  misses the latest-docs paste that does not compile. A checker that only
  validates new APIs misses the migration debt that breaks an upgrade.

## Repository layout

```text
skills/version-truth/
  SKILL.md                  agent instructions and guardrails
  scripts/version_truth.py  CLI entry point (Python 3 standard library)
  scripts/vt/               version, pin, index, rules, scanner, reports, CLI
  data/flutter_breaking_changes.json  synced snapshot of the official index
  rules/flutter.json        28 curated rules linked to official guides
examples/
  stale_flutter_app/        pinned 3.29.0; deprecated/removed usage, runnable tests
  too_new_flutter_app/      pinned 3.16.0; newer-docs usage, runnable tests
tests/                      unittest suite, synthetic index fixture, Flutter smoke test
ci/tests.yml                GitHub Actions workflows to copy into .github/workflows/
```

## Contributing

Issues and PRs are welcome, especially:

- false positives with a small Dart snippet,
- missing Flutter 3.29-3.50 deprecations/removals with the official guide link,
- pin sources from other Flutter version managers,
- reports from real Flutter projects, especially where the checker misses a
  migration or flags valid code.

Keep new rules tied to an official migration guide and add a test alongside
them. Run `python -m unittest discover -s tests -v` before opening a PR, and
`python tests/flutter_smoke.py` if Flutter is installed.

## License and attribution

Code is [MIT](LICENSE). The bundled breaking-change index is derived from
Flutter documentation, which is licensed under CC BY 4.0
(<https://docs.flutter.dev/license>); the JSON keeps the source URL, fetch
timestamp, and license note. Flutter is a trademark of Google LLC. This project
is independent and not endorsed by or affiliated with Google.
