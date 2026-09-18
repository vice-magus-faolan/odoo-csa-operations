#!/usr/bin/env python3
"""Validate the five approved Cycle 1 CSA add-on boundaries."""

import ast
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
ADDONS = ROOT / "addons"
EXPECTED_DEPENDENCIES = {
    "csa_core": ["base"],
    "csa_sale": ["csa_distribution", "sale"],
    "csa_distribution": ["csa_core"],
    "csa_allocation": ["csa_core", "csa_distribution", "product"],
    "csa_stock": ["csa_core", "csa_distribution", "csa_allocation", "stock", "stock_picking_batch"],
}
REQUIRED_PATHS = (
    "__init__.py", "__manifest__.py", "models/__init__.py",
    "security/ir.model.access.csv", "views/.gitkeep",
)


def main() -> int:
    """Return nonzero unless exactly the approved add-on boundaries exist."""
    failures: list[str] = []
    discovered = {path.name for path in ADDONS.iterdir() if path.is_dir()} if ADDONS.is_dir() else set()
    expected = set(EXPECTED_DEPENDENCIES)
    if discovered != expected:
        failures.append(f"expected add-ons {sorted(expected)!r}; found {sorted(discovered)!r}")
    for module, dependencies in EXPECTED_DEPENDENCIES.items():
        module_root = ADDONS / module
        for relative_path in REQUIRED_PATHS:
            if not (module_root / relative_path).is_file():
                failures.append(f"{module}: missing {relative_path}")
        manifest_path = module_root / "__manifest__.py"
        if not manifest_path.is_file():
            continue
        try:
            manifest = ast.literal_eval(manifest_path.read_text(encoding="utf-8"))
        except (SyntaxError, ValueError) as error:
            failures.append(f"{module}: unreadable manifest: {error}")
            continue
        actual_dependencies = manifest.get("depends")
        if actual_dependencies != dependencies:
            failures.append(
                f"{module}: expected dependencies {dependencies!r}; "
                f"found {actual_dependencies!r}"
            )
        if manifest.get("installable") is not True:
            failures.append(f"{module}: manifest must set installable to True")
        if manifest.get("author") != "CSA Operations":
            failures.append(f"{module}: manifest must declare the CSA Operations author")
    if failures:
        print("CSA add-on boundary check failed:", *failures, sep="\n- ")
        return 1
    print("CSA add-on boundary check passed for five approved modules.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
