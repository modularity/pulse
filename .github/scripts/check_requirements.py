"""check_requirements.py — Requirements drift checker.

Scans all Python source files under src/ and extracts top-level package
names from import statements.  Cross-references against requirements.txt
and the standard library.  Exits non-zero when any undeclared non-stdlib
import is found, printing a clear message listing each offending package.

Uses only stdlib: ast, pathlib, sys, importlib.util.
"""

from __future__ import annotations

import ast
import pathlib
import sys

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _top_level(module_name: str) -> str:
    """Return the top-level package name for a dotted module path."""
    return module_name.split(".")[0]


def _collect_imports(src_dir: pathlib.Path) -> set[str]:
    """Walk *src_dir* and return a set of top-level package names imported."""
    packages: set[str] = set()
    for py_file in src_dir.rglob("*.py"):
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    packages.add(_top_level(alias.name))
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module:
                    packages.add(_top_level(node.module))
    return packages


def _parse_requirements(req_file: pathlib.Path) -> set[str]:
    """Return the set of normalised (lowercased, hyphen→underscore) package names."""
    import re
    names: set[str] = set()
    for raw_line in req_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        # Strip extras and version specifiers: e.g. "typer[all]>=0.12.0" → "typer"
        name = re.split(r"[<>=!~\[]", line)[0].strip()
        # Normalise: PEP 503 says hyphens and underscores are equivalent.
        names.add(name.lower().replace("-", "_"))
    return names


def _is_stdlib(name: str) -> bool:
    """Return True when *name* is part of the Python standard library."""
    if name in sys.stdlib_module_names:  # Python 3.11+
        return True
    # Fallback for older interpreters: attempt to find without importing.
    import importlib.util
    spec = importlib.util.find_spec(name)
    if spec is None:
        return False
    # A stdlib module has no submodule_search_locations origin that points
    # into site-packages.
    origin = spec.origin or ""
    return "site-packages" not in origin and "dist-packages" not in origin


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    repo_root = pathlib.Path(__file__).parent.parent.parent
    src_dir = repo_root / "src"
    req_file = repo_root / "requirements.txt"

    if not src_dir.is_dir():
        print(f"ERROR: src/ directory not found at {src_dir}", file=sys.stderr)
        return 1
    if not req_file.is_file():
        print(f"ERROR: requirements.txt not found at {req_file}", file=sys.stderr)
        return 1

    imported = _collect_imports(src_dir)
    declared = _parse_requirements(req_file)

    # Packages that provide a different import name than their distribution name
    # (e.g. "typer[all]" ships a top-level "rich" alongside "typer").
    # List them here so the check doesn't produce false positives.
    known_transitive: set[str] = {
        # typer[all] bundles rich
        "rich",
        # our own package
        "src",
        # __future__ is not a real package
        "__future__",
    }

    undeclared: list[str] = []
    for pkg in sorted(imported):
        normalised = pkg.lower().replace("-", "_")
        if normalised in declared:
            continue
        if normalised in known_transitive:
            continue
        if _is_stdlib(pkg):
            continue
        undeclared.append(pkg)

    if undeclared:
        print("ERROR: The following packages are imported in src/ but not listed in requirements.txt:")
        for pkg in undeclared:
            print(f"  - {pkg}")
        return 1

    print("OK: all non-stdlib imports are declared in requirements.txt")
    return 0


if __name__ == "__main__":
    sys.exit(main())
