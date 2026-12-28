"""Version and pubspec constraint parsing."""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import total_ordering

from . import VersionError

_VERSION_RE = re.compile(
    r"^[vV]?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$"
)
_COMPARATOR_RE = re.compile(
    r"(>=|<=|>|<|\^|=)?\s*[vV]?(\d+(?:\.\d+){0,2}(?:-[0-9A-Za-z.-]+)?)"
)


def _pre_key(prerelease: tuple[str, ...]) -> tuple:
    # Semver-ish: numeric identifiers sort before alphanumeric ones.
    return tuple((0, int(part)) if part.isdigit() else (1, part) for part in prerelease)


@total_ordering
@dataclass(frozen=True)
class Version:
    major: int
    minor: int = 0
    patch: int = 0
    prerelease: tuple[str, ...] = ()

    @classmethod
    def parse(cls, value: "str | Version") -> "Version":
        if isinstance(value, Version):
            return value
        raw = str(value).strip().strip("'\"")
        match = _VERSION_RE.match(raw)
        if not match:
            raise VersionError(f"Not a version: {value!r}")
        pre = tuple(match.group(4).split(".")) if match.group(4) else ()
        return cls(int(match.group(1)), int(match.group(2) or 0), int(match.group(3) or 0), pre)

    @classmethod
    def try_parse(cls, value: object) -> "Version | None":
        try:
            return cls.parse(value)  # type: ignore[arg-type]
        except (VersionError, TypeError, ValueError):
            return None

    def _key(self) -> tuple:
        if not self.prerelease:
            pre: tuple = (1,)
        else:
            pre = (0, _pre_key(self.prerelease))
        return (self.major, self.minor, self.patch, pre)

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self._key() < other._key()

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self._key() == other._key()

    def __hash__(self) -> int:
        return hash(self._key())

    def __str__(self) -> str:
        base = f"{self.major}.{self.minor}.{self.patch}"
        if self.prerelease:
            base += "-" + ".".join(self.prerelease)
        return base


def _clean_constraint(raw: str) -> str:
    text = raw.strip().strip("'\"")
    # Pubspec comments start with #. Constraints never contain #.
    return text.split("#", 1)[0].strip()


def _constraint_tokens(raw: str) -> list[tuple[str, Version]] | None:
    text = _clean_constraint(raw)
    if text in {"", "any"}:
        return []
    matches = list(_COMPARATOR_RE.finditer(text))
    leftover = _COMPARATOR_RE.sub("", text).strip(" ,")
    if not matches or leftover:
        return None
    return [(match.group(1) or "", Version.parse(match.group(2))) for match in matches]


def _next_breaking(version: Version) -> Version:
    if version.major > 0:
        return Version(version.major + 1)
    if version.minor > 0:
        return Version(0, version.minor + 1, 0)
    return Version(0, 0, version.patch + 1)


def constraint_allows(raw: str, version: Version) -> bool:
    """Return True when version satisfies a simple pub-style constraint.

    Unparseable constraints return False and are reported as warnings upstream.
    """
    tokens = _constraint_tokens(raw)
    if tokens is None:
        return False
    for op, boundary in tokens:
        if op == "^":
            if not (version >= boundary and version < _next_breaking(boundary)):
                return False
        elif op == ">=":
            if version < boundary:
                return False
        elif op == ">":
            if version <= boundary:
                return False
        elif op == "<=":
            if version > boundary:
                return False
        elif op == "<":
            if version >= boundary:
                return False
        else:  # "=" or bare version
            if version != boundary:
                return False
    return True


def constraint_info(raw: str) -> tuple[Version, bool]:
    """Return (lower bound, is_exact) for a pub-style Flutter constraint."""
    tokens = _constraint_tokens(raw)
    if tokens is None:
        raise VersionError(f"Unsupported Flutter constraint: {raw!r}")
    if not tokens:
        raise VersionError("Flutter constraint is empty or 'any'")
    lowers = [boundary for op, boundary in tokens if op in {"", "=", ">=", ">", "^"}]
    if not lowers:
        raise VersionError(f"Flutter constraint has no lower bound: {raw!r}")
    exact = len(tokens) == 1 and tokens[0][0] in {"", "="}
    return max(lowers), exact


def _clean_constraint(raw: str) -> str:
    text = raw.strip().strip("'\"")
    # Pubspec comments start with #. Constraints never contain #.
    text = text.split("#", 1)[0].strip()
    return text


def _constraint_tokens(raw: str) -> list[tuple[str, Version]] | None:
    text = _clean_constraint(raw)
    if text in {"", "any"}:
        return []
    matches = list(_COMPARATOR_RE.finditer(text))
    leftover = _COMPARATOR_RE.sub("", text).strip(" ,")
    if not matches or leftover:
        return None
    return [(m.group(1) or "", Version.parse(m.group(2))) for m in matches]


def _next_breaking(version: Version) -> Version:
    if version.major > 0:
        return Version(version.major + 1)
    if version.minor > 0:
        return Version(0, version.minor + 1, 0)
    return Version(0, 0, version.patch + 1)


def constraint_allows(raw: str, version: Version) -> bool:
    """Return True when version satisfies a simple pub-style constraint.

    Unparseable constraints return False and are reported as warnings upstream.
    """
    tokens = _constraint_tokens(raw)
    if tokens is None:
        return False
    for op, boundary in tokens:
        if op == "^":
            if not (version >= boundary and version < _next_breaking(boundary)):
                return False
        elif op == ">=":
            if version < boundary:
                return False
        elif op == ">":
            if version <= boundary:
                return False
        elif op == "<=":
            if version > boundary:
                return False
        elif op == "<":
            if version >= boundary:
                return False
        else:  # "=" or bare version
            if version != boundary:
                return False
    return True


def constraint_info(raw: str) -> tuple[Version, bool]:
    """Return (lower bound, is_exact) for a pub-style Flutter constraint."""
    tokens = _constraint_tokens(raw)
    if tokens is None:
        raise VersionError(f"Unsupported Flutter constraint: {raw!r}")
    if not tokens:
        raise VersionError("Flutter constraint is empty or 'any'")
    lowers = [boundary for op, boundary in tokens if op in {"", "=", ">=", ">", "^"}]
    if not lowers:
        raise VersionError(f"Flutter constraint has no lower bound: {raw!r}")
    exact = len(tokens) == 1 and tokens[0][0] in {"", "="}
    return max(lowers), exact
