# Examples

Two small Flutter packages with widget tests. Both are intentionally wrong for
the Flutter version they are pinned to, and both are used by the Python tests
and by `tests/flutter_smoke.py`.

- `stale_flutter_app/` is pinned to Flutter **3.29.0** via `.fvmrc`. It calls
  `describeEnum()` and other APIs and imports that are deprecated by
  3.50. On Flutter 3.50.4, `flutter analyze` and `flutter test` fail until the
  code is migrated.
- `too_new_flutter_app/` is pinned to **3.16.0** and uses `WidgetState*`,
  `RadioGroup`, and the standalone `material_ui` package, all copied from newer
  docs. They exist by Flutter 3.50, so this package analyzes cleanly and both
  widget tests pass on 3.50.4. It would not compile on its pinned Flutter 3.16.

The `.fvmrc` files are inputs for `version-truth`; the SDK used for the real
checks was Flutter 3.50.4, not FVM. Both packages declare `flutter_test` as a
dev dependency.

## Run the checker

From the repository root:

```bash
python skills/version-truth/scripts/version_truth.py plan --root examples/stale_flutter_app --target latest
python skills/version-truth/scripts/version_truth.py plan --root examples/too_new_flutter_app
```

The first reports no blockers and 9 warnings. The second reports
4 unavailable blockers (`RadioGroup`, `WidgetState*`).

## Run the real Flutter checks

With Flutter 3.50.4 on `PATH`, from the repository root:

```bash
python tests/flutter_smoke.py
```

The script copies both examples to a temporary directory. For
`too_new_flutter_app`, it runs `flutter pub get`, `flutter analyze`, and
`flutter test`; all three exit `0`.

For `stale_flutter_app`, it saves a baseline plan for the 3.29.0 to 3.50.0 gap,
runs `flutter pub get`, then runs:

```bash
python /path/to/version-truth/skills/version-truth/scripts/version_truth.py verify \
  --root . --before .version-truth/plan.json \
  --check "flutter analyze" --check "flutter test"
```

Both real commands fail before migration, so `verify` exits `1`. The script
then applies the migration from the official guides:

- `describeEnum(theme)` becomes `theme.name`
  (`remove-describeEnum`).
- `ButtonBar` becomes `OverflowBar` with the old end alignment and spacing
  (`deprecate-buttonbar`). `OverflowBar` defaults to `MainAxisAlignment.start`,
  so `alignment: MainAxisAlignment.end` is needed to match `ButtonBar`.
- `ThemeData.dialogBackgroundColor` moves into `DialogThemeData`
  (`deprecate-themedata-dialogbackgroundcolor`), and `ThemeData.indicatorColor`
  is removed because the same color is already set on `tabBarTheme`
  (`deprecate-themedata-indicatorcolor`).
- `Text.textScaleFactor` is removed from the `Save` label
  (`deprecate-textscalefactor`).
- `package:flutter/material.dart` is replaced with
  `package:material_ui/material_ui.dart`, the dependency is added to
  `pubspec.yaml`, the now-unused import in `lib/main.dart` is removed, and
  `.fvmrc` moves to 3.50.0 (`material-ui-and-cupertino-ui`).

After `flutter pub get`, `flutter analyze` reports no issues, all 3 widget tests
pass, and the same `verify` command exits `0` with both checks passing.

Flutter 3.50 formally deprecates the in-framework design libraries.
`version-truth` has rules for the `material.dart` and `cupertino.dart` imports,
reported as upgrade-impact warnings in the 3.29.0 -> 3.50.0 plan, and the
migration guide also appears in the delta. The smoke test moves the import and
dependency so the real analyzer can confirm the rest of the package still
builds.

Fixing only `describeEnum` is not enough for `--check "flutter analyze"` to go
green on 3.50.4; the remaining deprecations still fail the analyzer. `verify`
itself lets pre-existing warnings in untouched files pass unless `--strict` is
used, but the external analyzer has its own rules.

The packages ignore `.dart_tool/` and `pubspec.lock`, so running them does not
dirty the repository.
