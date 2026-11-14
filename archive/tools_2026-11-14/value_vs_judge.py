"""Round 8 item 2: the core's value of a line against the ladder judge's measure of it, from one root.

Plays the fixture's game (its own process, ``PYTHONHASHSEED=0``) to the first decision at or after ``--root``; at that
root it forks, with the core's own line machinery (the root's ``DefenceLab`` openings: the line policy with its
continuation, the reaction, his stream and his side's policy), the stored search line(s) of the root
(``stored:search_lines``), wait, and the line the core chose, each to the judge's tick T(k+2) (the start of round
k+2, ``k`` the search entry's round; the core's own horizon is round ``rnd + line_horizon_rounds``). It prints side by
side

* the judge's measure of each fork's end (``tools/ladder_lib/table.py``: ``_fw`` of liquid, income and farm rate over
  the near horizon (``NEAR_ROUNDS``) and to the expected game end, ``W = FW + life_price(k) x lives``), and the search
  file's own vector for the line (lives, FW near, FW end);
* the core's reading of the same option at that root (``V``; the natural row's W_me / W_him split into liquid, income
  tail, power uses and the lives value; the scenarios' weight and their mean).

    python tools/value_vs_judge.py --fixture DUDOFVR/1#0 [--root 0]
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


def child(a: argparse.Namespace) -> int:
    from bloonsim.decision_core import rules as RU
    from bloonsim.decision_core import value as V
    from bloonsim.decision_core.options import WAIT_KEY
    from bloonsim.fork import forker as F
    from bloonsim.lab import defence as D
    from bloonsim.league import game as G
    from bloonsim.league import pool as P
    from bloonsim.league import row as R
    from ladder_lib.params import LadderParams
    from ladder_lib.ref import load_ref
    from ladder_lib.table import Context, _fw
    from value_terms import side_terms

    seen: dict = {"g": None, "lab": None, "done": False}
    orig_sub = D.DefenceLab._submit_openings

    def submit(self, g, *args, **kw):
        out = orig_sub(self, g, *args, **kw)
        if int(g.tick) <= int(a.root) or seen["g"] is None:
            seen["g"], seen["lab"] = g, self
        return out

    D.DefenceLab._submit_openings = submit
    cap: dict = {"on": False, "ms": None}
    orig_read = F.read_side

    def read_side(ms, side, gd, *, start, death_tick=None):
        if cap["on"]:
            cap["ms"] = ms
        return orig_read(ms, side, gd, start=start, death_tick=death_tick)

    F.read_side = read_side
    pool = P.load_pool()
    fid = str(a.fixture)
    fixture = dict(P.fixture(pool, fid))
    fixture["dataset"] = (pool.get("dataset") or {}).get("path")
    fixture["opp_kind"] = R.opp_kind_of_fixture(fixture)
    fixture.setdefault("seat", R.seat_of_fid(fid))
    mid = fid.split("/")[0]
    ref = load_ref(mid)
    ctx = Context({mid: ref} if ref else {})
    lp = LadderParams()
    orig_dec = RU.RuleCoreV2.decide

    def compare(core, d, kw) -> None:
        g, lab = seen["g"], seen["lab"]
        gd = lab.gd
        me = int(g.me)
        rnd = int(g.rnd)
        chosen = None if d is None or d.kind == "hold" else str(d.id).split(":", 1)[1]
        keys = [k for k in g.openings if ":search_lines:" in str(k)]
        kk = int(a.k) if a.k is not None else max(1, rnd)
        T_end_round = kk + 2
        print(f"\n== root t{g.tick} r{rnd} me {me}: judge k {kk} (T({T_end_round})), core horizon "
              f"{getattr(lab, 'line_horizon_rounds', '?')} rounds; chosen {chosen}; search keys {keys}")
        vp = getattr(lab, "line_value_params", None) or V.ValueParams()
        price = float(lp.life_price(kk))
        # round 10 decision C: extra openings by key substring (e.g. "eco:send:Red"), and the ranking at the end
        extra = [k for s in (x for x in str(a.keys or "").split(",") if x) for k in g.openings if s in str(k)]
        if a.keys and not extra:
            print(f"  --keys {a.keys}: no opening matches; the root's openings: {sorted(map(str, g.openings))[:80]}")
        ranks: list[tuple[str, float, float, float | None, float | None]] = []
        order = keys + [WAIT_KEY] + ([chosen] if chosen and chosen not in keys and chosen != WAIT_KEY else [])
        order += [k for k in dict.fromkeys(extra) if k not in order]
        for k in order:
            if k not in g.openings:
                print(f"  {k}: not an opening of this root")
                continue
            o, pol = g.openings[k]
            row = g.line_rows.get(k) or {}
            v = g.line_v.get(k)
            p2 = pol.fork_copy() if hasattr(pol, "fork_copy") else pol
            p2.stop_round = T_end_round
            if a.collect is not None:  # round 9 item 6: the fork's banana collection cadence (ticks)
                p2.collect_ticks = int(a.collect)
            cap.update(on=True, ms=None)
            try:
                rec = g.forker.run_plan((), None, (), int(g.tick) + int(a.cap_ticks), set_key="vj", me=me,
                                        policy=p2)
            finally:
                cap["on"] = False
            ours = getattr(rec, "ours", None)
            T = int(getattr(rec, "end_tick", 0) or 0)
            g_ = (lambda x, n: float(getattr(x, n, 0.0) or 0.0))
            liq = V.liquid(ours, gd)
            inc, fr, lives = g_(ours, "income"), g_(ours, "farm_rate"), int(g_(ours, "lives"))
            pn, rn = ctx.near(kk + 1, lp.NEAR_ROUNDS, gd)
            pe, re_ = ctx.end(kk + 1, T, gd)
            fwn, fwe = _fw(liq, inc, fr, pn, rn, lp.FARM_COLLECT), _fw(liq, inc, fr, pe, re_, lp.FARM_COLLECT)
            print(f"  {k}")
            print(f"     judge (fork to T({T_end_round}) = t{T}): lives {lives} liquid {liq:,.0f} income {inc:,.1f} "
                  f"farm_rate {fr:,.1f} | FW near {fwn:,.0f} end {fwe:,.0f} | W near {fwn + price * lives:,.0f} "
                  f"end {fwe + price * lives:,.0f}")
            if ":search_lines:" in str(k):
                from bloonsim.decision_core import options as O

                ek = str(k).split(":search_lines:", 1)[1].rsplit(":", 1)[0]
                for _p, doc in O._search_lines_docs():
                    e = ((doc or {}).get("lines") or {}).get(ek)
                    if e:
                        print(f"     search file: v (lives, FW near, FW end) {e.get('v')}; P_record {e.get('P_record')};"
                              f" P_sim {e.get('P_sim')}; steps {e.get('steps')}; window {e.get('window')}")
                        break
            acted = getattr(rec, "acted", None) or ()
            print(f"     the fork's accepted actions (tick, action, cash): "
                  f"{[(x[0], repr(x[1])[:70], round(float(x[2] or 0))) for x in list(acted)[:40]]}")
            print(f"     leaks on our field: first t{getattr(rec, 'leak_tick', None)}, last "
                  f"t{getattr(rec, 'last_leak_tick', None)}")
            tr = [x for x in (getattr(rec, "track", None) or ()) if int(a.track_from) <= int(x[0]) <= int(a.track_to)]
            # round 9 item 6: every point of a short window (the cash track tick by tick at the fork's sampling)
            step = 1 if len(tr) <= 80 else max(1, len(tr) // 24)
            print(f"     track (tick, cash, lives, income) t{a.track_from}-t{a.track_to}: {tr[::step]}")
            if row:
                rt = float(row.get("round_ticks") or 0.0) or 1.0
                so, sh = side_terms(row.get("ours") or {}, gd, rt, rnd, vp), side_terms(row.get("his") or {}, gd, rt,
                                                                                    rnd, vp)
                scen = row.get("scen") or {}
                print(f"     core V {None if v is None else round(v)} (end t{row.get('end_tick')}, round_ticks "
                      f"{row.get('round_ticks')}, lives lost {row.get('lives_lost')}, scenarios read "
                      f"{row.get('scen_read')} est {row.get('scen_est')})")
                print(f"       ours W {so['W']:,} = liquid {so['liquid']:,} + inc tail {so['inc_tail']:,} + powers "
                      f"{so['powers']:,} + LV {so['LV']:,} (lives {so['lives']}) | income/round {so['inc_round']:,}")
                print(f"       his  W {sh['W']:,} = liquid {sh['liquid']:,} + inc tail {sh['inc_tail']:,} + powers "
                      f"{sh['powers']:,} + LV {sh['LV']:,} (lives {sh['lives']})")
                if scen:
                    print(f"       scenarios: {len(scen)} read ({', '.join(sorted(scen)[:4])}...)")
            else:
                print(f"     core: no row read at this root (V {v})")
            vn = None
            if row:
                try:  # round 10 decision C: the same row on the near horizon's tail
                    wrow = g.line_rows.get(WAIT_KEY) or {}
                    if row.get("scen_def") or row.get("send"):
                        rn = V.line_scen_value(row, gd, rnd, V.near_params(vp), wait=None if k == WAIT_KEY else wrow,
                                               dfw=float(row.get("dfw") or 0.0),
                                               timing=str(getattr(lab, "threat_timing", "equal")),
                                               wait_round_ticks=wrow.get("round_ticks"))
                    else:
                        rn = V.line_row_value(row, gd, rnd, V.near_params(vp), wait_round_ticks=wrow.get("round_ticks"))
                    vn = None if rn is None else rn["V"]
                except Exception as e:  # noqa: BLE001
                    print(f"     V_near: {type(e).__name__}: {e}")
            ranks.append((str(k), fwe + price * lives, fwn + price * lives, None if v is None else float(v),
                          None if vn is None else float(vn)))
        # round 10 decision C: the judge's end / near measure and the core's V (end tail) / V_near of the same forks,
        # each option against wait, and whether the two orders agree
        wv = next((r for r in ranks if r[0] == WAIT_KEY), None)
        if wv is not None:
            print("\n  vs wait (judge W end, judge W near, core V, core V_near):")
            for r in ranks:
                d = [None if x is None or y is None else round(x - y) for x, y in zip(r[1:], wv[1:])]
                print(f"     {r[0]}: {d}")
        je = [r[0] for r in sorted(ranks, key=lambda r: -r[1])]
        cv = [r[0] for r in sorted((r for r in ranks if r[3] is not None), key=lambda r: -float(r[3]))]
        print(f"  order by judge end: {je}\n  order by core V:     {cv}\n  agree: "
              f"{[x for x in je if x in cv] == cv}")

    def decide(self, snap, **kw):
        d = orig_dec(self, snap, **kw)
        t = int(kw.get("tick") or 0)
        if not seen["done"] and seen["g"] is not None and t >= int(a.root) and int(seen["g"].tick) <= t:
            seen["done"] = True
            try:
                compare(self, d, kw)
            except Exception as e:  # noqa: BLE001 - the probe never stops the game
                import traceback

                print(f"compare error: {type(e).__name__}: {e}\n{traceback.format_exc()[-1500:]}", flush=True)
            sys.stdout.flush()
            if a.stop:
                raise SystemExit(0)
        return d

    RU.RuleCoreV2.decide = decide
    try:
        row = G.run_game(fixture, G.resolve_version("worktree", None, None), "fast", None)
        print(f"\ngame: {row.get('result')} ({row.get('reason')}) r{row.get('end_round')} crash "
              f"{str(row.get('crash'))[:300]}")
    except SystemExit:
        print("\n(stopped after the comparison)")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fixture", default="DUDOFVR/1#0")
    ap.add_argument("--root", type=int, default=0, help="the first decision at or after this tick")
    ap.add_argument("--k", type=int, default=None, help="the judged round k (default: the root's round, at least 1)")
    ap.add_argument("--cap-ticks", type=int, default=12000)
    ap.add_argument("--stop", action="store_true", help="stop the game after the comparison")
    ap.add_argument("--track-from", type=int, default=0)
    ap.add_argument("--track-to", type=int, default=0)
    ap.add_argument("--collect", type=int, default=None,
                    help="round 9 item 6: the compared forks collect bananas every this many ticks (default: the core's)")
    ap.add_argument("--keys", default="", help="round 10 decision C: more openings to fork, by key substring "
                                               "(comma-separated, e.g. eco:send:Red)")
    ap.add_argument("--child", action="store_true")
    a = ap.parse_args(argv)
    if a.child:
        return child(a)
    from bloonsim.league import version as Vv

    args = ["--fixture", a.fixture, "--root", str(a.root), "--cap-ticks", str(a.cap_ticks),
            "--track-from", str(a.track_from), "--track-to", str(a.track_to)]
    if a.k is not None:
        args += ["--k", str(a.k)]
    if a.collect is not None:
        args += ["--collect", str(a.collect)]
    if a.keys:
        args += ["--keys", str(a.keys)]
    if a.stop:
        args.append("--stop")
    cmd = Vv.game_cmd(ROOT, "tools/value_vs_judge.py", "--child", *args)
    proc = subprocess.run(cmd, capture_output=True, text=True, env=Vv.game_env(), check=False)
    print(proc.stdout[-30000:])
    if proc.returncode:
        print(proc.stderr[-3000:])
    return proc.returncode


if __name__ == "__main__":
    sys.exit(main())
