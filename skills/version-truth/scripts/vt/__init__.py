"""version-truth internals. Standard library only."""

TOOL_NAME = "version-truth"
TOOL_VERSION = "0.1.1"
SCHEMA_VERSION = 1
FRAMEWORK = "flutter"
INDEX_URL = "https://docs.flutter.dev/release/breaking-changes.md"
GUIDE_BASE = "https://docs.flutter.dev/release/breaking-changes/"
USER_AGENT = f"{TOOL_NAME}/{TOOL_VERSION} (+https://github.com/belallomar/version-truth)"

BLOCKER_SEVERITIES = ("error", "unavailable", "upgrade-blocker")
WARNING_SEVERITIES = ("deprecated", "upgrade-impact")
SEVERITY_RANK = {
    "error": 0,
    "unavailable": 0,
    "upgrade-blocker": 1,
    "deprecated": 2,
    "upgrade-impact": 3,
}


class ConfigError(Exception):
    """Invalid input, repository layout, or tool configuration."""


class VersionError(ValueError):
    """Text is not a version this tool understands."""


class UnpinnedError(Exception):
    """The project has no usable Flutter version pin."""

    def __init__(self, detection: dict):
        super().__init__("No Flutter version pin found")
        self.detection = detection
