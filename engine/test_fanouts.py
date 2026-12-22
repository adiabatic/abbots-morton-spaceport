"""Tests for the fan-out list (`engine/tools/fanouts.py`): every name it gives resolves in the tree, and nothing that starts a fan-out, sizes one or states its width is missing from it. The tree is read with `ast`, never imported."""

from __future__ import annotations

import ast
import os
import re
from collections.abc import Iterator
from functools import cache
from pathlib import Path

from engine.tools import fanouts

ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOTS = ("conftest.py", "engine", "tools")
SKIPPED_DIRS = frozenset(
    {"kernel-rs", "sweep-rs", "build-rs", "spec-rs", "out", "__pycache__", "node_modules"}
)
POOL_CALLS = frozenset({"ThreadPoolExecutor", "ProcessPoolExecutor", "Pool", "Semaphore", "BoundedSemaphore"})
WIDTH_KEYWORDS = ("max_workers", "processes", "value")
WIDTH_VARIABLE = re.compile(r"AMS_[A-Z0-9_]+_(?:THREADS|JOBS)")
BYTES_CONSTANT = re.compile(r"[A-Z][A-Z0-9_]*_BYTES")
MAKE_TARGET = re.compile(r"^([A-Za-z0-9_.-]+):")


@cache
def _parsed(source: str) -> ast.Module:
    return ast.parse(source)


def _sources() -> dict[str, ast.Module]:
    """Every Python file the tree runs outside its tests, by repo-relative path. Each call reads them all, so every test's recorded input closure names them; only the parse is kept (`_parsed`)."""
    paths: list[Path] = []
    for top in SOURCE_ROOTS:
        start = ROOT / top
        if start.is_file():
            paths.append(start)
            continue
        for directory, subdirectories, files in os.walk(start):
            subdirectories[:] = sorted(
                d for d in subdirectories if d not in SKIPPED_DIRS and not d.startswith(".")
            )
            paths.extend(
                Path(directory) / name
                for name in sorted(files)
                if name.endswith(".py") and not name.startswith("test_")
            )
    return {path.relative_to(ROOT).as_posix(): _parsed(path.read_text(encoding="utf-8")) for path in paths}


def _makefile() -> list[str]:
    return (ROOT / "Makefile").read_text(encoding="utf-8").splitlines()


def _named(body: list[ast.stmt], name: str) -> ast.AST | None:
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == name:
            return node
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == name for t in node.targets
        ):
            return node
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == name:
            return node
    return None


def _resolves(site: str) -> bool:
    path, _, qualname = site.partition(":")
    if path == "Makefile":
        return qualname in _xargs_targets()
    module = _sources().get(path)
    if module is None:
        return False
    node: ast.AST | None = module
    for part in qualname.split("."):
        body = getattr(node, "body", None)
        node = _named(body, part) if isinstance(body, list) else None
        if node is None:
            return False
    return True


def _string_constants(module: ast.AST) -> Iterator[str]:
    for node in ast.walk(module):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.value


class _PoolSites(ast.NodeVisitor):
    """Collect `<path>:<qualified name>` for each executor or semaphore started at a width other than a literal one."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.scope: list[str] = []
        self.sites: set[str] = set()

    def _enter(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> None:
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = _enter

    def visit_Call(self, node: ast.Call) -> None:
        callee = node.func
        name = (
            callee.attr
            if isinstance(callee, ast.Attribute)
            else callee.id if isinstance(callee, ast.Name) else None
        )
        if name in POOL_CALLS:
            widths = [
                keyword.value for keyword in node.keywords if keyword.arg in WIDTH_KEYWORDS
            ] or node.args[:1]
            serial = bool(widths) and isinstance(widths[0], ast.Constant) and widths[0].value == 1
            if not serial:
                self.sites.add(f"{self.path}:{'.'.join(self.scope)}")
        self.generic_visit(node)


def _xargs_targets() -> frozenset[str]:
    targets: set[str] = set()
    target = ""
    for line in _makefile():
        if match := MAKE_TARGET.match(line):
            target = match.group(1)
        elif "xargs" in line and re.search(r"\s-P\b", line):
            targets.add(target)
    return frozenset(targets)


def _registered(field: str) -> set[str]:
    return {name for fanout in fanouts.FANOUTS for name in getattr(fanout, field)}


def test_every_site_and_constant_the_list_names_resolves():
    """A removed or renamed function, pool or constant fails here, so the list never names one the tree has lost."""
    names = (
        _registered("width")
        | _registered("pools")
        | _registered("constants")
        | set(fanouts.OTHER_BYTES_CONSTANTS)
    )
    assert sorted(name for name in names if not _resolves(name)) == []


def test_every_variable_and_flag_the_list_names_is_one_the_code_reads():
    """Each variable is a string the code names whole, as `os.environ.get` or a constant it reads through does, and each flag a string its argument parser's file names."""
    named = {value for module in _sources().values() for value in _string_constants(module)}
    variables = _registered("overrides") | _registered("moves")
    assert sorted(variable for variable in variables if variable not in named) == []
    missing = []
    for flag in _registered("flags"):
        path, _, option = flag.partition(" ")
        module = _sources().get(path)
        if module is None or option not in set(_string_constants(module)):
            missing.append(flag)
    assert missing == []


def test_every_pool_the_tree_starts_is_listed():
    """Each executor or semaphore the tree starts at a width other than a literal one, and each `xargs -P` in the Makefile, is a pool of some fan-out, and every pool the list names still starts one there."""
    found: set[str] = set(f"Makefile:{target}" for target in _xargs_targets())
    for path, module in _sources().items():
        visitor = _PoolSites(path)
        visitor.visit(module)
        found |= visitor.sites
    assert sorted(found - _registered("pools")) == []
    assert sorted(_registered("pools") - found) == []


def test_every_bytes_constant_is_a_width_term_or_named_as_none():
    """A new module-level `*_BYTES` constant fails here until the list books a fan-out's width by it or says what it bounds instead."""
    found = {
        f"{path}:{target.id}"
        for path, module in _sources().items()
        for node in module.body
        if isinstance(node, (ast.Assign, ast.AnnAssign))
        for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
        if isinstance(target, ast.Name) and BYTES_CONSTANT.fullmatch(target.id)
    }
    listed = _registered("constants") | set(fanouts.OTHER_BYTES_CONSTANTS)
    assert sorted(found - listed) == []
    assert not _registered("constants") & set(fanouts.OTHER_BYTES_CONSTANTS)


def test_every_width_variable_the_code_reads_is_listed():
    """A new `AMS_*_THREADS` or `AMS_*_JOBS` variable, named whole in the code or the Makefile, fails here until a fan-out lists it."""
    named = {
        value
        for module in _sources().values()
        for value in _string_constants(module)
        if WIDTH_VARIABLE.fullmatch(value)
    }
    named |= {match for line in _makefile() for match in WIDTH_VARIABLE.findall(line)}
    assert sorted(named - _registered("overrides")) == []


def test_the_printed_list_names_every_fanout(capsys):
    assert fanouts.main() == 0
    printed = capsys.readouterr().out
    assert all(fanout.name in printed for fanout in fanouts.FANOUTS)
    assert all(site in printed for fanout in fanouts.FANOUTS for site in fanout.width + fanout.overrides)
