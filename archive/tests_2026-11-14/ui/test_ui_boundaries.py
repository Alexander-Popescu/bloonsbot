"""The UI renders only from Observations: ``ui/render.py`` never imports ``bloonsim.match.state`` (directly or
through other bloonsim modules), and nothing in ``bloonsim.ui`` imports pygame at import time. (The same checks on
the archived app modules -- hud, app, human, dev -- went with them to archive/pygame_app/.)"""

from __future__ import annotations

import ast
import importlib
import sys
from pathlib import Path

import bloonsim

PKG_ROOT = Path(bloonsim.__file__).resolve().parent


def _module_file(name: str) -> Path | None:
    if name == "bloonsim":
        return PKG_ROOT / "__init__.py"
    rel = Path(*name.split(".")[1:])
    for cand in (PKG_ROOT / rel.with_suffix(".py"), PKG_ROOT / rel / "__init__.py"):
        if cand.is_file():
            return cand
    return None


def _is_type_checking(node: ast.If) -> bool:
    t = node.test
    return (isinstance(t, ast.Name) and t.id == "TYPE_CHECKING") or \
        (isinstance(t, ast.Attribute) and t.attr == "TYPE_CHECKING")


def _runtime_imports(name: str) -> set[str]:
    """bloonsim modules imported at import time by ``name``: module-level statements (inside ``if`` / ``try`` too)
    except ``if TYPE_CHECKING:`` blocks. Imports inside function and class bodies are the package's deliberate lazy
    links between layers (``bloonsim.fast.__init__``: "importing bloonsim.fast must not pull in the match layer")
    and run only when called, so they do not count."""
    path = _module_file(name)
    if path is None:
        return set()
    tree = ast.parse(path.read_text())
    out: set[str] = set()
    pkg = name if path.name == "__init__.py" else name.rsplit(".", 1)[0]

    def visit(node: ast.AST) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.If) and _is_type_checking(child):
                for sub in child.orelse:
                    visit(sub)
                continue
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                continue
            if isinstance(child, ast.Import):
                out.update(a.name for a in child.names if a.name.startswith("bloonsim"))
            elif isinstance(child, ast.ImportFrom):
                if child.level:
                    base = pkg.rsplit(".", child.level - 1)[0] if child.level > 1 else pkg
                    mod = f"{base}.{child.module}" if child.module else base
                else:
                    mod = child.module or ""
                if mod.startswith("bloonsim"):
                    out.add(mod)
                    for a in child.names:  # "from bloonsim.match import state"
                        if _module_file(f"{mod}.{a.name}") is not None:
                            out.add(f"{mod}.{a.name}")
            visit(child)

    visit(tree)
    # importing a.b.c also runs a/__init__ and a/b/__init__
    for m in list(out):
        parts = m.split(".")
        for i in range(1, len(parts)):
            out.add(".".join(parts[:i]))
    return out


def _closure(start: str) -> set[str]:
    seen, todo = set(), [start]
    while todo:
        m = todo.pop()
        if m in seen:
            continue
        seen.add(m)
        todo.extend(_runtime_imports(m) - seen)
    return seen


def test_render_never_imports_match_state():
    for mod in ("bloonsim.ui.render",):
        reached = _closure(mod)
        assert "bloonsim.match.state" not in reached, f"{mod} reaches bloonsim.match.state"
        assert "bloonsim.match.match" not in reached, f"{mod} reaches the Match"


def test_render_source_has_no_state_access():
    for f in ("render.py",):
        src = (PKG_ROOT / "ui" / f).read_text()
        assert "MatchState" not in src
        assert ".state." not in src  # no reach-through like match.state.players


def test_ui_modules_never_import_pygame_at_module_level():
    for name in ("bloonsim.ui.assets", "bloonsim.ui.render", "bloonsim.ui.catalog", "bloonsim.ui.overlay",
                 "bloonsim.ui.table"):
        importlib.import_module(name)
        tree = ast.parse(_module_file(name).read_text())
        top = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
        names = [a.name for n in top if isinstance(n, ast.Import) for a in n.names] + \
            [n.module or "" for n in top if isinstance(n, ast.ImportFrom)]
        assert not any(m.split(".")[0] == "pygame" for m in names), name
    assert sys.modules.get("bloonsim.ui.render") is not None
