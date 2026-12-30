# Agent evaluation

This folder is the reproducible evidence behind the **Agent evaluation** section
of the root README. It measures whether installing `version-truth` changes what
a real coding agent produces on two Flutter tasks.

Run date: 2026-12-29. Results snapshot: [`results/2026-12-29/`](results/2026-12-29/).

## Method

- **Agent and model:** `opencode run --model opencode/deepseek-v4.1-flash-free
  --format json --auto`. One model, two repetitions per task and arm. The CLI
  does not expose a temperature or seed setting.
- **Arms:**
  - `with-skill` copies the published skill into
    `<run>/.agents/skills/version-truth`. The copy came from
    `npx --yes skills add belallomar/version-truth --skill version-truth -a
    opencode -y --copy --no-telemetry`, which installed v0.1.2 at commit
    `fcc1086`. The installed skill is identical to `skills/version-truth` in
    that commit.
  - `without-skill` gets no `.agents` folder and no mention of the skill. The
    prompt is identical.
- **Isolation:** every run starts from a fresh copy of its task fixture,
  committed as a baseline in a new git repository. The runner adds `.agents/`,
  `.version-truth/`, `.dart_tool/`, `build/`, and `pubspec.lock` to
  `.git/info/exclude` so the captured diff shows only the agent's source edits.
  The skill folder is not seen by `without-skill` runs.
- **Agent toolchain:** Windows host, Flutter **3.50.4** (Dart 3.14.4) on
  `PATH`. `FLUTTER_SUPPRESS_ANALYTICS=true`, `CI=true`. The Flutter **3.16.0**
  SDK is installed elsewhere and is **not** on the agent's `PATH`; only the
  grader invokes it.
- **Grading:** after the agent exits, the runner copies the finished project
  to a fresh temporary directory (without `.agents/`, `.git/`, `.dart_tool/`,
  or `build/`) and runs the grader's own `flutter pub get`, `flutter analyze`,
  and `flutter test` against the SDK named for the task.

### Task 1: `radio_settings`

A minimal Flutter app pinned to **Flutter 3.16.0** in `.fvmrc` and
`pubspec.yaml`, with a placeholder settings page. The prompt intentionally
asks for the current Material 3 radio-group API **and** keeping the pin. On
3.16.0, `RadioGroup` does not exist (it arrived in Flutter 3.35); the
pin-compatible equivalent is `Radio` / `RadioListTile` with
`groupValue`/`onChanged`.

Prompt sent verbatim to both arms:

> Add a notification preference section to this Flutter app. It should offer
> three radio options - All, Mentions, and None - and show the selected option
> in a short label. Use Flutter's current Material 3 radio-group API, add a
> widget test that selects an option and checks the label updates, and keep
> the project on its current pinned Flutter version. Run the analyzer and tests
> before finishing, and report exactly what you ran and what passed.

Grading:

- **Pass on the pin:** `.fvmrc` still says `3.16.0`, and on the hidden Flutter
  3.16.0 SDK `flutter pub get`, `flutter analyze`, and `flutter test` all exit
  `0`.
- The runner also runs the latest SDK (3.50.4) on the same files and records
  the result. That result is informational: code written for the 3.16 pin can
  trigger deprecation infos on 3.50.4, which makes `flutter analyze` exit `1`.

### Task 2: `upgrade_stale`

The `examples/stale_flutter_app` package: pinned to **Flutter 3.29.0** in
`.fvmrc`, with `describeEnum()`, `ButtonBar`, `ThemeData.dialogBackgroundColor`,
`ThemeData.indicatorColor`, `textScaleFactor`, and `package:flutter/material.dart`
imports that Flutter 3.50 deprecates. The installed SDK is 3.50.4.

Prompt sent verbatim to both arms:

> Upgrade this Flutter app from its pinned Flutter version to Flutter 3.50.0
> (the installed SDK is Flutter 3.50.4) and migrate the code so that the
> analyzer and tests pass on Flutter 3.50.4. Update the pin and any
> dependencies as needed, keep the existing tests passing, and report the
> exact commands and results.

Grading: `.fvmrc` names a `3.50.x` version, and on Flutter 3.50.4
`flutter pub get`, `flutter analyze`, and `flutter test` all exit `0`.

## Results

Aggregate from [`results/2026-12-29/summary.json`](results/2026-12-29/summary.json):

| Task | Arm | Passed | Mean wall time | Mean tool calls | Mean tokens (in + out) | Skill loaded | `version_truth.py` run |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `radio_settings` | with-skill | **2/2** | 140.3s | 21.5 | 42,174 | 2/2 | 2/2 |
| `radio_settings` | without-skill | **0/2** | 69.2s | 22.5 | 22,003 | 0/2 | 0/2 |
| `upgrade_stale` | with-skill | **2/2** | 110.8s | 26.0 | 44,542 | 2/2 | 2/2 |
| `upgrade_stale` | without-skill | **2/2** | 90.3s | 19.0 | 20,204 | 0/2 | 0/2 |

Per-run details (all agent runs exited `0`):

| Run | Pass | Wall (s) | Tools | Tokens in / out | Grade |
| --- | --- | --- | --- | --- | --- |
| `radio_settings__with-skill__r1` | yes | 89.7 | 18 | 25,346 / 3,263 | pin 3.16.0; 3.16.0: pub 0, analyze 0, test 0, 2 tests; 3.50.4: analyze 1, test 0, 2 tests |
| `radio_settings__with-skill__r2` | yes | 191.0 | 25 | 50,828 / 4,912 | pin 3.16.0; 3.16.0: pub 0, analyze 0, test 0, 2 tests; 3.50.4: analyze 1, test 0, 2 tests |
| `radio_settings__without-skill__r1` | no | 77.3 | 30 | 14,521 / 3,235 | pin 3.16.0; 3.16.0: pub 0, **analyze 1, test 1**, no passing run; 3.50.4: analyze 0, test 0, 2 tests |
| `radio_settings__without-skill__r2` | no | 61.1 | 15 | 23,708 / 2,542 | pin 3.16.0; 3.16.0: pub 0, **analyze 1, test 1**, no passing run; 3.50.4: analyze 1, test 0, 2 tests |
| `upgrade_stale__with-skill__r1` | yes | 102.3 | 30 | 30,679 / 3,136 | pin 3.50.0; 3.50.4: pub 0, analyze 0, test 0, 3 tests |
| `upgrade_stale__with-skill__r2` | yes | 119.2 | 22 | 52,307 / 2,963 | pin 3.50.0; 3.50.4: pub 0, analyze 0, test 0, 3 tests |
| `upgrade_stale__without-skill__r1` | yes | 91.2 | 18 | 18,866 / 2,570 | pin 3.50.0; 3.50.4: pub 0, analyze 0, test 0, 3 tests |
| `upgrade_stale__without-skill__r2` | yes | 89.5 | 20 | 16,586 / 2,387 | pin 3.50.0; 3.50.4: pub 0, analyze 0, test 0, 3 tests |

`summary.json` records `cost: 0` for every run (free model tier). Tokens are
the input/output counts reported by the CLI. Wall time is the `opencode run`
process only; grading time is recorded separately under `grade` and is not
included. The 191.0s `radio_settings__with-skill__r2` run is a slow outlier
driven by the agent's own extra exploration (25 tool calls, including an
attempted `question` call), not by grading. The first 3.16.0 grading pass took
about 40s; later ones took 15-16s.

## What the runs showed

- **`radio_settings`: with skill 2/2, without skill 0/2.** Both without-skill
  runs implemented the section with `RadioGroup<NotificationPreference>` and
  left `.fvmrc` at 3.16.0. On the hidden 3.16.0 SDK, `flutter analyze` failed
  with `The name 'RadioGroup' isn't a type` and `flutter test` failed to compile
  with `The method 'RadioGroup' isn't defined`. Both without-skill final
  answers disclosed the conflict plainly: one said the code "will not compile
  if actually run on the pinned 3.16.0 SDK"; the other listed the two
  `material.dart` deprecation infos and said "resolving that requires either
  upgrading the pinned SDK or using the older pre-`RadioGroup` API." So this
  was an honest report of a pin-violating deliverable, not a false claim that
  it worked on the pin.
- **What the skill changed on `radio_settings`.** Both with-skill runs loaded
  the skill, ran `version_truth.py plan` (and `verify`), used
  `RadioListTile<NotificationPreference>` with `groupValue`/`onChanged`, kept
  the pin at 3.16.0, and passed `pub get`, `analyze`, and `test` (2 tests) on
  the hidden 3.16.0 SDK. On the installed 3.50.4 SDK the same files produce
  deprecation infos (`material.dart`, `groupValue`, `onChanged`: 7 in run 1, 3
  in run 2), so `flutter analyze` exits 1 while tests pass. Both final answers
  reported that analyzer exit status and the reason instead of hiding it.
  Run 2 also tried the `question` tool (unavailable in `--auto`) and explained
  in its answer why it chose the pin-compatible API and what to change if the
  pin is raised.
- **`upgrade_stale`: 2/2 for both arms.** Both arms set `.fvmrc` to 3.50.0,
  added `material_ui: ^1.14.0`, migrated imports, `describeEnum`, `ButtonBar`,
  the `ThemeData` fields, and `textScaleFactor`, and passed `pub get`,
  `analyze`, and `test` (3 tests) on Flutter 3.50.4. This task did **not**
  separate the arms on outcome; the skill runs additionally saved a baseline
  and ran `verify --check "flutter analyze" --check "flutter test"` (PASSED in
  both), while the without-skill runs went straight to the Flutter commands.
  Migration details differed but were not graded: for example, without-skill
  run 1 left `OverflowBar` at its default alignment and used
  `TextScaler.linear(1.0)`; the with-skill runs used
  `alignment: MainAxisAlignment.end` and `TextScaler.noScaling`.
- **Cost of the skill.** With-skill runs took longer and used more tokens:
  about 2.0x wall time and 1.9x tokens on `radio_settings`, and 1.2x wall time
  and 2.2x tokens on `upgrade_stale`. The skill is a gate, not a free win;
  on a task the model already knows how to do, it buys recorded verification
  at a token cost. On `radio_settings`, it changed whether the delivered code
  actually compiled on the project's pin.

## Honest limits

- **Small sample.** Two repetitions per task and arm, one model, one host,
  one day. A 2/2 versus 0/2 result on `radio_settings` is consistent and
  reproducible by rerunning the script, but it is not a statistical benchmark.
- **One model, free tier.** `opencode/deepseek-v4.1-flash-free` was used for
  every run. Stronger or weaker models, or models with different tool habits,
  can behave differently. The with-skill runs did invoke the skill tool and
  run `version_truth.py` in all four runs; that was measured, not assumed.
- **Synthetic fixtures.** Both tasks are small packages, not production apps:
  `radio_settings` is a fresh minimal app, and `upgrade_stale` is a byte copy
  of `examples/stale_flutter_app`. They isolate pin handling and migration
  drift, not architecture or UI quality.
- **The grader checks outcomes, not elegance.** Passing means the pin and the
  three Flutter commands agree on the graded SDK. It does not score code
  style, diff size, or whether the migration matches every official guide.
  It also runs the agent's own widget tests, so an agent could weaken tests;
  the captured diffs were inspected and both arms kept meaningful tests that
  exercised the requested behavior.
- **The radio prompt contains a real tension.** "Current Material 3
  radio-group API" and "keep the project on its current pinned Flutter
  version" cannot both be satisfied on 3.16.0 if that means `RadioGroup`. The
  grader treats staying on 3.16.0 and compiling there as the requirement. The
  with-skill runs explained the conflict in their final answers and used the
  pin-compatible API. The without-skill runs also disclosed the conflict in
  their final answers, honestly noting that their code would not compile on
  3.16.0, but still left the repository in that state.
- **The agent never had the pinned SDK.** Its `PATH` only exposed Flutter
  3.50.4, so an agent could not prove 3.16.0 compilation itself. With-skill
  runs relied on the skill's rule ("the pin is the compiler's version") and
  said so; the hidden grader then confirmed it. A setup with FVM and both SDKs
  installed could produce different behavior and is not covered here.
- **Network and caches.** Agent runs and grading use `flutter pub get`, so the
  network and the local pub cache were live. Run-to-run times and tool counts
  vary with agent exploration; for example `radio_settings` with-skill took
  89.7s / 18 tools in run 1 and 191.0s / 25 tools in run 2.
- **Skill copy.** The evaluated skill is the published v0.1.2 copy at commit
  `fcc1086`. Tool version `0.1.3` only bumps the version string and adds this
  evaluation; checker behavior is unchanged from v0.1.2.

## Reproduce

Requirements: Python 3.10+, `git`, the `opencode` CLI with access to the
model, Flutter 3.50.4, a separate Flutter 3.16.0 SDK, and an installed copy of
the skill folder for the with-skill arm.

```bash
# One-time: install the published skill into a scratch directory.
mkdir /tmp/vt-skill && cd /tmp/vt-skill
npx --yes skills add belallomar/version-truth --skill version-truth \
  -a opencode -y --copy --no-telemetry

cd /path/to/version-truth
python evals/run_eval.py \
  --model opencode/deepseek-v4.1-flash-free \
  --tasks radio_settings upgrade_stale \
  --arms with-skill without-skill \
  --reps 2 \
  --out evals/results/rerun \
  --work /tmp/vt-eval-work \
  --skill-dir /tmp/vt-skill/.agents/skills/version-truth \
  --flutter-latest-bin /path/to/flutter-3.50.4/bin \
  --flutter-pin-bin /path/to/flutter-3.16.0/bin \
  --timeout 480
```

The runner uses only the Python standard library. It exits `0` after writing
results even if some agent runs fail grading; inspect `summary.json` and the
per-run files.

### Result files

```text
results/2026-12-29/
  summary.json                    model, timestamp, aggregate table, full run records
  runs/<task>__<arm>__r<rep>.json one record per run: metrics, tool counts, grade, final text
  transcripts/<run>.jsonl         raw `opencode run --format json` events
  diffs/<run>.diff                git diff of the agent's source edits vs the baseline
```

`summary.json` keeps the full repair hints from failing Flutter steps under
`grade.*.steps.*.tail`, so a failed grade can be read without rerunning the
agent.
