"""Which 6.24 data files set a JSON key, and to what: the evidence for "reachable in 6.24 data" in a port note.

    data_keys.py <folder under the JSON root> [KEY ...]

With keys: per key, the distinct values (at most 80 shown) and every file that sets it. Without keys: every key of the
folder's files with the number of files that set it. Keys are matched at any depth; `--values` prints only the
values line per key; `KEY=VALUE` lists the files (and paths in them) where KEY holds that value.
"""
from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bloonsim.data import jsonc  # noqa: E402
from bloonsim.data.locate import find_game_data_root  # noqa: E402


def walk(o, out, path=""):
    if isinstance(o, dict):
        for k, v in o.items():
            out.append((k, v, path))
            walk(v, out, path + "/" + k)
    elif isinstance(o, list):
        for x in o:
            walk(x, out, path + "[]")


def main() -> None:
    only_values = "--values" in sys.argv
    folder, keys = sys.argv[1], {k for k in sys.argv[2:] if k != "--values"}
    root = find_game_data_root() / folder
    hits = defaultdict(lambda: defaultdict(set))
    for p in sorted(q for q in root.rglob("*") if q.is_file() and q.suffix != ".png"):
        try:
            data = jsonc.load(p)
        except Exception:
            continue
        found = []
        walk(data, found)
        for k, v, at in found:
            kv = f"{k}={v}"  # KEY=VALUE: only the files where KEY holds that (str) value
            if kv in keys:
                hits[kv][str(p.relative_to(root))].add(at)
            elif not keys or k in keys:
                hits[k][str(p.relative_to(root))].add(repr(v)[:60])
    for k in sorted(hits):
        files = hits[k]
        if not keys:
            print(f"{k}\t{len(files)}")
            continue
        vals = sorted({v for s in files.values() for v in s})
        print(f"{k}: {len(files)} files; values {vals[:80]}{' ...' if len(vals) > 80 else ''}")
        for f in [] if only_values else sorted(files):
            print(f"  {f}: {sorted(files[f])[:6]}")
    for k in sorted(keys - set(hits)):
        print(f"{k}: no file")


if __name__ == "__main__":
    main()
