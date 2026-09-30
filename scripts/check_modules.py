#!/usr/bin/env python3
"""Validate the original five boundaries plus the explicitly optional portal."""
import ast
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
ORIGINAL_DEPENDENCIES = {
    "csa_core": ["base"],
    "csa_sale": ["csa_distribution", "sale"],
    "csa_distribution": ["csa_core"],
    "csa_allocation": ["csa_core", "csa_distribution", "product"],
    "csa_stock": ["csa_core", "csa_distribution", "csa_allocation", "stock", "stock_picking_batch"],
}
PORTAL_DEPENDENCIES = ["csa_distribution", "portal"]
REQUIRED_PATHS = (
    "__init__.py", "__manifest__.py", "models/__init__.py",
    "security/ir.model.access.csv", "views/.gitkeep",
)


def approved_modules(root=ROOT):
    addons = root / "addons"
    discovered = {path.name for path in addons.iterdir() if path.is_dir()} if addons.is_dir() else set()
    expected = dict(ORIGINAL_DEPENDENCIES)
    if "csa_portal" in discovered:
        expected["csa_portal"] = PORTAL_DEPENDENCIES
    if discovered != set(expected):
        raise ValueError(f"expected add-ons {sorted(expected)!r}; found {sorted(discovered)!r}")
    return expected


def check_manifest(module_root, dependencies):
    missing = [name for name in REQUIRED_PATHS if not (module_root / name).is_file()]
    if missing:
        raise ValueError(f"{module_root.name}: missing {missing}")
    manifest = ast.literal_eval((module_root / "__manifest__.py").read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or manifest.get("depends") != dependencies:
        raise ValueError(f"{module_root.name}: expected exact dependencies {dependencies!r}")
    if manifest.get("installable") is not True or manifest.get("author") != "CSA Operations":
        raise ValueError(f"{module_root.name}: invalid installability or author")
    if manifest.get("license") != "LGPL-3" or not manifest.get("version", "").startswith("19.0."):
        raise ValueError(f"{module_root.name}: expected Odoo 19 LGPL-3 manifest")
    check_cross_imports(module_root, dependencies)


def check_cross_imports(module_root, dependencies):
    for path in module_root.rglob("*.py"):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("odoo.addons.csa_"):
                imported = node.module.split(".")[2]
                if imported != module_root.name and imported not in dependencies:
                    raise ValueError(f"{path}: undeclared cross-addon import {imported}")


def main():
    try:
        modules = approved_modules()
        for module, dependencies in modules.items():
            check_manifest(ROOT / "addons" / module, dependencies)
    except (ValueError, SyntaxError) as error:
        print(f"CSA add-on boundary check failed: {error}", file=sys.stderr)
        return 1
    print(f"CSA add-on boundary check passed for {len(modules)} approved modules.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
