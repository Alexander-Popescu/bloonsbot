"""Verdict cache and the anytime loop of the SearchPlayer (docs/decision/DESIGN.md "Verdict cache and the anytime
loop", ROADMAP B11): how often the player reads a fresh kill and threat verdict, what the loop costs, and whether the
cached verdicts are right.

Per decision tick (``VerdictCache.records``): the age of the kill head and of the threat head (ticks since the state
the verdict was computed or re-validated on; the target is age <= 6, one decision, on >= 95 % of the ticks after
warm-up), the loop's forks and simulated ticks, the coverage of the kill lattice's top plans and of the opponent's
plans. Misses are split by cause: a hard change at that decision (every verdict of the old state dropped; none of the
new state can be usable before the 6-tick latency), a rush event (the event thinks own the decision), other.

**Correctness** (``--check-every N``): every N decisions after warm-up, every verdict the player reads at that tick
(each valid kill verdict, each opponent plan's verdict under the armed reaction set) is compared with a fresh full
fork of the same plan from that tick's belief state (in-process, the loop's fork parameters, the plan rebuilt for the
tick). A different verdict is a bug, not a tolerance; the list goes to the results. The loop's own re-validations are
the same comparison online (``VerdictCache.revals``: old verdict vs the fresh fork, by age) and are reported too.

Scenarios:

* ``boards``: the B3 boards (meta vs meta on Park at round 10; the SearchPlayer defends as player 1 from the
  snapshot against a ``PlanSender`` playing ``base`` 16 x PinkGroup1 boosted, ``rhs`` 6 x WhiteSpaced1+r, ``farms``
  18 x BlackSpaced1 boosted, starting 4 s after the snapshot), 20 s after the rush's first spawn;
* ``match``: ``search:<preset>`` vs ``meta`` on Park from the start to round ``--max-round``.

Usage::

    python tools/bench_verdicts.py boards match --workers 0 8 --max-round 22 --check-every 20 \
        --out docs/decision/results/verdict_cache.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PERIOD = 6
B3 = {"base": ("16xPinkGroup1|allout|boost:first", 1500.0), "rhs": ("6xWhiteSpaced1+r|allout", 1100.0),
      "farms": ("18xBlackSpaced1|allout|boost:first", 1100.0)}


def _executor(gd, workers):
    if not workers:
        return None
    from bloonsim.decision.forkpool import shared_pool

    return shared_pool(int(workers), gd)


def _checked_player_class():
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.decision.verdicts import KILL, fresh_verdict

    class CheckedPlayer(SearchPlayer):
        """The SearchPlayer, plus the offline check after the verdict step of every ``check_every``-th decision
        (never read by a decision: it runs on its own in-process forks after the player's decision)."""

        check_every = 0
        check_from = 0
        max_checks = 12

        def _init_search_state(self) -> None:
            super()._init_search_state()
            self.checks: list[dict] = []
            self._n_dec = 0

        def _verdict_step(self, obs, event=None) -> None:
            super()._verdict_step(obs, event)
            self._n_dec += 1
            vc = self.verdicts
            if (self.check_every and self._n_dec % self.check_every == 0 and obs.tick >= self.check_from
                    and vc.last.get("tick") == obs.tick):
                self._check(obs)

        def _check(self, obs) -> None:
            vc = self.verdicts
            last = vc.last
            now = int(obs.tick)
            items = []
            if last.get("kill_lat") is not None:
                items += vc.valid(KILL, now)
            if last.get("threat_lat") is not None:
                items += vc.threats_under(last["set_key"], last["gate"], last["monotone"], now)
            kh = vc.kill_head(now)
            th = vc.threat_head(last["set_key"], last["gate"], last["monotone"], now)
            heads = [v for v in (kh, th) if v is not None and any(v is x for x in items)]
            rest = sorted((v for v in items if not any(v is h for h in heads)),
                          key=lambda v: (-v.age(now), v.kind, v.key))
            for v in (heads + rest)[: self.max_checks]:
                lat = last["kill_lat"] if v.kind == KILL else last["threat_lat"]
                t0 = time.perf_counter()
                fr = fresh_verdict(v, last["state"], last["params"], lat, self._gd_())
                self.checks.append({
                    "tick": now, "round": int(obs.round), "kind": v.kind, "plan": v.plan_key,
                    "set": v.key[1] if v.kind != KILL else None, "head": any(v is h for h in heads),
                    "age": v.age(now),
                    "source": v.source, "cached": v.verdict, "cached_lives": v.lives,
                    "fresh": fr[0] if fr is not None else "unaffordable",
                    "fresh_lives": fr[1] if fr is not None else None,
                    "match": fr is not None and fr[0] == v.verdict, "wall_ms": round((time.perf_counter() - t0) * 1e3, 1)})

    return CheckedPlayer


def _player(gd, preset_name, workers, check_every):
    from bloonsim.decision.config import preset

    cls = _checked_player_class()
    p = cls(preset(preset_name), gd=gd, fork_executor=_executor(gd, workers))
    p.check_every = int(check_every)
    return p


def _plan(gd, ms, key, cash, delay_s=4):
    from bloonsim.decision.rushes import lattice_for_state

    want = key.replace("|allout", f"|delay:{delay_s}")
    plans = lattice_for_state(ms, 0, gd, cash=cash, max_variants=6, max_pairs=2,
                              spacing_options=f"allout,delay:{delay_s}").plans(64)
    hit = [p for p in plans if p.key == want] or [p for p in plans if p.key == key]
    if not hit:
        raise SystemExit(f"plan {want} not in the lattice: {[p.key for p in plans][:20]}")
    return hit[0]


def run_board(gd, kind, preset_name, workers, check_every, seconds=20.0):
    from bloonsim.decision.vulnfinder import PlanSender
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players
    from bloonsim.match.snapshot import clone_state

    sys.path.insert(0, str(ROOT / "tests" / "decision"))
    import test_vulnfinder as tv  # the B3 boards

    ms = tv.board(gd, kind)
    key, cash = B3[kind]
    plan = _plan(gd, ms, key, cash)
    m = Match.from_state(clone_state(ms), gd)
    p = _player(gd, preset_name, workers, check_every)
    p.bind_match(m, 1)
    p.check_from = int(ms.tick) + 10 * PERIOD
    slots = (PlayerSlot(player=PlanSender(plan), decision_period_ticks=1),
             PlayerSlot(player=p, decision_period_ticks=PERIOD))
    start_players(m, slots)
    end = plan.first_spawn_tick + int(seconds * 60)
    t0 = time.perf_counter()
    while m.result is None and m.state.tick < end:
        drive(m, slots, 60)
    return _collect(p, f"board:{kind}", workers, time.perf_counter() - t0, warm=p.check_from,
                    extra={"plan": plan.key, "lives_lost": int(ms.players[1].lives) - int(m.state.players[1].lives)})


def run_match(gd, preset_name, workers, max_round, check_every):
    from bloonsim.decision.arena import loadout_towers, make_player
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    p = _player(gd, preset_name, workers, check_every)
    q = make_player("meta", gd)
    cfg = MatchConfig(map_name="park", seed=1, max_round=max_round, core="cpp_full",
                      loadouts=(Loadout(loadout_towers(p)), Loadout(loadout_towers(q))))
    m = Match.new(cfg, gd)
    p.bind_match(m, 0)
    slots = (PlayerSlot(p, PERIOD), PlayerSlot(q, PERIOD))
    start_players(m, slots)
    t0 = time.perf_counter()
    warm = None
    while m.result is None:
        drive(m, slots, 600)
        if warm is None and p.verdicts is not None:
            app = [r for r in p.verdicts.records if r.threat_age != -1]
            if len(app) >= 10:
                warm = app[9].tick
                p.check_from = warm
    r = m.result
    return _collect(p, f"match:park:r{max_round}", workers, time.perf_counter() - t0, warm=warm or 0,
                    extra={"result": {"winner": r.winner, "reason": r.reason, "round": r.round,
                                      "lives": [x.lives for x in m.state.players]}})


def run_sensitivity(gd, delays=(0, 6, 12, 18, 24, 30, 36), n_plans=12):
    """Timing sensitivity of one verdict: from one state (each B3 board at its snapshot, the attacker's lattice at
    1500 $), every plan forked with its whole schedule delayed by ``delays`` ticks (no reaction armed, tolerance 15):
    how often the verdict at a delay differs from the one at delay 0. A cached verdict is re-asked one decision (6
    ticks) later, i.e. with the rush 6 ticks later in the same world: this is the floor of any reuse."""
    from dataclasses import replace

    from bloonsim.decision.rushes import lattice_for_state
    from bloonsim.decision.vulnfinder import VulnForker

    sys.path.insert(0, str(ROOT / "tests" / "decision"))
    import test_vulnfinder as tv

    out = {}
    for kind in B3:
        ms = tv.board(gd, kind)
        plans = lattice_for_state(ms, 0, gd, cash=1500.0, max_variants=6, max_pairs=4,
                                  spacing_options="allout").plans(n_plans)
        vf = VulnForker(ms, 1, gd, attacker_cash=1500.0, tolerance=15, next_decision=ms.tick + PERIOD, period=PERIOD)
        rows = []
        for p in plans:
            vs = []
            for d in delays:
                q = replace(p, purchase_ticks=tuple(t + d for t in p.purchase_ticks),
                            wave_starts=tuple(t + d for t in p.wave_starts),
                            wave_pops=tuple(t + d for t in p.wave_pops), first_spawn_tick=p.first_spawn_tick + d,
                            boost_tick=None if p.boost_tick is None else p.boost_tick + d)
                o = vf.run_vuln(q, None)
                vs.append((o.verdict, int(o.lives_lost)))
            rows.append({"plan": p.key, "verdicts": vs,
                         "differs_from_0": [d for d, v in zip(delays, vs) if v[0] != vs[0][0]]})
        n = len(rows) * (len(delays) - 1)
        flips = sum(len(r["differs_from_0"]) for r in rows)
        six = sum(1 for r in rows if 6 in r["differs_from_0"])
        out[kind] = {"plans": len(rows), "pairs": n, "flips_vs_delay0": flips, "flip_at_6_ticks": six, "rows": rows}
        print(f"sensitivity board:{kind}: {flips}/{n} (plan, delay) verdicts differ from delay 0; at 6 ticks "
              f"{six}/{len(rows)} plans", flush=True)
    return {"scenario": "sensitivity", "delays": list(delays), "boards": out}


def _reval_summary(revals):
    by_age = Counter()
    flips = Counter()
    for age, kind, old, new, *_ in revals:
        b = "6" if age <= 6 else "7-30" if age <= 30 else "31-120" if age <= 120 else ">120"
        by_age[(kind, b, old == new)] += 1
        if old != new:
            flips[(kind, old, new)] += 1
    return {"n": len(revals), "flips": sum(flips.values()),
            "by_age": {f"{k}|age {b}|{'same' if s else 'flip'}": n for (k, b, s), n in sorted(by_age.items())},
            "transitions": {f"{k}:{o}->{n}": c for (k, o, n), c in flips.most_common()}}


def _collect(p, scenario, workers, wall, warm, extra):
    from bloonsim.decision.verdicts import age_summary

    vc = p.verdicts
    aw = sorted(p.act_wall)
    checks = list(getattr(p, "checks", []))
    mism = [c for c in checks if not c["match"]]
    out = {"scenario": scenario, "workers": workers, "wall_s": round(wall, 1), "warmup_tick": warm, **extra,
           "summary": age_summary(vc.records, warm) if vc is not None else {},
           "stats": vc.stats if vc is not None else {},
           "revals": _reval_summary(vc.revals) if vc is not None else {},
           "checks": {"n": len(checks), "mismatches": len(mism),
                      "by_kind": dict(Counter(f"{c['kind']}:{'ok' if c['match'] else 'MISMATCH'}" for c in checks)),
                      "age_max": max((c["age"] for c in checks), default=None), "list": mism[:200]},
           "act_wall_ms": {"p50": round(aw[len(aw) // 2] * 1e3, 1), "p90": round(aw[int(len(aw) * 0.9)] * 1e3, 1),
                           "max": round(aw[-1] * 1e3, 1)} if aw else {},
           "orders": [o for o in p.orders if "verdict" in o or " kill " in o or "counter" in o][:80],
           "digest": [(r.tick, r.kill_age, r.threat_age, r.forks, r.ticks) for r in vc.records] if vc else [],
           "all_orders": list(p.orders)}
    return out


def _print(run):
    s = run["summary"]
    print(f"\n== {run['scenario']} workers={run['workers']} wall={run['wall_s']}s warm-up from t{run['warmup_tick']}")
    for kind in ("kill", "threat"):
        print(f"  {kind}: {json.dumps(s.get(kind))}")
    print(f"  forks/tick mean {s.get('forks_per_tick_mean')} max {s.get('forks_per_tick_max')}; sim ticks/tick "
          f"{s.get('sim_ticks_per_tick_mean')}; coverage kill {s.get('kill_cov_mean')} threat {s.get('threat_cov_mean')}")
    st = run["stats"]
    print(f"  drops {json.dumps(st.get('drops'))} tasks {json.dumps(st.get('tasks'))}")
    print(f"  thinks: kill {st.get('think_kill')} (new robust kill vs cache {st.get('think_kill_new')}), threat "
          f"{st.get('think_threat')} unsafe {st.get('think_threat_unsafe')} (hole the cache had not {st.get('think_hole_new')});"
          f" loop kills {st.get('loop_kills')} holes {st.get('loop_holes')}")
    print(f"  revals {json.dumps(run['revals'])}")
    c = run["checks"]
    print(f"  check: {c['n']} verdicts, {c['mismatches']} mismatches {json.dumps(c['by_kind'])}")
    for m in c["list"][:10]:
        print(f"    MISMATCH {json.dumps(m)}")
    print(f"  act wall ms {run['act_wall_ms']}", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("what", nargs="*", choices=("boards", "match", "sensitivity"))
    ap.add_argument("--workers", type=int, nargs="+", default=[0, 8])
    ap.add_argument("--preset", default="anytime")
    ap.add_argument("--max-round", type=int, default=22)
    ap.add_argument("--check-every", type=int, default=20)
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    from bloonsim.data.gamedata import load_game_data

    gd = load_game_data()
    runs = []
    sens = run_sensitivity(gd) if "sensitivity" in a.what else None
    for w in a.workers:
        if "boards" in a.what:
            for kind in B3:
                runs.append(run_board(gd, kind, a.preset, w, a.check_every))
                _print(runs[-1])
        if "match" in a.what:
            runs.append(run_match(gd, a.preset, w, a.max_round, a.check_every))
            _print(runs[-1])
    # determinism: the same scenario on every worker count gives the same per-tick records and orders
    by: dict[str, list] = {}
    for r in runs:
        by.setdefault(r["scenario"], []).append(r)
    ident = {}
    for scen, rs in by.items():
        if len(rs) > 1:
            ident[scen] = all(x["digest"] == rs[0]["digest"] and x["all_orders"] == rs[0]["all_orders"] for x in rs)
            print(f"identical across workers {[x['workers'] for x in rs]}: {scen}: {ident[scen]}")
    for r in runs:
        r.pop("digest", None)
        r["all_orders"] = len(r["all_orders"])
    if a.out:
        Path(a.out).write_text(json.dumps({"date": time.strftime("%Y-%m-%d"), "preset": a.preset,
                                           "identical_across_workers": ident, "sensitivity": sens, "runs": runs},
                                          indent=1, default=str) + "\n")
        print(f"\nwrote {a.out}")


if __name__ == "__main__":
    main()
