"""Two versions on the ladder (``ROUND_LADDER.md`` §2.7, brief L2 item 6).

    tools/ladder.py diff --version V --against W --round K [--loadout own]

Judges both versions' round-K games on disk (rounds 1..K each) and lists, per round, the fixtures whose verdict
(the failed tests) or measure (lives, income, liquid, farm rate, hold1 lives lost at the end of the round) moved
from W to V. "Rounds 1..K-1 did not move" is read from the counts line of each round. No game is played.
"""

from __future__ import annotations

import argparse
from typing import Any, Mapping, Sequence

#: the measure compared, with the change that counts as moved
MEASURE = (("lives", 0.5), ("income", 0.5), ("liquid", 1.0), ("farm_rate", 0.5), ("hold1", 0.5))


def _moved(a: Mapping[str, Any], b: Mapping[str, Any]) -> list[str]:
    out = []
    if sorted(a.get("failed") or []) != sorted(b.get("failed") or []):
        out.append(f"verdict {','.join(b.get('failed') or []) or 'pass'} -> {','.join(a.get('failed') or []) or 'pass'}")
    A, B = a.get("B") or {}, b.get("B") or {}
    for key, eps in MEASURE:
        x, y = A.get(key), B.get(key)
        if x is None and y is None:
            continue
        if x is None or y is None or abs(float(x) - float(y)) > eps:
            out.append(f"{key} {y} -> {x}")
    return out


def main_diff(argv: Sequence[str] | None = None) -> int:
    from ladder_lib.params import LadderParams
    from ladder_lib.table import Context, _vid, judge_all, load_games, load_refs

    ap = argparse.ArgumentParser(prog="tools/ladder.py diff", description="Fixtures that moved between versions.")
    ap.add_argument("--version", required=True, help="the new version V")
    ap.add_argument("--against", required=True, help="the old version W")
    ap.add_argument("--round", type=int, required=True, dest="k")
    ap.add_argument("--loadout", default="own", choices=("own", "pro"))
    ap.add_argument("--core", default=None, help="with --version worktree: RuleCoreV2 fields (JSON object or file)")
    ap.add_argument("--against-core", default=None, help="the same for --against worktree")
    a = ap.parse_args(list(argv) if argv is not None else None)
    v, w = _vid(a.version, a.core), _vid(a.against, a.against_core)
    gv, gw = load_games(v, a.loadout, a.k), load_games(w, a.loadout, a.k)
    refs = load_refs(list(gv) + list(gw))
    ctx = Context(refs)
    params = LadderParams()
    print(f"diff {v} against {w}, rounds 1..{a.k} ({a.loadout}): {len(gv)} / {len(gw)} games")
    shas = [{str(g.get("fid")): (str(g.get("map")), g.get("plan_sha256")) for g in gs} for gs in (gv, gw)]
    other = sorted({shas[0][f][0] for f in set(shas[0]) & set(shas[1]) if shas[0][f][1] != shas[1][f][1]})
    if other:
        print(f"WARNING: the two versions played different plan files (plan_sha256) on {', '.join(other)}")
    for j in range(1, int(a.k) + 1):
        jv = {x["fid"]: x for x in judge_all(gv, refs, ctx, params, j)}
        jw = {x["fid"]: x for x in judge_all(gw, refs, ctx, params, j)}
        both = sorted(set(jv) & set(jw))
        moved = [(f, _moved(jv[f], jw[f])) for f in both]
        moved = [(f, m) for f, m in moved if m]
        better = sum(1 for f in both if jw[f]["fail"] and not jv[f]["fail"])
        worse = sum(1 for f in both if jv[f]["fail"] and not jw[f]["fail"])
        print(f"round {j}: {len(both)} fixtures in both; moved {len(moved)}; newly passing {better}; newly failing "
              f"{worse}; only in V {len(set(jv) - set(jw))}, only in W {len(set(jw) - set(jv))}")
        for f, m in moved:
            print(f"  {f}: {'; '.join(m)}")
    return 0


__all__ = ["main_diff"]
