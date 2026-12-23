"""Keep constant types explicit throughout project-owned Python sources."""

import ast
from pathlib import Path


def _bare_finals(tree: ast.AST) -> list[int]:
    modules = {"typing", "typing_extensions"}
    qualifiers: set[str] = set()
    names: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            qualifiers.update(
                alias.asname or alias.name for alias in node.names if alias.name in modules
            )

        elif isinstance(node, ast.ImportFrom) and node.module in modules:
            names.update(
                alias.asname or alias.name for alias in node.names if alias.name == "Final"
            )

    found = []

    for node in ast.walk(tree):
        if not isinstance(node, ast.AnnAssign):
            continue

        annotation = node.annotation

        if isinstance(annotation, ast.Name) and annotation.id in names:
            found.append(node.lineno)

        elif (
            isinstance(annotation, ast.Attribute)
            and annotation.attr == "Final"
            and isinstance(annotation.value, ast.Name)
            and annotation.value.id in qualifiers
        ):
            found.append(node.lineno)

    return sorted(found)


def test_explicit_final_annotations() -> None:
    """Check project sources without inspecting environments or private research."""
    root = Path(__file__).resolve().parents[2]
    paths = list(root.glob("*.py"))

    for directory in ("src", "tests", "tools"):
        paths.extend((root / directory).rglob("*.py"))

    bare = [
        f"{path.relative_to(root)}:{line}"
        for path in sorted(paths)
        for line in _bare_finals(ast.parse(path.read_text(encoding="utf-8-sig")))
    ]
    assert not bare, "Final requires an explicit type in " + ", ".join(bare)


def test_final_detection() -> None:
    """Recognize qualified and aliased forms without matching source text."""
    tree = ast.parse(
        "import typing as types\n"
        "from typing_extensions import Final as Constant\n"
        "a: types.Final = 1\n"
        "b: Constant = 2\n"
        "c: Constant[int] = 3\n"
        "text = 'd: Constant = 4'\n"
        "# e: Constant = 5\n"
    )
    assert _bare_finals(tree) == [3, 4]
