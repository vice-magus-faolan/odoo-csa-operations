#!/usr/bin/env python3
"""Dependency-free conservative branch-complexity check for preparation code."""
import ast
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
FILES = [ROOT / "scripts" / name for name in (
    "check_modules.py", "verification.py", "cumulative_evidence.py", "runtime_probe.py", "upgrade_fixture.py", "test_discovery.py",
)] + list((ROOT / "addons/csa_portal").rglob("*.py"))
FILES += [path for module in ('csa_distribution', 'csa_allocation', 'csa_stock')
          for path in (ROOT / 'addons' / module / 'models').glob('csa_member_*.py')]


def complexity(function):
    score = 1
    for node in ast.walk(function):
        if isinstance(node, (ast.If, ast.IfExp, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler)):
            score += 1
        elif isinstance(node, ast.BoolOp):
            score += len(node.values) - 1
        elif isinstance(node, ast.comprehension):
            score += 1 + len(node.ifs)
    return score


def main():
    exceeded = False
    for path in FILES:
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                score = complexity(node)
                if score >= 10:
                    print(f"complexity-warning {path.relative_to(ROOT)}:{node.lineno} {node.name}={score}")
                exceeded |= score > 15
    return int(exceeded)


if __name__ == "__main__":
    sys.exit(main())
