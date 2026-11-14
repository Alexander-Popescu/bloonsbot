"""Python files no entry point reaches by import: ``run tools/unused.py [--entries a.py,b.py] [--roots bloonsim,tools]``.

Static (``ast``): imports, relative imports, and string constants that name a module (``importlib``). The default
entries are the bot's ways in: the smoke check, the ladder and its subcommands, the league, the build, the live bot,
the headless match, the harvester and the engine checks.
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENTRIES = ["tools/smoke.py", "tools/ladder.py", "tools/league.py", "tools/build_core.py", "tools/scan.py",
           "tools/venv_run.py", "bloonsim/live/run.py", "bloonsim/__main__.py", "bloonsim/btv/__main__.py",
           "tests/test_smoke.py", "tests/conformance", "tests/fast"]
MOD = re.compile(r"^[a-z_][a-z0-9_]*(\.[a-z_][a-z0-9_]*)+$")


def files(rel: str) -> list[Path]:
    p = ROOT / rel
    return sorted(p.rglob("*.py")) if p.is_dir() else [p]


def resolve(name: str, bases: list[Path]) -> list[Path]:
    """The files a dotted name stands for (each package's ``__init__`` on the way, the module itself)."""
    out = []
    for base in bases:
        parts = name.split(".")
        for i in range(1, len(parts) + 1):
            d = base.joinpath(*parts[:i])
            for f in (d / "__init__.py", d.with_suffix(".py")):
                if f.is_file():
                    out.append(f)
    return out


def imports(f: Path) -> set[Path]:
    try:
        tree = ast.parse(f.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError):
        return set()
    bases = [ROOT, ROOT / "tools", f.parent]
    names: set[str] = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            names.update(a.name for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            pkg = f.parent
            for _ in range(max(0, n.level - 1)):
                pkg = pkg.parent
            mod = ".".join([*pkg.relative_to(ROOT).parts, *([n.module] if n.module else [])]) if n.level else n.module
            names.add(mod)
            names.update(f"{mod}.{a.name}" for a in n.names)
        elif isinstance(n, ast.Constant) and isinstance(n.value, str):
            s = n.value.split(":")[0]
            if MOD.match(s) or s.isidentifier():
                names.update((s, f"ladder_lib.{s}", f"bloonsim.{s}"))
    return {p for nm in names if nm for p in resolve(nm, bases)}


def main(argv: list[str]) -> int:
    opt = dict(zip(argv[::2], argv[1::2]))
    entries = opt["--entries"].split(",") if "--entries" in opt else ENTRIES
    roots = opt.get("--roots", "bloonsim,tools,tests").split(",")
    seen: set[Path] = set()
    todo = [f for e in entries for f in files(e)]
    while todo:
        f = todo.pop()
        if f in seen or not f.is_file():
            continue
        seen.add(f)
        todo.extend(imports(f) - seen)
    total = 0
    for r in roots:
        for f in files(r):
            if f not in seen and "/wt/" not in str(f.relative_to(ROOT).as_posix()):
                n = len(f.read_text(encoding="utf-8", errors="replace").splitlines())
                total += n
                print(f"{n:6d} {f.relative_to(ROOT)}")
    print(f"{total:6d} lines unreachable from {len(entries)} entries ({len(seen)} files reached)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
