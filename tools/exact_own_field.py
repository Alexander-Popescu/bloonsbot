"""The exactness gate for our own field: the bot's recorded matches replayed in the simulator, our field compared.

  exact_own_field.py SESSION_DIR_OR_TRACE... [--json OUT] [--max-ticks N]

Per trace (a session folder means every ``traces/validation/*.btrace`` in it): the trace's derived inputs
(``trace.dataset.derive``: the opponent's sends enter our field at the tick its frames show them in our sent queue)
replayed with ``trace.diff.run_diff`` (``scan``; the replay config of ``dataset.replay_config``) next to the frames.
Our slot is the recording client's (``match.local_slot``); the other field is a network mirror and is not judged.
Printed per trace: rounds played; lives lost real / sim per round (bucketed by the real frame's round); the lives
timeline (every compared frame: reproduced, or the first tick where the lives differ); at every real round end our
lives and cash real / sim; per round the frames where the bloons alive on our field by type differ (and the first);
the first gameplay divergence on our field (tick, round, field, real / sim, entity) and the next distinct ones;
the inputs the sim refused; the frame gaps of our slot (ticks with no frame). Totals: matches whose lives timeline
is reproduced, mean |lives lost real - sim| per round.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

#: the first distinct divergences printed after the first one
SHOW = 6
#: fields of the scan that are not gameplay (labels of the comparison, not state)
NOT_GAMEPLAY = ("timers",)


def traces_of(paths: list[str]) -> list[Path]:
    out: list[Path] = []
    for p in map(Path, paths):
        if p.is_dir():
            out += sorted((p / "traces" / "validation").glob("*.btrace"))
        elif p.suffix == ".btrace":
            out.append(p)
    return out


def gate(path: Path, max_ticks: int | None = None) -> dict[str, Any]:
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import diff as D
    from bloonsim.trace import inputs as I
    from bloonsim.trace.view import Names

    ctx = DS.open_context(path)
    tr = ctx.trace
    slot = ctx.local_slot if ctx.local_slot is not None else int((tr.match or {}).get("local_slot", 0) or 0)
    acts, _ = DS.derive(ctx)
    ign = list(ctx.ignore)
    rows: dict[int, dict[str, Any]] = {}  # real round -> stats
    st: dict[str, Any] = {"lives_first": None, "prev": None, "ticks": [], "bloon_first": {}, "over": None,
                          "held": 0}

    def frames():
        """The trace's frames; notes the real game over: the first frame whose ``over2`` (the end-of-match flag,
        ``live.run``) rises. The game stops processing the match there: later frames are not compared."""
        was: dict[int, bool] = {}
        held = I.HeldFrames(ctx.local_slot)
        for fr in tr.frames():
            st["held"] = held.feed(fr)
            o = bool(fr.frame.get("over2"))
            if o and was.get(fr.slot) is False and st["over"] is None:
                st["over"] = fr.tick
            was[fr.slot] = o
            yield fr

    def observe(t: int, s: int, real: dict[str, Any], sim: dict[str, Any]) -> None:
        if s != slot or (st["over"] is not None and t >= st["over"]):
            return
        st["ticks"].append(t)
        rr, sr = real["round"], sim["round"]
        rnd = int(rr.get("round") or 0)
        lr, ls = real["player"]["lives"], sim["player"]["lives"]
        row = rows.setdefault(rnd, {"round": rnd, "t0": t, "lost": [0, 0], "bloon_diff": 0,
                                    "frames": 0, "end": None})
        row["frames"] += 1
        prev = st["prev"]
        if prev is not None:
            row["lost"][0] += max(0, int(prev[0]) - int(lr))
            row["lost"][1] += max(0, int(prev[1]) - int(ls))
        # the round's end values: its last frame (the next round's first frame replaces nothing)
        row["end"] = {"tick": t, "lives": (lr, ls), "cash": (real["player"]["cash"], sim["player"]["cash"]),
                      "sim_round": sr.get("round")}
        st["prev"] = (lr, ls)
        if lr != ls and st["lives_first"] is None:
            st["lives_first"] = {"tick": t, "round": rnd, "real": lr, "sim": ls}
        cr = Counter(b["type"] for b in real["bloons"])
        cs = Counter(b["type"] for b in sim["bloons"])
        if cr != cs:
            row["bloon_diff"] += 1
            if rnd not in st["bloon_first"]:
                d = {k: (cr.get(k, 0), cs.get(k, 0)) for k in sorted(set(cr) | set(cs)) if cr.get(k) != cs.get(k)}
                st["bloon_first"][rnd] = {"tick": t, "diff": d}

    cfg = DS.replay_config(ctx)
    seed = None
    if any("CobraMonkey" in lo.towers for lo in cfg.loadouts):
        # [trace-seed] the round seed a Cobra's bloon adjustments read is not in a trace: solved from them
        from bloonsim.trace.round_seed import solve_from_trace

        seed, _note = solve_from_trace(cfg, ctx.gd, acts, tr.frames, offset=ctx.offset, tower_ref=I.REF_ORDINAL,
                                       max_ticks=max_ticks)
    rep = D.run_diff(frames(), lambda: Names.of_trace(tr), ctx.gd, cfg, acts,
                     offset=ctx.offset, tol=1e-5, ignore=ign, max_ticks=max_ticks, xform=None,
                     sim_xform=D.rect_inverse_xform(tr.match) if ctx.xform else None, scan=True, observe=observe,
                     round_seed=seed)
    over = st["over"]
    ours = sorted((e for e in rep.scan.values() if e.slot == slot and not e.first.generic.startswith(NOT_GAMEPLAY)
                   and (over is None or e.tick < over)), key=lambda e: e.tick)
    ticks = st["ticks"]
    gaps = [(a, b) for a, b in zip(ticks, ticks[1:]) if b - a > 1]
    starts = sorted((row["t0"], r) for r, row in rows.items())

    def round_at(t: int) -> int:
        return next((r for t0, r in reversed(starts) if t0 <= t), 0)

    divs = [{"tick": e.tick, "round": round_at(e.tick), "field": e.first.path, "real": e.first.real,
             "sim": e.first.sim, "label": e.first.label, "count": e.count} for e in ours[:SHOW + 1]]
    rejected = list(rep.rejected)
    end = next((n for n in rep.notes if n.startswith("sim ended")), None)
    per = [rows[r] for r in sorted(rows) if r > 0]
    return {"trace": path.name, "session": path.parents[2].name if len(path.parents) > 2 else "", "slot": slot,
            "map": ctx.map_name, "client": ctx.local_slot is not None, "rounds": max(rows) if rows else 0,
            "per_round": per, "lives_first": st["lives_first"], "divergences": divs, "rejected": rejected,
            "gaps": gaps, "frames": len(ticks), "ended": end, "over": over, "held": st["held"], "bloon_first": st["bloon_first"],
            "lives_reproduced": st["lives_first"] is None, "last_tick": rep.last_tick}


def _v(x: Any) -> str:
    if isinstance(x, float):
        return f"{x:.6g}"
    return str(x)


def report(r: dict[str, Any]) -> list[str]:
    L = [f"## {r['session']} / {r['trace']} (map {r['map']}, our slot {r['slot']}, "
         f"{'client' if r['client'] else 'offline'}): rounds {r['rounds']}, frames {r['frames']} to t{r['last_tick']}"]
    lf = r["lives_first"]
    L.append("lives timeline: " + ("reproduced" if lf is None else
                                   f"first difference t{lf['tick']} round {lf['round']}: real {lf['real']} sim {lf['sim']}"))
    L.append(f"real game over (over2): {'t' + str(r['over']) if r['over'] is not None else 'none in the trace'}; "
             + (r["ended"] or "the sim's match did not end"))
    L.append("| round | lost real | lost sim | end tick | lives real/sim | cash real/sim | bloon-type frames differ |")
    L.append("|---|---|---|---|---|---|---|")
    for p in r["per_round"]:
        e = p["end"] or {}
        lv = e.get("lives")
        cs = e.get("cash")
        sr = e.get("sim_round")
        L.append(f"| {p['round']} | {p['lost'][0]} | {p['lost'][1]} | {e.get('tick', '-')}"
                 f"{'' if sr == p['round'] else f' (sim round {sr})'} | "
                 f"{'-' if lv is None else f'{lv[0]}/{lv[1]}'} | "
                 f"{'-' if cs is None else f'{_v(cs[0])}/{_v(cs[1])}'} | {p['bloon_diff']}/{p['frames']} |")
    for rnd, b in sorted(r["bloon_first"].items())[:3]:
        L.append(f"first bloon-type difference round {rnd}: t{b['tick']} " +
                 ", ".join(f"{k} {a}/{s}" for k, (a, s) in b["diff"].items()))
    if r["divergences"]:
        L.append("divergences on our field (first occurrence per field and entity types):")
        for d in r["divergences"]:
            L.append(f"  t{d['tick']} r{d['round']} {d['field']}: real {_v(d['real'])} sim {_v(d['sim'])} [{d['label']}] n={d['count']}")
    else:
        L.append("no divergence on our field")
    if r["rejected"]:
        L.append(f"inputs refused by the sim ({len(r['rejected'])}):")
        L += [f"  {x}" for x in r["rejected"][:8]]
    if r["gaps"]:
        L.append(f"frame gaps on our slot: {len(r['gaps'])} (first {r['gaps'][:5]})")
    if r["held"]:
        L.append(f"held frames (the game did not step, the sim holds too): {r['held']}")
    return L


def totals(rs: list[dict[str, Any]]) -> list[str]:
    diffs = [abs(p["lost"][0] - p["lost"][1]) for r in rs for p in r["per_round"]]
    ok = sum(1 for r in rs if r["lives_reproduced"])
    mean = sum(diffs) / len(diffs) if diffs else 0.0
    return [f"TOTAL: {len(rs)} traces; lives timeline reproduced exactly {ok} of {len(rs)}; "
            f"mean |lives lost real - sim| per round {mean:.3f} over {len(diffs)} rounds"]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--json")
    ap.add_argument("--max-ticks", type=int)
    a = ap.parse_args(argv)
    rs = []
    for p in traces_of(a.paths):
        try:
            r = gate(p, a.max_ticks)
        except Exception as e:  # one broken trace does not stop the gate
            print(f"## {p}: ERROR {type(e).__name__}: {e}", flush=True)
            continue
        rs.append(r)
        print("\n".join(report(r)), "", sep="\n", flush=True)
    print("\n".join(totals(rs)))
    if a.json:
        Path(a.json).write_text(json.dumps(rs, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
