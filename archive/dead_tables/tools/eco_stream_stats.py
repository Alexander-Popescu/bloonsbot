"""Pro eco-stream window RBE: the data behind ``power_policy.eco_stream_max_rbe`` (behaviours/pro.json).

For every pro player-match of the real-match dataset (``propos.select_records(rooms="pro")``, sends attributed,
the same records ``humanreact.fit_responses`` reads), the sends of one player toward the other, keyed by the tick
the wave first shows on the receiver's track (``head``, else ``arrive``, else the send tick + 1, as
``dataset_tables.rush_events``). At every distinct such tick the trailing reaction window
(``ReactionPolicy``: waves first seen in ``[t - span, t]``, span = ``window_s`` 8 s = 480 ticks) is one sample:
its RBE (``reactions.send_rbe``, quantity x bloon RBE, summed) and whether every wave is a plain eco group
(``reactions.ECO_GROUP_SETS``, no camo / regrow flag). Quantiles of the pure-eco and of the other windows go to
``bloonsim/decision/eco_stream.json``.

    python3 -I tools/venv_run.py <repo> tools/eco_stream_stats.py [--dataset DIR] [--out FILE]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

OUT = REPO / "bloonsim" / "decision" / "eco_stream.json"
WINDOW_TICKS = 480
QS = (0.5, 0.9, 0.95, 0.99)


def quantile(xs: list[int], q: float) -> int:
    """Nearest-rank quantile of the sorted list ``xs`` (0 when empty)."""
    if not xs:
        return 0
    i = min(len(xs) - 1, max(0, int(-(-q * len(xs) // 1)) - 1))
    return int(xs[i])


def summary(xs: list[int]) -> dict[str, int]:
    s = sorted(xs)
    out = {f"p{int(round(q * 100))}": quantile(s, q) for q in QS}
    out["max"] = int(s[-1]) if s else 0
    out["n"] = len(s)
    return out


def windows(rec: dict, gd, eco_sets: frozenset, send_rbe) -> tuple[list[int], list[int], int]:
    """(pure-eco window RBEs, other window RBEs, unknown sets skipped) of one match, both senders."""
    eco: list[int] = []
    other: list[int] = []
    unknown = 0
    for p in (0, 1):
        waves = []
        for s in rec["sends"]:
            if s["p"] != p:
                continue
            t = s["head"] if s.get("head") is not None else (s["arrive"] if s.get("arrive") is not None
                                                              else s["tick"] + 1)
            name = str(s["bloonset"])
            try:
                rbe = send_rbe(gd, name)
            except KeyError:
                unknown += 1
                continue
            plain = name in eco_sets and not s.get("camo") and not s.get("regen")
            waves.append((int(t), int(rbe), plain))
        waves.sort()
        lo = 0
        for i, (t, _, _) in enumerate(waves):
            if i + 1 < len(waves) and waves[i + 1][0] == t:
                continue  # one sample per distinct tick, after every wave of that tick
            while waves[lo][0] < t - WINDOW_TICKS:
                lo += 1
            w = waves[lo:i + 1]
            tot = sum(x[1] for x in w)
            (eco if all(x[2] for x in w) else other).append(tot)
    return eco, other, unknown


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dataset", default=None)
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args(argv)
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision.reactions import ECO_GROUP_SETS, send_rbe
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import dataset_tables as DT
    from bloonsim.trace.propos import select_records

    ds = Path(a.dataset).expanduser().resolve() if a.dataset else DS.default_dataset_dir()
    sel, _ = select_records(DS.load_matches(ds), "pro")
    sel = [r for r in sel if DT.sends_attributed(r)]
    gd = load_game_data()
    eco: list[int] = []
    other: list[int] = []
    unknown = 0
    eco_matches = 0
    for r in sel:
        e, o, u = windows(r, gd, ECO_GROUP_SETS, send_rbe)
        eco += e
        other += o
        unknown += u
        eco_matches += bool(e)
    data = {
        "schema": "eco_stream/1",
        "method": ("pro rooms (propos.select_records rooms='pro', sends attributed); per sender, waves keyed by the "
                   "tick first seen on the receiver's track (head / arrive / tick+1); one sample per distinct tick: "
                   f"the trailing window [t-{WINDOW_TICKS}, t] (ReactionPolicy window_s 8 s), RBE = sum of "
                   "reactions.send_rbe; pure eco = every wave in reactions.ECO_GROUP_SETS without camo / regen; "
                   "nearest-rank quantiles; no sampling (every match)"),
        "dataset": str(ds.name),
        "window_ticks": WINDOW_TICKS,
        "matches": len(sel),
        "player_matches": 2 * len(sel),
        "matches_with_eco_windows": eco_matches,
        "unknown_sends_skipped": unknown,
        "eco_groups": sorted(ECO_GROUP_SETS),
        "pure_eco": summary(eco),
        "other": summary(other),
    }
    Path(a.out).write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(data, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
