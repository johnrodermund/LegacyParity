"""The core is built from rules. It must not be able to reach recorded results."""

import ast
import sys
from pathlib import Path

CORE = Path(__file__).parents[2] / "src/legacy_parity/core"
FILES = sorted(CORE.glob("*.py"))


def trees():
    return [(path, ast.parse(path.read_text(encoding="utf-8"))) for path in FILES]


def imported_modules(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            yield "." * node.level + (node.module or "")


def test_core_imports_only_itself_and_sqlalchemy():
    assert FILES
    allowed = set(sys.stdlib_module_names) | {"sqlalchemy"}
    for path, tree in trees():
        for name in imported_modules(tree):
            assert name.split(".")[0] in allowed or name.startswith("legacy_parity.core"), (path.name, name)


def test_core_has_no_path_to_results():
    for path, tree in trees():
        docstrings = {
            id(node.body[0].value)
            for node in ast.walk(tree)
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef)) and ast.get_docstring(node) is not None
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
                for word in ("holdout", "recordings", ".json"):
                    assert word not in node.value.lower(), (path.name, node.value)
