"""Tests for version-truth. Standard library only; no external network needed."""
from __future__ import annotations

import contextlib
import io
import dataclasses
import json
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "version-truth" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from vt import ConfigError, UnpinnedError, VersionError  # noqa: E402
from vt.cli import main as cli_main  # noqa: E402
from vt.index import build_delta, load_index, parse_breaking_changes_markdown, sync_index  # noqa: E402
from vt.manifests import detect_pin, parse_pubspec_environment  # noqa: E402
from vt.reports import (  # noqa: E402
    DEFAULT_INDEX,
    DEFAULT_RULES,
    build_plan,
    build_verify,
    render_plan_md,
    render_verify_md,
)
from vt.rules import evaluate_rule, load_rules, parse_ignore_markers, scrub_dart  # noqa: E402
from vt.scanner import scan_project  # noqa: E402
from vt.versions import Version, constraint_allows, constraint_info  # noqa: E402

EXAMPLES = ROOT / "examples"
SAMPLE_INDEX_MD = ROOT / "tests" / "fixtures" / "breaking_changes_sample.md"


def run_cli(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli_main(argv)
    return code, out.getvalue(), err.getvalue()


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@contextlib.contextmanager
def serve_markdown(payload: bytes):
    """Serve fixture bytes on localhost so sync can be tested without the internet."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Type", "text/markdown; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/breaking-changes.md"
    finally:
        server.shutdown()
        server.server_close()


class VersionTests(unittest.TestCase):
    def test_parse_and_order(self):
        self.assertEqual(str(Version.parse("3.29")), "3.29.0")
        self.assertEqual(str(Version.parse("v3.50.0")), "3.50.0")
        self.assertLess(Version.parse("3.29.0"), Version.parse("3.35.0"))
        self.assertLess(Version.parse("3.35.0"), Version.parse("3.35.4"))
        self.assertLess(Version.parse("3.35.4"), Version.parse("3.50.0"))
        self.assertLess(Version.parse("3.22.0-2.0.pre"), Version.parse("3.22.0"))
        self.assertIsNone(Version.try_parse("stable"))
        with self.assertRaises(VersionError):
            Version.parse("3.x")

    def test_constraints(self):
        self.assertTrue(constraint_allows(">=3.29.0 <4.0.0", Version.parse("3.29.0")))
        self.assertTrue(constraint_allows(">=3.29.0 <4.0.0", Version.parse("3.50.0")))
        self.assertFalse(constraint_allows(">=3.29.0 <4.0.0", Version.parse("3.28.0")))
        self.assertFalse(constraint_allows(">=3.29.0 <4.0.0", Version.parse("4.0.0")))
        self.assertTrue(constraint_allows("^3.29.0", Version.parse("3.50.0")))
        self.assertFalse(constraint_allows("^3.29.0", Version.parse("4.0.0")))
        self.assertTrue(constraint_allows("3.29.0", Version.parse("3.29.0")))
        self.assertFalse(constraint_allows("3.29.0", Version.parse("3.29.1")))
        self.assertFalse(constraint_allows("not a constraint", Version.parse("3.29.0")))
        self.assertEqual(constraint_info(">=3.16.0 <4.0.0"), (Version.parse("3.16.0"), False))
        self.assertEqual(constraint_info("3.29.0"), (Version.parse("3.29.0"), True))


class ManifestTests(unittest.TestCase):
    def test_pubspec_environment_block_inline_and_comments(self):
        block = """
name: demo
environment: # comment
  sdk: ">=3.7.0 <4.0.0"
  flutter: '>=3.29.0 <4.0.0' # pinned by fvm
dependencies:
  flutter:
    sdk: flutter
"""
        env = parse_pubspec_environment(block)
        self.assertEqual(env["sdk"], ">=3.7.0 <4.0.0")
        self.assertEqual(env["flutter"], ">=3.29.0 <4.0.0")
        inline = "environment: {sdk: '>=3.0.0 <4.0.0', flutter: '>=3.16.0 <4.0.0'}\n"
        self.assertEqual(parse_pubspec_environment(inline)["flutter"], ">=3.16.0 <4.0.0")

    def test_detect_pin_priority_and_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / ".fvmrc", '{"flutter": "3.29.0", "flavors": {"dev": "3.50.0"}}')
            write(root / "pubspec.yaml", 'name: x\nenvironment:\n  flutter: ">=3.32.0 <4.0.0"\n')
            pin = detect_pin(root)
            self.assertEqual(pin["version"], "3.29.0")
            self.assertEqual(pin["source"], ".fvmrc")
            self.assertEqual(pin["kind"], "exact")
            self.assertTrue(any("does not satisfy" in w for w in pin["warnings"]))

            # An invalid .fvmrc is ignored with a warning; the legacy FVM file still works.
            write(root / ".fvmrc", "{not json")
            write(root / ".fvm" / "fvm_config.json", '{"flutterSdkVersion": "3.29.1"}')
            write(root / "pubspec.yaml", 'name: x\nenvironment:\n  flutter: ">=3.29.0 <4.0.0"\n')
            pin = detect_pin(root)
            self.assertEqual(pin["version"], "3.29.1")
            self.assertEqual(pin["source"], ".fvm/fvm_config.json")
            self.assertTrue(any("not valid JSON" in w for w in pin["warnings"]))

            override = detect_pin(root, "3.35.4")
            self.assertEqual(override["version"], "3.35.4")
            self.assertEqual(override["kind"], "override")
            with self.assertRaises(VersionError):
                detect_pin(root, "not-a-version")

    def test_detect_pin_from_constraint_and_from_plain_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / "pubspec.yaml", 'name: x\nenvironment:\n  flutter: ">=3.16.0 <4.0.0"\n')
            pin = detect_pin(root)
            self.assertEqual(pin["version"], "3.16.0")
            self.assertEqual(pin["kind"], "constraint")
            self.assertTrue(any("lower bound" in w for w in pin["warnings"]))

            write(root / ".flutter-version", "3.29.0\n")
            pin = detect_pin(root)
            self.assertEqual(pin["version"], "3.29.0")
            self.assertEqual(pin["source"], ".flutter-version")

    def test_unpinned(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "pubspec.yaml", "name: x\nenvironment:\n  sdk: '>=3.0.0 <4.0.0'\n")
            pin = detect_pin(Path(tmp))
            self.assertIsNone(pin["version"])


class IndexTests(unittest.TestCase):
    def test_parse_sample_markdown(self):
        data = parse_breaking_changes_markdown(SAMPLE_INDEX_MD.read_text(encoding="utf-8"), fetched_at="2026-01-01T00:00:00Z")
        self.assertEqual(data["latest_stable"], "3.50.0")
        self.assertEqual([r["version"] for r in data["releases"]], ["3.16.0", "3.47.0", "3.50.0"])
        first = data["releases"][2]
        self.assertEqual(first["changes"][0]["guide"], "new-thing-350")
        self.assertEqual(first["changes"][0]["url"], "https://docs.flutter.dev/release/breaking-changes/new-thing-350")
        self.assertEqual(first["changes"][1]["guide"], "inline-guide")
        # Duplicate bullet and the "not yet released" and "reverted" sections are excluded.
        self.assertEqual(len(first["changes"]), 2)
        self.assertTrue(all("future" not in (c["guide"] or "") for r in data["releases"] for c in r["changes"]))
        self.assertTrue(all("network-policy" not in (c["guide"] or "") for r in data["releases"] for c in r["changes"]))
        second = data["releases"][1]
        self.assertEqual(second["changes"][0]["title"], "Removal of describeEnum")
        self.assertEqual(second["changes"][1]["title"], "A wrapped title that continues on the next line")
        external = data["releases"][0]["changes"][0]
        self.assertIsNone(external["guide"])
        self.assertEqual(external["url"], "https://dart.dev/resources/dart-3-migration")

    def test_delta(self):
        data = parse_breaking_changes_markdown(SAMPLE_INDEX_MD.read_text(encoding="utf-8"))
        delta = build_delta(data, Version.parse("3.16.0"), Version.parse("3.47.0"))
        self.assertEqual(delta["release_count"], 1)
        self.assertEqual(delta["releases"][0]["version"], "3.47.0")
        self.assertEqual(delta["change_count"], 2)
        empty = build_delta(data, Version.parse("3.50.0"), Version.parse("3.50.0"))
        self.assertEqual(empty["release_count"], 0)

    def test_bundled_index_and_rules_are_consistent(self):
        index = load_index(DEFAULT_INDEX)
        rules, meta = load_rules(DEFAULT_RULES)
        self.assertGreaterEqual(Version.parse(index["latest_stable"]), Version.parse("3.47.0"))
        guides = {change["guide"] for release in index["releases"] for change in release["changes"]}
        for rule in rules:
            self.assertIn(rule.guide, guides, f"{rule.id} points to unknown guide {rule.guide}")
        self.assertGreaterEqual(len(rules), 25)
        # Flutter 3.50.4 source still defines describeEnum(): deprecated, not removed.
        self.assertTrue(any(rule.id == "describe-enum" and rule.removed_in is None for rule in rules))
        self.assertEqual(meta["framework"], "flutter")

    def test_sync_over_local_http(self):
        with serve_markdown(SAMPLE_INDEX_MD.read_bytes()) as url:
            data = sync_index(url)
            self.assertEqual(data["latest_stable"], "3.50.0")
            self.assertEqual(data["source_url"], url)
        with self.assertRaises(ConfigError):
            sync_index("http://127.0.0.1:1/nope", timeout=2)

    def test_sync_cli_writes_index_file(self):
        with tempfile.TemporaryDirectory() as tmp, serve_markdown(SAMPLE_INDEX_MD.read_bytes()) as url:
            out = Path(tmp) / "nested" / "index.json"
            code, stdout, stderr = run_cli(["sync", "--url", url, "--out", str(out)])
            self.assertEqual(code, 0, stderr)
            self.assertIn("Synced 3 Flutter releases (5 guides); latest stable 3.50.0", stdout)
            data = load_index(out)
            self.assertEqual(data["latest_stable"], "3.50.0")
            self.assertEqual(data["source_url"], url)

            # A malformed Markdown page is a config error (exit 2), not an empty index.
            with serve_markdown(b"# Nothing here\n") as bad_url:
                code, _stdout, stderr = run_cli(["sync", "--url", bad_url, "--out", str(out)])
            self.assertEqual(code, 2)
            self.assertIn("No 'Released in Flutter' sections", stderr)


class RuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rules, _ = load_rules(DEFAULT_RULES)
        cls.by_id = {rule.id: rule for rule in cls.rules}

    def test_evaluate_lifecycle_boundaries(self):
        describe = dataclasses.replace(self.by_id["describe-enum"], removed_in=Version.parse("3.47.0"))
        self.assertIsNone(evaluate_rule(describe, Version.parse("3.13.0"), Version.parse("3.13.0")))
        self.assertEqual(
            evaluate_rule(describe, Version.parse("3.16.0"), Version.parse("3.29.0"))[0], "deprecated"
        )
        self.assertEqual(
            evaluate_rule(describe, Version.parse("3.29.0"), Version.parse("3.50.0"))[0], "upgrade-blocker"
        )
        self.assertEqual(
            evaluate_rule(describe, Version.parse("3.47.0"), Version.parse("3.50.0"))[0], "error"
        )
        self.assertEqual(
            evaluate_rule(describe, Version.parse("3.50.0"), Version.parse("3.50.0"))[0], "error"
        )
        self.assertEqual(
            evaluate_rule(describe, Version.parse("3.10.0"), Version.parse("3.47.0"))[0], "upgrade-blocker"
        )

        indicator = self.by_id["indicator-color"]
        self.assertIsNone(evaluate_rule(indicator, Version.parse("3.29.0"), Version.parse("3.31.0")))
        self.assertEqual(
            evaluate_rule(indicator, Version.parse("3.29.0"), Version.parse("3.50.0"))[0], "upgrade-impact"
        )
        self.assertEqual(
            evaluate_rule(indicator, Version.parse("3.32.0"), Version.parse("3.50.0"))[0], "deprecated"
        )

        appbar = self.by_id["appbar-theme-color"]
        self.assertIsNone(evaluate_rule(appbar, Version.parse("3.35.0"), Version.parse("3.35.0")))
        self.assertEqual(
            evaluate_rule(appbar, Version.parse("3.35.4"), Version.parse("3.50.0"))[0], "deprecated"
        )

        widget_state = self.by_id["widget-state-too-new"]
        self.assertEqual(
            evaluate_rule(widget_state, Version.parse("3.16.0"), Version.parse("3.16.0"))[0], "unavailable"
        )
        self.assertIsNone(evaluate_rule(widget_state, Version.parse("3.22.0"), Version.parse("3.50.0")))
        radio_group = self.by_id["radio-group-too-new"]
        self.assertIsNone(evaluate_rule(radio_group, Version.parse("3.35.0"), Version.parse("3.50.0")))

    def test_scrub_dart_preserves_layout(self):
        source = (
            "final a = describeEnum(x); // describeEnum(y)\n"
            "final s = \"describeEnum(z) // not code\";\n"
            "final r = r'describeEnum(raw) \\' still raw';\n"
            "/* outer /* nested describeEnum */ still comment */\n"
            "final t = '''\n"
            "describeEnum(triple)\n"
            "''';\n"
            "final url = 'http://example.com';\n"
            "final c = 1; // trailing\n"
        )
        scrubbed = scrub_dart(source)
        self.assertEqual(len(scrubbed), len(source))
        self.assertEqual(scrubbed.count("\n"), source.count("\n"))
        self.assertEqual(scrubbed.count("describeEnum"), 1)
        self.assertIn("final c = 1;", scrubbed)
        self.assertNotIn("trailing", scrubbed)
        self.assertNotIn("http://example.com", scrubbed)

    def test_ignore_markers(self):
        lines = [
            "final a = describeEnum(x);",
            "// version-truth: ignore describe-enum -- legacy export keeps the old name until v2",
            "final b = describeEnum(y);",
            "// version-truth: ignore describe-enum",
            "final c = describeEnum(z);",
            "// version-truth: ignore nope-rule -- reason",
            'final s = "// version-truth: ignore describe-enum -- not a real comment";',
        ]
        scrubbed = scrub_dart("\n".join(lines)).split("\n")
        markers, warnings = parse_ignore_markers(lines, scrubbed, {"describe-enum"})
        # Standalone marker on line 2 applies to line 3; string literal on line 7 is ignored.
        self.assertEqual(markers, {3: {"describe-enum"}})
        self.assertEqual(len(warnings), 2)
        self.assertIn("Malformed", warnings[0]["message"])
        self.assertIn("unknown rule", warnings[1]["message"])

    def test_inline_ignore_only_applies_to_its_own_line(self):
        lines = [
            "final a = 1; // version-truth: ignore describe-enum -- not this line's rule",
            "final b = describeEnum(y);",
            "final c = describeEnum(z); // version-truth: ignore describe-enum -- exported legacy helper",
            "final d = describeEnum(w);",
            "final e = 2; // version-truth: ignore describe-enum -- inline marker on unrelated code",
            "final f = describeEnum(v);",
            "final s = '''",
            "// version-truth: ignore describe-enum -- text inside a multi-line string",
            "''';",
            "final g = describeEnum(u);",
            "// note // version-truth: ignore describe-enum -- marker later in the same comment still counts",
            "final h = describeEnum(t);",
        ]
        scrubbed = scrub_dart("\n".join(lines)).split("\n")
        markers, warnings = parse_ignore_markers(lines, scrubbed, {"describe-enum"})
        self.assertEqual(warnings, [])
        # Line 1 and 5 markers target only their own lines, never the next line.
        # Lines 2 and 11 are standalone comments and target the following line.
        self.assertEqual(
            markers,
            {
                1: {"describe-enum"},
                3: {"describe-enum"},
                5: {"describe-enum"},
                11: {"describe-enum"},
            },
        )

    def test_scan_respects_ignores_comments_and_strings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(
                root / "lib" / "main.dart",
                "\n".join(
                    [
                        "final a = describeEnum(x); // describeEnum(comment)",
                        "// version-truth: ignore describe-enum -- generated companion stays on the old API",
                        "final ignored = describeEnum(y);",
                        "final text = 'describeEnum(string)';",
                        "// version-truth: ignore describe-enum because no separator",
                        "final b = describeEnum(z);",
                        "// version-truth: ignore missing-rule -- typo",
                        "final c = 1;",
                    ]
                ),
            )
            result = scan_project(root, [self.by_id["describe-enum"]], Version.parse("3.29.0"), Version.parse("3.50.0"))
            self.assertEqual([f["line"] for f in result["findings"]], [1, 6])
            self.assertEqual(result["suppressed"], 1)
            self.assertEqual(len(result["ignore_warnings"]), 2)
            self.assertTrue(all(f["severity"] == "deprecated" for f in result["findings"]))
            self.assertEqual(result["files_scanned"], 1)
            self.assertEqual(len(result["file_hashes"]["lib/main.dart"]), 64)

    def test_context_sensitive_theme_indicator(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(
                root / "lib" / "theme.dart",
                "\n".join(
                    [
                        "ThemeData a() => ThemeData(indicatorColor: Colors.red);",
                        "Widget b() => TabBar(indicatorColor: Colors.green, tabs: const []);",
                        "ThemeData c() => ThemeData(useMaterial3: true, tabBarTheme: TabBarThemeData(indicatorColor: Colors.blue));",
                        "TabBarThemeData d() => const TabBarThemeData(indicatorColor: Colors.blue);",
                        "ThemeData e() => ThemeData(",
                        "  colorScheme: ColorScheme.fromSeed(seedColor: Colors.blue),",
                        "  indicatorColor: Colors.orange,",
                        ");",
                    ]
                ),
            )
            result = scan_project(root, [self.by_id["indicator-color"]], Version.parse("3.29.0"), Version.parse("3.50.0"))
            self.assertEqual([f["line"] for f in result["findings"]], [1, 5])
            self.assertTrue(all(f["rule"] == "indicator-color" for f in result["findings"]))

    def test_context_sensitive_radio_and_dropdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(
                root / "lib" / "controls.dart",
                "\n".join(
                    [
                        "Radio<int>(value: 0, groupValue: _g, onChanged: (int? v) {});",
                        "Radio<int>(value: 0);",
                        "DropdownButtonFormField<String>(value: 'a', items: const []);",
                        "DropdownButton<String>(value: 'a', items: const [], onChanged: (_) {});",
                        "final copy = DropdownButtonFormField<String>(initialValue: 'a', items: const []);",
                    ]
                ),
            )
            result = scan_project(
                root,
                [self.by_id["radio-groupvalue"], self.by_id["dropdown-value"]],
                Version.parse("3.35.0"),
                Version.parse("3.35.0"),
            )
            self.assertEqual(
                sorted((f["rule"], f["line"]) for f in result["findings"]),
                [("dropdown-value", 3), ("radio-groupvalue", 1)],
            )

    def test_scoped_callbacks_and_text_scale_patterns(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(
                root / "lib" / "separated.dart",
                "Widget a() => ListView.separated(findChildIndexCallback: cb, itemBuilder: b, separatorBuilder: s, itemCount: 2);\n",
            )
            write(
                root / "lib" / "builder.dart",
                "Widget b() => ListView.builder(findChildIndexCallback: cb, itemBuilder: b, itemCount: 2);\n",
            )
            write(
                root / "lib" / "reorderable.dart",
                "Widget c() => ReorderableListView(onReorder: cb, children: const []);\n",
            )
            write(
                root / "lib" / "custom_callback.dart",
                "class Picker { const Picker({required this.onReorder}); final VoidCallback onReorder; }\nWidget custom() => Picker(onReorder: cb);\n",
            )
            write(
                root / "lib" / "scale.dart",
                "\n".join(
                    [
                        "void a(BuildContext context) { final textScaleFactor = 1.0; print(textScaleFactor); }",
                        "double b(BuildContext context) => MediaQuery.of(context).textScaleFactor;",
                        "double c(BuildContext context) => MediaQuery.textScaleFactorOf(context);",
                        "Widget d() => const Text('x', textScaleFactor: 1.2);",
                    ]
                ),
            )
            result = scan_project(
                root,
                [
                    self.by_id["find-child-index-callback"],
                    self.by_id["on-reorder"],
                    self.by_id["text-scale-factor"],
                ],
                Version.parse("3.44.0"),
                Version.parse("3.44.0"),
            )
            got = sorted((f["rule"], f["file"], f["line"]) for f in result["findings"])
            self.assertEqual(
                got,
                [
                    ("find-child-index-callback", "lib/separated.dart", 1),
                    ("on-reorder", "lib/reorderable.dart", 1),
                    ("text-scale-factor", "lib/scale.dart", 2),
                    ("text-scale-factor", "lib/scale.dart", 3),
                    ("text-scale-factor", "lib/scale.dart", 4),
                ],
            )

    def test_file_context_rules_and_adaptive_radio(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(
                root / "lib" / "context.dart",
                "\n".join(
                    [
                        "SystemContextMenuController? _controller;",
                        "void open(Rect selectionRect) { _controller?.show(selectionRect); _controller!.show(selectionRect); }",
                        "TextInputConnection? connection;",
                        "void restyle(TextInputStyle style) { connection?.setStyle(fontSize: 14); }",
                        "Radio<int>.adaptive(value: 0, groupValue: _g, onChanged: (_) {});",
                        "RadioListTile<int>.adaptive(value: 0, groupValue: _g, onChanged: (_) {});",
                    ]
                ),
            )
            write(
                root / "lib" / "unrelated.dart",
                "void paint(Painter painter, String connection) { painter.setStyle(1); }\n",
            )
            result = scan_project(
                root,
                [
                    self.by_id["system-context-menu-show"],
                    self.by_id["text-input-set-style"],
                    self.by_id["radio-groupvalue"],
                ],
                Version.parse("3.44.0"),
                Version.parse("3.44.0"),
            )
            got = sorted((f["rule"], f["file"], f["line"]) for f in result["findings"])
            self.assertEqual(
                got,
                [
                    ("radio-groupvalue", "lib/context.dart", 5),
                    ("radio-groupvalue", "lib/context.dart", 6),
                    ("system-context-menu-show", "lib/context.dart", 2),
                    ("text-input-set-style", "lib/context.dart", 4),
                ],
            )

    def test_too_new_and_generated_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / ".fvmrc", '{"flutter": "3.16.0"}')
            write(root / "pubspec.yaml", 'name: x\nenvironment:\n  flutter: ">=3.16.0 <4.0.0"\n')
            write(root / "lib" / "main.dart", "final x = WidgetStatePropertyAll(Colors.red);\n")
            write(root / "lib" / "main.g.dart", "final y = describeEnum(mode);\n")
            report = build_plan(root)
            self.assertEqual(report["summary"]["skipped_generated"], 1)
            self.assertEqual(report["findings"][0]["severity"], "unavailable")
            self.assertEqual(report["findings"][0]["rule"], "widget-state-too-new")
            self.assertEqual(report["summary"]["blockers"], 1)
            self.assertEqual(report["mode"], "current")
            self.assertEqual(report["delta"]["release_count"], 0)
            self.assertNotIn("lib/main.g.dart", report["files"])


BLOCKER = "\nfinal tooNew = OverlayChildLocation.rootOverlay;\n"


def add_blocker(root):
    main = root / "lib" / "main.dart"
    main.write_text(main.read_text(encoding="utf-8") + BLOCKER, encoding="utf-8")


def drop_blocker(path):
    path.write_text(path.read_text(encoding="utf-8").replace(BLOCKER, ""), encoding="utf-8")


class EndToEndTests(unittest.TestCase):
    def test_plan_on_stale_example(self):
        report = build_plan(EXAMPLES / "stale_flutter_app", target_arg="3.50.0")
        self.assertEqual(report["pinned"]["version"], "3.29.0")
        self.assertEqual(report["target"]["version"], "3.50.0")
        self.assertEqual(report["mode"], "upgrade")
        self.assertEqual(report["delta"]["release_count"], 7)
        self.assertEqual(report["delta"]["change_count"], 52)
        self.assertTrue(any(r["version"] == "3.47.0" for r in report["delta"]["releases"]))
        got = sorted((f["rule"], f["severity"], f["line"]) for f in report["findings"])
        self.assertEqual(
            got,
            [
                ("button-bar", "deprecated", 8),
                ("describe-enum", "deprecated", 8),
                ("dialog-background-color", "deprecated", 6),
                ("indicator-color", "upgrade-impact", 4),
                *[("material-import", "upgrade-impact", 1)] * 4,
                ("text-scale-factor", "deprecated", 12),
            ],
        )
        self.assertEqual(report["summary"]["blockers"], 0)
        self.assertEqual(report["summary"]["warnings"], 9)
        self.assertEqual(report["warnings"], [])
        markdown = render_plan_md(report)
        self.assertIn("Pinned: Flutter 3.29.0", markdown)
        self.assertIn("## Blockers (0)", markdown)
        self.assertIn("describeEnum() deprecated; use Enum.name", markdown)
        self.assertIn("### Flutter 3.47.0 (3)", markdown)

    def test_default_plan_uses_pin_as_target(self):
        report = build_plan(EXAMPLES / "stale_flutter_app")
        self.assertEqual(report["target"]["version"], "3.29.0")
        self.assertEqual(report["mode"], "current")
        self.assertEqual(report["summary"]["blockers"], 0)
        rules = {f["rule"]: f["severity"] for f in report["findings"]}
        self.assertEqual(rules["describe-enum"], "deprecated")
        self.assertNotIn("indicator-color", rules)  # not deprecated until 3.32
        self.assertNotIn("widget-state-too-new", rules)

    def test_plan_on_too_new_example(self):
        report = build_plan(EXAMPLES / "too_new_flutter_app")
        self.assertEqual(report["pinned"]["version"], "3.16.0")
        self.assertEqual(report["target"]["version"], "3.16.0")
        rules = {f["rule"] for f in report["findings"]}
        self.assertEqual(rules, {"widget-state-too-new", "radio-group-too-new"})
        self.assertTrue(all(f["severity"] == "unavailable" for f in report["findings"]))
        self.assertEqual(report["summary"]["blockers"], 4)
        markdown = render_plan_md(report)
        self.assertIn("Pinned: Flutter 3.16.0", markdown)
        self.assertIn("needs Flutter 3.35.0 or newer", markdown)

    def test_verify_flow_fix_new_blocker_and_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "app"
            shutil.copytree(EXAMPLES / "stale_flutter_app", root)
            before = Path(tmp) / "before.json"
            add_blocker(root)
            code, out, err = run_cli(
                ["plan", "--root", str(root), "--target", "3.50.0", "--json", "--out", str(before)]
            )
            self.assertEqual(code, 0, err)
            baseline = json.loads(out)
            self.assertEqual(baseline["kind"], "plan")
            self.assertEqual(len(json.loads(before.read_text(encoding="utf-8"))["findings"]), 10)

            # Before the fix: the one blocker is unresolved; a passing check is still recorded.
            code, out, err = run_cli(
                [
                    "verify",
                    "--root",
                    str(root),
                    "--before",
                    str(before),
                    "--check",
                    'python -c "import sys; sys.exit(0)"',
                    "--json",
                ]
            )
            self.assertEqual(code, 1, err)
            report = json.loads(out)
            self.assertFalse(report["passed"])
            self.assertEqual(report["summary"]["unresolved_blockers"], 1)
            self.assertEqual(report["summary"]["new_blockers"], 0)
            self.assertEqual(report["summary"]["checks_passed"], 1)
            self.assertEqual(report["summary"]["checks_failed"], 0)
            self.assertEqual(report["summary"]["out_of_scope_warnings"], 9)

            # Fix describeEnum and verify again: passes with a real check.
            main = root / "lib" / "main.dart"
            drop_blocker(main)
            code, out, err = run_cli(
                [
                    "verify",
                    "--root",
                    str(root),
                    "--before",
                    str(before),
                    "--check",
                    'python -c "print(\'fixture-analyzer: no issues\')"',
                    "--json",
                ]
            )
            self.assertEqual(code, 0, err)
            report = json.loads(out)
            self.assertTrue(report["passed"])
            self.assertEqual(report["changed_files"], ["lib/main.dart"])
            self.assertEqual(report["summary"]["resolved_blockers"], 1)
            self.assertEqual(report["summary"]["unresolved_blockers"], 0)
            self.assertEqual(report["summary"]["new_blockers"], 0)
            self.assertEqual(report["summary"]["unresolved_warnings"], 2)
            self.assertEqual(report["summary"]["out_of_scope_warnings"], 7)
            self.assertEqual(report["checks"][0]["exit_code"], 0)
            self.assertIn("fixture-analyzer: no issues", report["checks"][0]["output_tail"])
            md = render_verify_md(report)
            self.assertIn("Result: PASSED", md)

            # A failing check must fail verification even when no blocker remains.
            code, out, err = run_cli(
                [
                    "verify",
                    "--root",
                    str(root),
                    "--before",
                    str(before),
                    "--check",
                    'python -c "import sys; sys.exit(7)"',
                    "--json",
                ]
            )
            self.assertEqual(code, 1)
            report = json.loads(out)
            self.assertFalse(report["passed"])
            self.assertEqual(report["summary"]["checks_failed"], 1)
            self.assertEqual(report["checks"][0]["exit_code"], 7)

            # Introduce a new blocker (RadioGroup is too new for Flutter 3.29): verify must catch it.
            main.write_text(
                main.read_text(encoding="utf-8")
                + "\nWidget newest() => RadioGroup<int>(groupValue: 1, onChanged: (_) {}, child: const Radio<int>(value: 1));\n",
                encoding="utf-8",
            )
            code, out, err = run_cli(["verify", "--root", str(root), "--before", str(before), "--json"])
            self.assertEqual(code, 1)
            report = json.loads(out)
            self.assertEqual(report["summary"]["new_blockers"], 1)
            self.assertEqual(report["new_blockers"][0]["rule"], "radio-group-too-new")

    def test_verify_without_baseline_and_strict(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "app"
            shutil.copytree(EXAMPLES / "stale_flutter_app", root)
            add_blocker(root)
            report = build_verify(root, target_arg="3.50.0")
            self.assertFalse(report["passed"])
            self.assertEqual(report["summary"]["unresolved_blockers"], 1)
            self.assertEqual(
                report["changed_files"],
                ["lib/main.dart", "lib/settings.dart", "lib/theme.dart", "test/app_test.dart"],
            )

            drop_blocker(root / "lib" / "main.dart")
            current = build_verify(root)  # target = pinned, no blockers
            self.assertTrue(current["passed"])
            strict = build_verify(root, strict=True)
            self.assertFalse(strict["passed"])
            self.assertEqual(strict["summary"]["new_warnings"], 4)

    def test_verify_after_upgrade_pin_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "app"
            shutil.copytree(EXAMPLES / "stale_flutter_app", root)
            before = Path(tmp) / "before.json"
            add_blocker(root)
            build_plan(root, target_arg="3.50.0")  # ensure plan works before writing baseline
            run_cli(["plan", "--root", str(root), "--target", "3.50.0", "--json", "--out", str(before)])
            main = root / "lib" / "main.dart"
            drop_blocker(main)
            write(root / ".fvmrc", '{"flutter": "3.50.0"}')
            write(root / "pubspec.yaml", 'name: x\nenvironment:\n  flutter: ">=3.50.0 <4.0.0"\n')
            report = build_verify(root, before_path=before)
            self.assertTrue(report["passed"], report["reasons"])
            self.assertEqual(report["summary"]["resolved_blockers"], 1)
            self.assertTrue(any("Pinned version changed" in w for w in report["verify_warnings"]))

    def test_bad_baseline_and_unpinned_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / "pubspec.yaml", "name: x\n")
            code, out, err = run_cli(["plan", "--root", str(root)])
            self.assertEqual(code, 3)
            self.assertIn("no usable Flutter version pin", err)
            with self.assertRaises(UnpinnedError):
                build_plan(root)
            write(root / "bad.json", "{}")
            code, out, err = run_cli(["verify", "--root", str(EXAMPLES / "stale_flutter_app"), "--before", str(root / "bad.json")])
            self.assertEqual(code, 2)
            self.assertIn("not a version-truth plan report", err)
            with self.assertRaises(ConfigError):
                build_verify(EXAMPLES / "stale_flutter_app", before_path=root / "bad.json")
            with self.assertRaises(ConfigError):
                build_plan(EXAMPLES / "stale_flutter_app", target_arg="3.16.0")


if __name__ == "__main__":
    unittest.main(verbosity=2)
