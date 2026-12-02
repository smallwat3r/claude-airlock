"""What the comments and the docs say is where: a name said to be of a
file is defined in it, and a file named by its path is there. The code
points from one module to another in words (see OwnFiles of
sandbox/mounts/withheld.py), and nothing else says so when a module is
moved, renamed or split."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

from harness import ROOT

# What is read: the code, what the image is built from, the checks and
# the docs
PLACES = ("bin", "claude_airlock", "docker", "docs", "test", ".github")
ALONE = ("README.md", "Makefile", "pyproject.toml")
ENDINGS = (".py", ".md", ".sh", ".cfg", ".conf", ".yml", ".toml", ".Dockerfile")
# Not the launcher's own: what a feature of the image installs
PASSED_OVER = ("__pycache__", "node_modules")
# A name and the file it is said to be of, as in OwnFiles of withheld.py.
# The name as code writes one, with a capital, an underscore or a dot in
# it: not the first of a file's lines.
NAMED = re.compile(r"\b([A-Za-z_][\w.]*)\s+of\s+((?:[\w.-]+/)*[\w-]+\.py)\b")
AS_CODE = re.compile(r"[A-Z_.]")
# A file by its path from the checkout, the package or one of its parts.
# Not one of docs, which the examples of a project have too.
BY_PATH = re.compile(
    r"(?<![\w/.-])((?:claude_airlock|sandbox|recording|report|chat|bin|docker|test)"
    r"/(?:[\w.-]+/)*[\w-]+\.(?:py|sh|md|cfg|conf|txt|yml|Dockerfile))\b"
)
# A module by its name alone, as in see capture.py. Read in the code only:
# the checks and the docs name the files of the projects they tell of.
ALONE_NAMED = re.compile(r"(?<![\w/.*-])([A-Za-z_]\w*\.py)\b")
CODE = ("bin", "claude_airlock", "docker")
# Files of a project or of Python that the code tells of, none of them
# the launcher's
OF_OTHERS = frozenset(
    {"noxfile.py", "setup.py", "sitecustomize.py", "textwrap.py", "usercustomize.py"}
)
# A line that goes on in the next, in a comment or a docstring
WRAPPED = re.compile(r"\n[ \t]*(?:#[ \t]?)?")


def texts() -> Iterator[tuple[Path, str]]:
    """Each file that is read, with its text on one line."""
    found = [ROOT / name for name in ALONE]
    for place in PLACES:
        found += sorted(path for path in (ROOT / place).rglob("*") if path.is_file())
    for path in found:
        if set(path.parts) & set(PASSED_OVER):
            continue
        if path.name.endswith(ENDINGS) or path.parent.name == "bin":
            yield path, WRAPPED.sub(" ", path.read_text())


def files() -> list[str]:
    """Every file of the checkout that can be named, from its top."""
    return [
        str(path.relative_to(ROOT))
        for place in PLACES
        for path in (ROOT / place).rglob("*")
        if path.is_file()
    ]


def named_in(path: Path) -> set[str]:
    """The names a module defines: its functions and classes, those of
    its classes, and what it assigns to, an attribute by its own name."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            found.add(node.name)
            continue
        targets: list[ast.expr] = []
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        elif isinstance(node, ast.TypeAlias):
            targets = [node.name]
        for target in targets:
            for part in ast.walk(target):
                if isinstance(part, ast.Name):
                    found.add(part.id)
                elif isinstance(part, ast.Attribute):
                    found.add(part.attr)
    return found


def at_the_end_of(path: str, known: list[str]) -> list[str]:
    """The files a path names, which may start anywhere above them."""
    return [name for name in known if name == path or name.endswith("/" + path)]


class ReferencesTest:
    def test_a_name_said_to_be_of_a_file_is_defined_there(self):
        known = files()
        names: dict[str, set[str]] = {}
        wrong = []
        for path, text in texts():
            for name, where in NAMED.findall(text):
                if not AS_CODE.search(name):
                    continue
                there = at_the_end_of(where, known)
                for file in there:
                    if file not in names:
                        names[file] = named_in(ROOT / file)
                # Copier.look by both of its names
                parts = name.strip(".").split(".")
                if not any(set(parts) <= names[file] for file in there):
                    wrong.append(f"{path.relative_to(ROOT)}: {name} of {where}")
        assert not wrong, "\n".join(wrong)

    def test_a_module_named_alone_is_one_of_the_checkout(self):
        known = {Path(name).name for name in files()} | OF_OTHERS
        wrong = [
            f"{path.relative_to(ROOT)}: {name}"
            for path, text in texts()
            if path.relative_to(ROOT).parts[0] in CODE
            for name in ALONE_NAMED.findall(text)
            if name not in known
        ]
        assert not wrong, "\n".join(wrong)

    def test_a_file_named_by_its_path_is_there(self):
        known = files()
        wrong = [
            f"{path.relative_to(ROOT)}: {where}"
            for path, text in texts()
            for where in BY_PATH.findall(text)
            if not at_the_end_of(where, known)
        ]
        assert not wrong, "\n".join(wrong)
