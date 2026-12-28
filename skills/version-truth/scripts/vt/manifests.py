"""Detect the Flutter version a repository is actually pinned to."""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import VersionError
from .versions import Version, constraint_allows, constraint_info

_FVM_KEYS = ("flutter", "flutterSdkVersion", "flutterVersion")


def _strip_comment(value: str) -> str:
    # Version constraints do not contain #, so a simple split is safe.
    return value.split("#", 1)[0].strip().strip("'\"")


def parse_pubspec_environment(text: str) -> dict[str, str]:
    """Read environment.flutter and environment.sdk from pubspec.yaml.

    This is a deliberately small YAML reader for one block, not a YAML parser.
    """
    result: dict[str, str] = {}
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        top = re.match(r"^environment\s*:\s*(.*?)\s*$", line)
        if not top:
            i += 1
            continue
        inline = top.group(1).split("#", 1)[0].strip()
        if inline.startswith("{") and inline.endswith("}"):
            for key in ("flutter", "sdk"):
                match = re.search(rf"\b{key}\s*:\s*([^,}}]+)", inline)
                if match:
                    result[key] = _strip_comment(match.group(1))
            break
        i += 1
        while i < len(lines):
            nested = lines[i]
            if nested.strip() == "" or nested.lstrip().startswith("#"):
                i += 1
                continue
            if not nested[:1].isspace():
                break
            match = re.match(r"^\s+(flutter|sdk)\s*:\s*(.+?)\s*$", nested)
            if match:
                result[match.group(1)] = _strip_comment(match.group(2))
            i += 1
        break
    return result


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _exact_pin_from_files(root: Path, warnings: list[str]) -> tuple[Version, str, str, str] | None:
    """Return (version, source, evidence, kind) from exact-pin files, if any."""
    fvmrc = root / ".fvmrc"
    if fvmrc.is_file():
        data = _read_json(fvmrc)
        if data is None:
            warnings.append(".fvmrc exists but is not valid JSON; ignoring it.")
        else:
            for key in _FVM_KEYS:
                if isinstance(data.get(key), str):
                    version = Version.try_parse(data[key])
                    if version:
                        return version, ".fvmrc", f'{key}: "{data[key]}"', "exact"
            warnings.append(".fvmrc has no usable Flutter version key; ignoring it.")

    legacy = root / ".fvm" / "fvm_config.json"
    if legacy.is_file():
        data = _read_json(legacy)
        if data is None:
            warnings.append(".fvm/fvm_config.json is not valid JSON; ignoring it.")
        else:
            for key in _FVM_KEYS:
                if isinstance(data.get(key), str):
                    version = Version.try_parse(data[key])
                    if version:
                        return version, ".fvm/fvm_config.json", f'{key}: "{data[key]}"', "exact"

    plain = root / ".flutter-version"
    if plain.is_file():
        try:
            raw = plain.read_text(encoding="utf-8").splitlines()[0].strip()
        except (OSError, IndexError):
            raw = ""
        version = Version.try_parse(raw)
        if version:
            return version, ".flutter-version", raw, "exact"
        if raw:
            warnings.append(f".flutter-version does not contain a version ({raw!r}); ignoring it.")
    return None


def detect_pin(root: Path, override: str | None = None) -> dict:
    """Detect the project pin and explain the evidence.

    Priority: --pinned override, exact pin files, pubspec environment.flutter bound.
    A constraint is only the lower bound and is labelled as such.
    """
    warnings: list[str] = []
    env: dict[str, str] = {}
    pubspec = root / "pubspec.yaml"
    if pubspec.is_file():
        try:
            env = parse_pubspec_environment(pubspec.read_text(encoding="utf-8", errors="replace"))
        except OSError as exc:
            warnings.append(f"Could not read pubspec.yaml: {exc}")

    flutter_constraint = env.get("flutter")
    dart_constraint = env.get("sdk")
    constraints = {
        "file": "pubspec.yaml" if pubspec.is_file() else None,
        "flutter": flutter_constraint,
        "sdk": dart_constraint,
    }

    version: Version | None = None
    source = ""
    evidence = ""
    kind = ""
    if override is not None:
        try:
            version = Version.parse(override)
        except VersionError as exc:
            raise VersionError(f"--pinned: {exc}") from exc
        source, evidence, kind = "--pinned", override, "override"
    else:
        found = _exact_pin_from_files(root, warnings)
        if found:
            version, source, evidence, kind = found
        elif flutter_constraint:
            try:
                version, exact = constraint_info(flutter_constraint)
            except VersionError as exc:
                warnings.append(f"Could not use environment.flutter ({flutter_constraint!r}): {exc}")
                version = None
            if version is not None:
                source = "pubspec.yaml"
                evidence = f"environment.flutter: {flutter_constraint}"
                kind = "exact" if exact else "constraint"
                if not exact:
                    warnings.append(
                        "No exact Flutter pin found. Using the lower bound "
                        f"{version} of environment.flutter ({flutter_constraint}); "
                        "add .fvmrc or pass --pinned for exact results."
                    )

    if version is not None and flutter_constraint:
        if not constraint_allows(flutter_constraint, version):
            warnings.append(
                f"Pinned Flutter {version} ({source}) does not satisfy "
                f"pubspec.yaml environment.flutter ({flutter_constraint})."
            )

    return {
        "version": str(version) if version else None,
        "source": source or None,
        "evidence": evidence or None,
        "kind": kind or None,
        "constraints": constraints,
        "warnings": warnings,
    }
