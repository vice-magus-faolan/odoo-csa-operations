#!/usr/bin/env python3
"""Run lightweight repository-structure checks without Odoo."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = (
    ROOT / "README.md",
    ROOT / "AGENTS.md",
    ROOT / "docs" / "project-brief.md",
)


def main() -> int:
    """Return nonzero when required durable project files are absent."""
    missing = [str(path.relative_to(ROOT)) for path in REQUIRED if not path.is_file()]
    if missing:
        print("Missing required files:", *missing, sep="\n- ")
        return 1
    print("Repository structure check passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
