"""S9: drills on the monotone core (``docs/league/SEARCH_V2.md`` §8.4, brief S9): the two solvers L6 / L7 use.

``cheapest_defence(search, root, rush_rows, items, timing, params)``: every cheapest set of defence items that holds
a rush. ``root`` is a position (a native Rollout, e.g. a ladder game's T(k+1)); ``rush_rows`` the opponent's rows
``(tick, round, slot, seq, action)`` of the rush (submitted at their ticks on every test); ``items`` the defence items
(``mono.defence_items`` on the root: places at the search's kept spots and their tiers). ``test(S)`` = the lives lost
with the rush and S bought, beyond the no-rush baseline (the lives lost with no rush and nothing bought), over the
rounds the rush is sent in (to the start of the round after its last row); target 0. Timings:

* ``pre``: S submitted at the root tick, bought from the position's real cash: the budget is the root's cash (a set
  dearer is infeasible; sell-funded sets are not generated: no sell item, listed as an approximation);
* ``react``: S submitted ``answers.ENACT_TICKS`` after the rush's first row, actions a human gap apart
  (``answers._gaps``: the same-tower gap for tiers of one tower, the change gap otherwise), tiers in tier order; the
  budget is the cash at that tick with nothing bought (the root stepped to it with the rush on).

Both tests run on a clone of the root whose cash is raised by ``mono.GRANT_CASH`` (prices are bounded by the
budget, so the grant only removes refusals for cash the set is entitled to). Result: ``mono.Staircase`` (every set
tested, the staircase, the sets within ``FRONTIER_SLACK`` per level, ``MONO_CHECK`` counts) with the forks run, the
baseline, the budget, and ``holds`` (the cheapest zero sets) or "cannot be defended" within the budget.

``cheapest_kill`` (L7) needs the mid-game reacting seat; it is not built (listed as never run).
"""

from __future__ import annotations

from typing import Any, Sequence

from ladder_lib.mono import GRANT_CASH, MItem, min_cost


class RushTest:
    """``test(S)`` of :func:`cheapest_defence` (module docstring)."""

    def __init__(self, root: Any, gd: Any, me: int, opp: int, rush_rows: Sequence[tuple], timing: str,
                 land: int) -> None:
        from bloonsim.fast import Rollout
        from bloonsim.fast.rollout import StopWhen
        from bloonsim.lab.answers import ENACT_TICKS, _gaps
        from bloonsim.match.snapshot import clone_state

        self.me, self.opp, self.timing, self.land = int(me), int(opp), str(timing), int(land)
        self.rows = sorted(rush_rows, key=lambda x: (int(x[0]), int(x[3])))
        st = clone_state(root.state, drop_events=True)
        self.cash0 = float(st.players[self.me].cash)
        st.players[self.me].cash = float(st.players[self.me].cash) + GRANT_CASH
        self.rich = Rollout(st, gd, require_native=False)
        self.plain = root.clone()
        self.t0 = int(root.tick)
        last_round = max((int(x[1]) for x in self.rows), default=int(getattr(root, "round", 1) or 1))
        lb: list[int | None] = [None, None]
        lb[self.me] = 1
        self.stop = StopWhen(lives_below=(lb[0], lb[1]), round_reached=last_round + 1)
        self.t_first = int(self.rows[0][0]) if self.rows else self.t0
        self.t_buy = self.t0 if self.timing == "pre" else max(self.t0, self.t_first + int(ENACT_TICKS))
        self.g_same, self.g_change = _gaps()
        self.runs = 0
        self.ticks = 0
        self.baseline = self._lost(self.rich.clone(), (), rush=False)

    def budget(self) -> float:
        """The cash the set is bought from: the root's (pre); at the buy tick with the rush on, nothing bought
        (react)."""
        if self.timing == "pre":
            return self.cash0
        c = self.plain.clone()
        for at, _rnd, _sl, _q, a in self.rows:
            if int(at) >= int(c.tick):
                c.submit(self.opp, a, at_tick=int(at))
        if self.t_buy > int(c.tick):
            c.step(self.t_buy - int(c.tick), stop=self.stop)
        return float(c.observe(self.me, since_tick=int(c.tick)).me.cash or 0.0)

    def _lost(self, c: Any, S: Sequence[MItem], rush: bool = True) -> float:
        from bloonsim.match.actions import PlaceTower, UpgradeTower

        self.runs += 1
        lives0 = int(c.lives(self.me))
        if rush:
            for at, _rnd, _sl, _q, a in self.rows:
                if int(at) >= int(c.tick):
                    c.submit(self.opp, a, at_tick=int(at))
        if S:
            if self.t_buy > int(c.tick):
                self.ticks += int(c.step(self.t_buy - int(c.tick), stop=self.stop))
            t = int(c.tick)
            off = 0
            for m in S:
                if m.data[0] == "place":
                    _k, ty, x, y = m.data
                    c.submit(self.me, PlaceTower(ty, x, y), at_tick=t + off)
                    off += 0 if self.timing == "pre" else int(self.g_change)
            ups = sorted((m for m in S if m.data[0] == "up"), key=lambda m: (m.data[5], m.data[4]))
            if ups:
                self.ticks += int(c.step(max(self.land, off + self.land), stop=self.stop))
                prev = None
                for tier in sorted({m.data[5] for m in ups}):
                    o = c.observe(self.me, since_tick=int(c.tick))
                    ids = {(str(tv.type_name), round(float(tv.x)), round(float(tv.y))): int(tv.id)
                           for tv in o.my_board.towers or () if str(getattr(tv, "kind", "tower")) == "tower"}
                    t2 = int(c.tick)
                    off2 = 0
                    for m in ups:
                        if m.data[5] != tier:
                            continue
                        _k, ty, x, y, path, _tr = m.data
                        tid = ids.get((ty, round(float(x)), round(float(y))))
                        if tid is None:
                            continue
                        if self.timing == "react" and prev is not None:
                            off2 += int(self.g_same if prev == tid else self.g_change)
                        c.submit(self.me, UpgradeTower(tid, int(path)), at_tick=t2 + off2)
                        prev = tid
                    self.ticks += int(c.step(max(self.land, off2 + self.land), stop=self.stop))
        self.ticks += int(c.step(60000, stop=self.stop))
        return float(max(0, lives0 - max(0, int(c.lives(self.me)))))

    def __call__(self, S: Sequence[MItem]) -> float:
        return max(0.0, self._lost(self.rich.clone(), S) - self.baseline)


def cheapest_defence(root: Any, gd: Any, me: int, opp: int, rush_rows: Sequence[tuple], items: Sequence[MItem],
                     timing: str, params: Any, cap_s: float = 300.0, land: int = 2) -> dict[str, Any]:
    """S9's defence drill (module docstring)."""
    if timing not in ("pre", "react"):
        raise ValueError(f"timing {timing!r}: pre or react")
    test = RushTest(root, gd, me, opp, rush_rows, timing, land)
    budget = test.budget()
    sc = min_cost(items, test, budget, params, cap_s=cap_s, max_sets=int(getattr(params, "FRONTIER_MAX_SETS", 5000)))
    zero = sorted((c, s) for c, t, s in sc.tested if t <= 1e-9)
    cheapest = zero[0][0] if zero else None
    holds = [{"cost": round(c, 1), "set": list(s)} for c, s in zero if cheapest is not None and c <= cheapest + 1e-6]
    return {"timing": timing, "root_tick": int(root.tick), "buy_tick": test.t_buy, "first_rush_tick": test.t_first,
            "rush_rows": len(test.rows), "baseline_lost": test.baseline, "budget": round(budget, 1),
            "lost_without_defence": next((t for c, t, s in sc.tested if not s), None),
            "holds": holds, "verdict": "holds" if holds else
            ("cannot be defended within the budget" if not sc.counts.get("capped") else "capped before a holding set"),
            "staircase": sc.to_dict(), "forks": test.runs, "ticks": test.ticks,
            "approximations": ["no sell items (a sell-funded set is not generated)",
                               "the rush rows are the opponent's recorded rows at their ticks (no reaction)",
                               "defence items: places at the search's kept spots and their tiers (mono.defence_items)"]}


def main_drill(argv: Sequence[str] | None = None) -> int:
    """``ladder.py drill-defence --version V --fid F --round K [--loadout own|pro] [--timing pre react] [--cap-s S]
    [--engine here|pinned]``: the S9 check: the bot's position at T(K+1) of its ladder game (``replay_main`` root at
    round K+1) against the match's recorded sends of round K+1 (the opponent's rows of that round), both timings."""
    import argparse
    import dataclasses
    import json
    from pathlib import Path

    from bloonsim.league import game as G

    from ladder_lib.atoms import AtomSource
    from ladder_lib.game import safe, write_json
    from ladder_lib.items import ItemSource
    from ladder_lib.mono import defence_items
    from ladder_lib.params import LadderParams
    from ladder_lib.params import out_dir as ladder_out
    from ladder_lib.search import pro_line, replay_main
    from ladder_lib.search2 import _p2_from, fixture_any

    ap = argparse.ArgumentParser(prog="tools/ladder.py drill-defence")
    ap.add_argument("--version", required=True)
    ap.add_argument("--fid", required=True)
    ap.add_argument("--round", type=int, required=True, dest="k")
    ap.add_argument("--loadout", default="own", choices=("own", "pro"))
    ap.add_argument("--timing", nargs="+", default=["pre", "react"])
    ap.add_argument("--cap-s", type=float, default=240.0)
    ap.add_argument("--set", nargs="*", default=[])
    a = ap.parse_args(argv)
    p2 = _p2_from(a.set)
    version = G.resolve_version(a.version)
    vid = str(version.get("id"))
    fx = fixture_any(a.fid, vid, a.loadout)
    od = ladder_out(vid, a.loadout, a.k)
    k1 = int(a.k) + 1
    main = replay_main(fx, version, "fast", a.loadout, k1, Path(od) / "search2" / f"{safe(a.fid)}_drill_main.jsonl.gz",
                       root_round=k1)
    gs = main["gs"]
    gd, me, opp = gs.gd, int(gs.b), int(gs.p)
    root = main["root"]
    # the rush: the opponent's recorded sends (and powers) of round k+1, from the root on
    rush = [x for x in main["pro_rows"] if int(x[2]) == opp and int(x[1]) == k1 and int(x[0]) >= int(root.tick)
            and type(x[4]).__name__ in ("SendBloons", "ActivatePower")]
    kinds: dict[str, int] = {}
    for x in main["pro_rows"]:
        if int(x[2]) == opp and int(x[1]) == k1:
            kinds[type(x[4]).__name__] = kinds.get(type(x[4]).__name__, 0) + 1
    print(f"drill {a.fid}: root tick {int(root.tick)}; the opponent's rows of round {k1} by kind {kinds}", flush=True)
    # the search's own item source: the kept spots (S2 classes) of the bot's loadout, the pro's spots added
    lp = dataclasses.replace(LadderParams(), TARGETING_ATOMS=False, ABILITY_ATOMS=False, POWER_ATOMS=False,
                             SELL_FROM_ROUND=int(p2.SELL_FROM_ROUND))
    mid = str(fx["seat_row"]["match_id"])
    pl = pro_line(root, gd, me, opp, k1, [], gs.dataset, mid, tuple(gs.cfg.loadouts[me].towers))
    places = [x[4] for x in pl["rows"] if type(x[4]).__name__ == "PlaceTower"]
    asrc = AtomSource.build(root.state, me, gd, tuple(gs.cfg.loadouts[me].towers), k1, lp, places)
    if p2.SPOTS_V2:
        from ladder_lib.spots2 import apply_spots

        apply_spots(asrc, root.state, me, gd, p2, places)
    isrc = ItemSource(asrc, p2)
    items = defence_items(isrc, root.state, me, gd, p2)
    out = {"fid": a.fid, "version": a.version, "loadout": a.loadout, "position": f"T({k1}) of the ladder game",
           "rush": f"the match's recorded round-{k1} sends of the opponent ({len(rush)} rows)", "items": len(items),
           "results": {}}
    for tm in a.timing:
        r = cheapest_defence(root, gd, me, opp, rush, items, tm, p2, cap_s=float(a.cap_s), land=int(p2.LAND_TICKS))
        out["results"][tm] = r
        print(f"drill {a.fid} T({k1}) timing {tm}: rush rows {r['rush_rows']} first {r['first_rush_tick']} buy at "
              f"{r['buy_tick']} budget {r['budget']} baseline lost {r['baseline_lost']} lost without defence "
              f"{r['lost_without_defence']} -> {r['verdict']} {json.dumps(r['holds'][:3])} forks {r['forks']} "
              f"staircase {json.dumps(r['staircase']['staircase'][:6])} mono {json.dumps(r['staircase']['mono_check'])}",
              flush=True)
    p = Path(od) / "search2" / f"{safe(a.fid)}_drill_r{k1}.json"
    write_json(p, out)
    print(f"-> {p}")
    return 0


__all__ = ["RushTest", "cheapest_defence", "main_drill"]
