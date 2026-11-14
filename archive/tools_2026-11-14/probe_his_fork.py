"""Round 5 item 1: why his side reads dead in the line forks. Plays the smoke's game (the pool's first fixture, as
``tools/smoke.py`` starts it: its own process with ``PYTHONHASHSEED=0``) and, at the first line rows whose fork read
him dead (a rush scenario, or the natural rounds), forks that line again in process, the natural rounds and the
scenario side by side, and prints his field tick by tick from the fork's events (his lives lost and the bloons that
leaked, his purchases, sales, sends, our sends) against the live game's own his side at the same ticks.

    python tools/probe_his_fork.py [--cases N] [--min-round R] [--bucket TICKS]
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _timeline(ms, me: int, start: int, bucket: int) -> list[str]:
    from bloonsim.match.events import EventKind as K

    him = 1 - int(me)
    rows: dict[int, dict] = {}
    for e in ms.events.events:
        if e.tick < start:
            continue
        b = rows.setdefault((int(e.tick) - start) // bucket, {"lost": 0, "leaked": {}, "his": [], "ours": [],
                                                                "our_lost": 0, "rounds": []})
        d = e.data or {}
        if e.kind is K.LIVES_LOST and e.player == him:
            b["lost"] += int(d.get("amount", 0) or 0)
        elif e.kind is K.LIVES_LOST and e.player == me:
            b["our_lost"] += int(d.get("amount", 0) or 0)
        elif e.kind is K.BLOON_LEAKED and e.player == him:
            nm = str(d.get("bloon") or d.get("type") or d.get("name") or d)[:40]
            b["leaked"][nm] = b["leaked"].get(nm, 0) + 1
        elif e.kind in (K.TOWER_PLACED, K.TOWER_UPGRADED, K.TOWER_SOLD, K.SEND_PURCHASED, K.POWER_ACTIVATED,
                        K.ABILITY_USED):
            tag = f"{e.kind.value}:{d.get('tower') or d.get('type') or d.get('bloonset') or d.get('power') or ''}"
            (b["his"] if e.player == him else b["ours"]).append(f"t{e.tick} {tag}"[:60])
        elif e.kind is K.ROUND_STARTED:
            b["rounds"].append(f"t{e.tick} r{d.get('round')}")
    out = []
    for k in sorted(rows):
        b = rows[k]
        out.append(f"      +{k * bucket:5d}: his lost {b['lost']:4d} leaked {dict(sorted(b['leaked'].items()))} | his "
                   f"{b['his'][:6]} | ours {b['ours'][:4]} lost {b['our_lost']} | {b['rounds']}")
    return out


def child(a: argparse.Namespace) -> int:
    from bloonsim.fork import forker as F
    from bloonsim.lab import defence as D
    from bloonsim.league import game as G
    from bloonsim.league import pool as P
    from bloonsim.league import row as R
    from bloonsim.decision_core.value import NAT

    live: list[tuple] = []  # (tick, his lives, his towers, his cash, his tower ids) of the live game
    orig_sample = R.Sampler.sample

    ours_live: list[tuple] = []  # (tick, our cash, our cash by source) of the live game (item 2 of round 6)

    def _src(pl) -> dict:
        return {k[5:]: round(float(v), 1) for k, v in (getattr(pl, "stats", None) or {}).items()
                if str(k).startswith("cash_")}

    def sample(self, ms):
        b = int(getattr(self, "bot", getattr(self, "_bot", 0)) or 0)
        p = 1 - b
        live.append((int(ms.tick), int(ms.players[p].lives), len(ms.sides[p].towers), round(float(ms.players[p].cash)),
                     sum(1 for t in ms.sides[p].towers.values() if getattr(t, "kind", "tower") == "tower")))
        ours_live.append((int(ms.tick), round(float(ms.players[b].cash), 1), _src(ms.players[b])))
        return orig_sample(self, ms)

    R.Sampler.sample = sample
    cap: dict = {"on": False, "ms": None, "start": 0}
    orig_read = F.read_side

    def read_side(ms, side, gd, *, start, death_tick=None):
        if cap["on"]:
            cap["ms"], cap["start"] = ms, int(start)
        return orig_read(ms, side, gd, start=start, death_tick=death_tick)

    F.read_side = read_side
    done = {"n": 0, "nat": 0}
    orig_row = D.DefenceLab._line_row

    from bloonsim.decision_core.his_policy import make_his_policy

    def his_pol(lab, g, mode):
        if mode == "static":
            return None
        try:
            hlo = tuple(g.state.config.loadouts[1 - g.me].towers)
        except (AttributeError, IndexError):
            hlo = ()
        bel = lab.belief_fn() if lab.belief_fn is not None else None
        pi = getattr(lab, "pi_react_rbe", None)
        hp = make_his_policy(g.state, g.me, lab.gd, mode=mode, his_loadout=hlo, belief=bel,
                             gate_rbe=None if pi is None else float(pi), value_rounds=5.0, sell_mod=0.8,
                             tick=int(g.tick), notes=[])
        if hp is not None:
            hp.quiet_ticks = int(getattr(lab, "line_his_quiet_ticks", 0) or 0)  # as the lab sets it (round 7)
        return hp

    def fork(lab, g, key, end, s, mode):
        o, pol = g.openings[key]
        ours = tuple((int(g.tick) + int(off), x) for off, x in (getattr(o, "rush_acts", ()) or ()))
        plan = None if s == NAT else g.line_threats[s].plan
        keep = getattr(pol, "his_policy", None)
        pol.his_policy = his_pol(lab, g, mode)
        cap.update(on=True, ms=None, buys=tuple(getattr(pol.his_policy, "his_buys", ()) or ()),
                   types=getattr(pol.his_policy, "types_info", None))
        try:
            rec = g.forker.run_plan(ours, plan, (), int(end), set_key="probe", me=g.me, policy=pol)
        finally:
            cap["on"] = False
            pol.his_policy = keep
        return rec, cap["ms"], cap["start"]

    def show(lab, g, key, end, s):
        print(f"\n== root t{g.tick} r{g.rnd} line {key} scenario {s} (end t{end})", flush=True)
        for sc in ([NAT, s] if s != NAT else [NAT]):
            for mode in a.modes.split(","):
                rec, ms, st = fork(lab, g, key, end, sc, mode)
                h, o = getattr(rec, "his", None), getattr(rec, "ours", None)
                print(f"  -- {sc} [{mode}]: end t{getattr(rec, 'end_tick', None)} his lives {getattr(h, 'lives', None)}"
                      f" dead {getattr(h, 'dead', None)} death t{getattr(h, 'death_tick', None)} cash "
                      f"{round(float(getattr(h, 'cash', 0) or 0))} sell {getattr(h, 'sell', None)} def "
                      f"{getattr(h, 'def_value', None)}; ours lives {getattr(o, 'lives', None)} cash "
                      f"{round(float(getattr(o, 'cash', 0) or 0))}")
                if mode != "static":
                    print(f"     his mirror's new-tower buys {cap.get('buys')}; his top two types {cap.get('types')};"
                          f" his acts {getattr(g.forker, 'his_acts', None)} in {getattr(g.forker, 'his_decides', None)}"
                          f" decisions")
                if ms is not None:
                    him = 1 - int(g.me)
                    print(f"     his board at the end: {len(ms.sides[him].towers)} towers "
                          f"{sorted(str(t.type_name) for t in ms.sides[him].towers.values() if getattr(t, 'kind', 'tower') == 'tower')}")
                    # round 6 item 2: our cash by source in the fork (start = the root state) against the live game
                    # over the same ticks (the live sample nearest each end)
                    s0, s1 = _src(g.state.players[int(g.me)]), _src(ms.players[int(g.me)])
                    fd = {k: round(s1.get(k, 0.0) - s0.get(k, 0.0), 1) for k in sorted(set(s0) | set(s1))}
                    t_end = int(getattr(rec, "end_tick", 0) or 0)
                    cash_cmp.append((key, mode, sc, int(g.tick), t_end, fd, round(float(ms.players[int(g.me)].cash)),
                                     round(float(g.state.players[int(g.me)].cash))))
                    for ln in _timeline(ms, int(g.me), st, int(a.bucket)):
                        print(ln)
        lv = [x for x in live if int(g.tick) <= x[0] <= int(end)]
        print(f"  live his side over the window (tick, lives, objects, cash, towers): {lv[::5]}")
        pending.append((int(g.tick), int(end)))
        sys.stdout.flush()

    pending: list = []
    cash_cmp: list = []

    def patched(self, g, key, end, recs, scen=("nat",)):
        out = orig_row(self, g, key, end, recs, scen)
        try:
            rl = list(recs) if isinstance(recs, (list, tuple)) else [recs]
            if a.key_like and a.key_like in str(key) and int(g.rnd) >= int(a.min_round) \
                    and done.get("key", 0) < int(a.cases) and NAT in (list(scen) or [NAT]):
                done["key"] = done.get("key", 0) + 1
                show(self, g, key, end, NAT)
                return out
            for s, rec in zip(list(scen) or [NAT], rl):
                h = getattr(rec, "his", None)
                if h is None or not bool(getattr(h, "dead", False)) or int(g.rnd) < int(a.min_round):
                    continue
                if s == NAT and done["nat"] < int(a.cases):
                    done["nat"] += 1
                    show(self, g, key, end, NAT)
                elif s != NAT and done["n"] < int(a.cases):
                    done["n"] += 1
                    show(self, g, key, end, s)
                break
        except Exception as e:  # noqa: BLE001 - the probe never stops the game
            print(f"probe error: {type(e).__name__}: {e}", flush=True)
        return out

    D.DefenceLab._line_row = patched
    pool = P.load_pool()
    fid = P.schedule(pool)[0]["fid"]
    fixture = dict(P.fixture(pool, fid))
    fixture["dataset"] = (pool.get("dataset") or {}).get("path")
    fixture["opp_kind"] = R.opp_kind_of_fixture(fixture)
    fixture.setdefault("seat", R.seat_of_fid(fid))
    print(f"fixture {fid} opp_kind {fixture['opp_kind']}", flush=True)
    import json

    core = json.loads(Path(a.core).read_text(encoding="utf-8")) if a.core else None
    row = G.run_game(fixture, G.resolve_version("worktree", None, core), "fast", None)
    print(f"\ngame: {row.get('result')} ({row.get('reason')}) r{row.get('end_round')} lives {row.get('lives')} "
          f"crash {str(row.get('crash'))[:300]}")
    for t0, t1 in pending:
        lv = [x for x in live if t0 <= x[0] <= t1]
        print(f"live his side t{t0}-t{t1} (tick, lives, objects, cash, towers): {lv[::5]}")
    for key, mode, sc, t0, t1, fd, fc, c0 in cash_cmp:
        la = min(ours_live, key=lambda x: abs(x[0] - t0), default=None)
        lb = min(ours_live, key=lambda x: abs(x[0] - t1), default=None)
        if la is None or lb is None:
            continue
        ld = {k: round(lb[2].get(k, 0.0) - la[2].get(k, 0.0), 1) for k in sorted(set(la[2]) | set(lb[2]))}
        print(f"our cash by source {key} [{mode}] {sc} t{t0}-t{t1}: fork {fd} (cash {c0} -> {fc}); live t{la[0]}-t{lb[0]}"
              f" {ld} (cash {la[1]} -> {lb[1]})")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cases", type=int, default=2)
    ap.add_argument("--min-round", type=int, default=8)
    ap.add_argument("--bucket", type=int, default=120)
    ap.add_argument("--modes", default="static,typed+mirror", help="his side in the re-forks (line_his_policy)")
    ap.add_argument("--key-like", default="", help="also probe the first line whose key holds this (round >= R)")
    ap.add_argument("--core", default="", help="a JSON file of RuleCoreV2 fields for the game")
    ap.add_argument("--child", action="store_true")
    a = ap.parse_args(argv)
    if a.child:
        return child(a)
    from bloonsim.league import version as V

    cmd = V.game_cmd(ROOT, "tools/probe_his_fork.py", "--child", "--cases", str(a.cases), "--min-round",
                     str(a.min_round), "--bucket", str(a.bucket), "--modes", a.modes, "--key-like", a.key_like,
                     "--core", a.core)
    proc = subprocess.run(cmd, capture_output=True, text=True, env=V.game_env(), check=False)
    print(proc.stdout[-60000:])
    if proc.returncode:
        print(proc.stderr[-3000:])
    return proc.returncode


if __name__ == "__main__":
    sys.exit(main())
