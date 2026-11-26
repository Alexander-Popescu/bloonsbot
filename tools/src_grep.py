"""src_grep.py REGEX [root ...]: file:line:text of every match in the .py/.cpp/.h files under the roots (default bloonsim)."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
rx = re.compile(sys.argv[1])
for r in sys.argv[2:] or ["bloonsim"]:
    for p in sorted((ROOT / r).rglob("*")) if (ROOT / r).is_dir() else [ROOT / r]:
        if p.suffix in (".py", ".cpp", ".h", ".md", ".tsv", ".txt", ".c") and p.is_file():
            for i, s in enumerate(p.read_text(errors="replace").splitlines(), 1):
                if rx.search(s):
                    print(f"{p.relative_to(ROOT) if p.is_relative_to(ROOT) else p}:{i}: {s.strip()[:220]}")
