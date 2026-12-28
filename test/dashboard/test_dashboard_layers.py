"""What each part of the dashboard imports of the others (see the map of
dashboard/__init__.py): the view of a trace none of them, what is read
and kept the view alone, and none but the container's own the HTTP
server. And beyond the package, the standard library alone, but in the
container: the launcher imports host/, and with it data/ and trace/."""

from __future__ import annotations

import ast
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from harness import ROOT

PACKAGE = ROOT / "claude_airlock"
DASHBOARD = PACKAGE / "dashboard"
# What each part may import of the dashboard, its own modules among it.
# A part is a directory, or a module alone at the top.
ALLOWED = {
    "trace": {"trace"},
    "data": {"data", "trace"},
    "api": {"api", "data", "trace"},
    "access": {"access"},
    "host": {"host", "data", "trace", "access"},
    "web": {"web", "api", "access", "data", "trace"},
}
# What may import any part: the package itself, and what the container
# runs, which puts them together
ANY = {"__init__", "__main__"}
# What alone imports beyond the standard library, in the container
CONTAINER = {"web", "__main__"}

type Name = tuple[str, ...]


def modules() -> list[Path]:
    return sorted(DASHBOARD.rglob("*.py"))


def dotted(path: Path) -> Name:
    """The name of a module of the package, a package by its own."""
    parts = path.relative_to(PACKAGE.parent).with_suffix("").parts
    return parts[:-1] if parts[-1] == "__init__" else parts


def part_of(name: Name) -> str:
    """The part of the dashboard a module of it is in."""
    return name[2] if len(name) > 2 else "__init__"


def imported(path: Path, source: str | None = None) -> Iterator[tuple[int, Name]]:
    """Each module a module imports, or a module that what it imports is
    in, by its line and its absolute name: in a function too. Of its
    source as given, else as it is."""
    name = dotted(path)
    within = name if path.name == "__init__.py" else name[:-1]
    tree = ast.parse(path.read_text() if source is None else source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, tuple(alias.name.split("."))
        elif isinstance(node, ast.ImportFrom):
            base = within[: len(within) - node.level + 1] if node.level else ()
            found = (*base, *node.module.split(".")) if node.module else base
            yield node.lineno, found
            for alias in node.names:
                yield node.lineno, (*found, alias.name)


def is_module(name: Name) -> bool:
    place = PACKAGE.parent.joinpath(*name)
    return place.with_suffix(".py").is_file() or (place / "__init__.py").is_file()


class LayersTest:
    def test_every_module_is_of_a_part_that_says_what_it_imports(self):
        for path in modules():
            part = part_of(dotted(path))
            assert part in ALLOWED or part in ANY, (
                f"{path.relative_to(ROOT)} is of no part: put it in one, or"
                " give it a place in ALLOWED and in the map of __init__.py"
            )

    @pytest.mark.parametrize(
        "path", modules(), ids=lambda path: path.relative_to(DASHBOARD).as_posix()
    )
    def test_each_part_imports_those_below_it_alone(self, path: Path):
        part = part_of(dotted(path))
        if part in ANY:
            return
        for line, name in imported(path):
            if name[:2] != ("claude_airlock", "dashboard") or not is_module(name):
                continue
            taken = part_of(name)
            assert taken in ALLOWED[part], (
                f"{path.relative_to(ROOT)}:{line}: {part} imports {'.'.join(name)},"
                f" of {taken}"
            )

    @pytest.mark.parametrize(
        "path", modules(), ids=lambda path: path.relative_to(DASHBOARD).as_posix()
    )
    def test_the_standard_library_alone_outside_the_container(self, path: Path):
        if part_of(dotted(path)) in CONTAINER:
            return
        allowed = sys.stdlib_module_names | {"__future__", "claude_airlock"}
        for line, name in imported(path):
            assert name[0] in allowed, (
                f"{path.relative_to(ROOT)}:{line}: imports {'.'.join(name)}"
            )

    def test_the_launchers_end_of_a_terminal_is_not_the_dashboards(self):
        # What the two say to each other is all they share: the container
        # has no way to the tmux of a session but the launcher's
        remote = ("claude_airlock", "remote")
        for path in modules():
            for line, name in imported(path):
                if name[:2] == remote and is_module(name):
                    assert name[2:] in ((), ("wire",)), (
                        f"{path.relative_to(ROOT)}:{line}: imports {'.'.join(name)}"
                    )
        for path in (PACKAGE / "remote").glob("*.py"):
            for line, name in imported(path):
                assert name[:2] != ("claude_airlock", "dashboard"), (
                    f"{path.relative_to(ROOT)}:{line}: imports {'.'.join(name)}"
                )

    def test_a_part_that_imports_one_it_may_not_is_found(self):
        # What the checks above read of a module of trace/ that imports one
        # of data/, by a name relative to it
        path = DASHBOARD / "trace" / "views.py"
        source = "from ..data import conversations\nfrom ...events import Event\n"
        names = [name for _, name in imported(path, source)]
        assert names[:2] == [
            ("claude_airlock", "dashboard", "data"),
            ("claude_airlock", "dashboard", "data", "conversations"),
        ]
        assert names[2:] == [
            ("claude_airlock", "events"),
            ("claude_airlock", "events", "Event"),
        ]
        assert part_of(names[1]) not in ALLOWED["trace"]
