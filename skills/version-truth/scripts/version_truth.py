#!/usr/bin/env python3
"""Entry point for version-truth. Run from any directory:

    python <path-to-skill>/scripts/version_truth.py --help
"""
from __future__ import annotations

import sys
from pathlib import Path

# Keep imports local to this folder when the skill is installed by copy or symlink.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from vt.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
