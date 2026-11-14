"""Two plays of the ladder compared game by game (no game is played).

    tools/ladder.py same --a VID_A --b VID_B --round K [--loadout own]

``VID`` is a folder name under the ladder directory (``ladder.py run --out-version NAME`` writes there), or
``worktree`` (this tree's version id, ``ladder_lib.table._vid``). Every ``*.ladder.json`` of both
``out_dir(vid, loadout, K)`` folders is loaded, keyed by ``fid``. Printed: the number of games in each, the fids
present in only one; per common fid whether ``digest``, ``tier``, ``forks``, ``bot_actions``, the bot's snapshot at
T(K+1) (``snaps[K].bot``) and ``crash`` are equal; then the fids whose digest differs (both tiers, both fork counts,
the bot snapshot's lives / cash / income / towers of both), the fids whose digest is equal but whose fork count
differs, and the line ``same: N games compared, D digest differences, F fork-count-only differences``. Exit 0 always.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Sequence

FIELDS = ("digest", "tier", "forks", "bot_actions", "bot_snap", "crash")


def _load(folder: Path) -> dict[str, dict[str, Any]]:
    """``{fid: game}`` of every ``*.ladder.json`` in ``folder`` (unreadable files skipped with a line)."""
    out: dict[str, dict[str, Any]] = {}
    if not folder.is_dir():
        return out
    for f in sorted(folder.glob("*.ladder.json")):
        try:
            g = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            print(f"  unreadable {f}: {e}")
            continue
        out[str(g.get("fid") or f.name)] = g
    return out


def _bot_snap(g: dict[str, Any], k: int) -> Any:
    return ((g.get("snaps") or {}).get(str(int(k))) or {}).get("bot")


def _field(g: dict[str, Any], name: str, k: int) -> Any:
    return _bot_snap(g, k) if name == "bot_snap" else g.get(name)


def _snap_brief(s: Any) -> str:
    if not isinstance(s, dict):
        return "-"
    return f"lives {s.get('lives')} cash {s.get('cash')} income {s.get('income')} towers {s.get('towers')}"


def main_same(argv: Sequence[str] | None = None) -> int:
    """``ladder.py same``: compare two folders of ladder games of one round (module docstring)."""
    from ladder_lib.params import out_dir
    from ladder_lib.table import _vid

    ap = argparse.ArgumentParser(prog="tools/ladder.py same",
                                 description="Compare two plays of the ladder game by game (no game is played).")
    ap.add_argument("--a", required=True, help="a folder name under the ladder directory, or 'worktree'")
    ap.add_argument("--b", required=True, help="a folder name under the ladder directory, or 'worktree'")
    ap.add_argument("--round", type=int, required=True, dest="k")
    ap.add_argument("--loadout", default="own")
    a = ap.parse_args(list(argv) if argv is not None else None)
    va, vb = _vid(a.a), _vid(a.b)
    da, db = out_dir(va, a.loadout, a.k), out_dir(vb, a.loadout, a.k)
    ga, gb = _load(da), _load(db)
    print(f"same r{a.k} {a.loadout}: A {va} ({len(ga)} games, {da}); B {vb} ({len(gb)} games, {db})")
    only_a = sorted(set(ga) - set(gb))
    only_b = sorted(set(gb) - set(ga))
    print(f"only in A ({len(only_a)}): {' '.join(only_a) or '-'}")
    print(f"only in B ({len(only_b)}): {' '.join(only_b) or '-'}")
    common = [fid for fid in ga if fid in gb]
    digest_diff: list[str] = []
    forks_only: list[str] = []
    for fid in common:
        x, y = ga[fid], gb[fid]
        eq = {n: _field(x, n, a.k) == _field(y, n, a.k) for n in FIELDS}
        print(f"  {fid}: " + " ".join(f"{n} {'=' if v else 'DIFF'}" for n, v in eq.items()))
        if not eq["digest"]:
            digest_diff.append(fid)
        elif not eq["forks"]:
            forks_only.append(fid)
    print(f"digest differences ({len(digest_diff)}):")
    for fid in digest_diff:
        x, y = ga[fid], gb[fid]
        print(f"  {fid}: tier {x.get('tier')} / {y.get('tier')}; forks {x.get('forks')} / {y.get('forks')}")
        print(f"    A bot: {_snap_brief(_bot_snap(x, a.k))}")
        print(f"    B bot: {_snap_brief(_bot_snap(y, a.k))}")
    print(f"fork-count-only differences ({len(forks_only)}):")
    for fid in forks_only:
        print(f"  {fid}: forks {ga[fid].get('forks')} / {gb[fid].get('forks')}")
    print(f"same: {len(common)} games compared, {len(digest_diff)} digest differences, {len(forks_only)} "
          f"fork-count-only differences")
    return 0


__all__ = ["main_same"]
