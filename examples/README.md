# Examples

Two small, intentionally broken Flutter snippets. They are inputs for the
checker, not runnable apps (there are no `main()` entry points or platform
folders).

- `stale_flutter_app/` is pinned to Flutter **3.29.0** via `.fvmrc` and contains
  code that is deprecated on 3.29 and/or removed by 3.50.
- `too_new_flutter_app/` is pinned to Flutter **3.16.0** and contains APIs copied
  from docs for newer Flutter versions (`WidgetState*`, `RadioGroup`).

Run the checker from the repository root:

```bash
python skills/version-truth/scripts/version_truth.py plan --root examples/stale_flutter_app --target latest
python skills/version-truth/scripts/version_truth.py plan --root examples/too_new_flutter_app
```

To try the before/after `verify` flow, copy one example to a temporary
directory and work there so the fixture stays unchanged.
