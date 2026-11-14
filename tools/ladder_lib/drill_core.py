"""S9: drills on the monotone core (``docs/league/SEARCH_V2.md`` §8.4, brief S9): the two solvers L6 / L7 use.

``cheapest_defence(root, gd, me, opp, rush_rows, items, timing, params, ctx_rows=...)``: every cheapest set of defence
items that holds a rush. ``root`` is a position (a native Rollout, e.g. a ladder game's T(k+1)); ``rush_rows`` the
opponent's rows ``(tick, round, slot, seq, action)`` of the rush (submitted at their ticks on every test);
``ctx_rows`` (round 5 item 8) his other recorded rows from the root on (his build, his reaction as recorded),
submitted at their ticks on every run, the baseline included; ``items`` the defence items (``mono.defence_items`` on
the root: places at the search's kept spots and their tiers), and (round 5 item 8, ``DRILL_SELLS``) the sales of the
bot's towers (:func:`sell_items`: a set may be funded by a sale; the budget bounds the set's net cash). ``test(S)`` =
the lives lost with the rush and S bought, beyond the no-rush baseline (the lives lost with no rush and nothing
bought, his other rows on), over the rounds the rush is sent in (to the start of the round after its last row);
target 0. Timings:

* ``pre``: S submitted at the root tick (sales first, the places one tick later), bought from the position's real
  cash plus the sales' sell value;
* ``react``: S submitted ``answers.ENACT_TICKS`` after the rush's first row, actions a human gap apart
  (``answers._gaps``: the same-tower gap for tiers of one tower, the change gap otherwise), sales first, tiers in tier
  order; the budget is the cash at that tick with nothing bought (the root stepped to it with the rush and his rows
  on) plus the sales' sell value.

Both tests run on a clone of the root whose cash is raised by ``mono.GRANT_CASH`` (prices are bounded by the
budget, so the grant only removes refusals for cash the set is entitled to). Result: ``mono.Staircase`` (every set
tested, the staircase, the sets within ``FRONTIER_SLACK`` per level, ``MONO_CHECK`` counts) with the forks run, the
baseline, the budget, and ``holds`` (the cheapest zero sets) or "cannot be defended" within the budget.

``cheapest_kill(root, gd, me, opp, his_rows, items, end_round, params)`` (L7, round 5 item 8): every cheapest set of
the bot's sends (:func:`kill_items`: each unlocked send of the root's menu, copies chained) that kills the opponent
by the end of ``end_round``, against his defence as recorded (``his_rows``: all his recorded rows from the root on,
his own sends to the bot included, at their ticks). ``test(S)`` = his lives left when the window ends (0: dead; the
bot dying first ends the run with his lives as they are); target 0. S is submitted at the root tick, one send a tick.
Round 6 item 5 (``KILL_REACTING``): his field also reacts: an ``opponent.policy.OpponentPolicy`` (his seat type,
``league.reacting.seat_type``; the median latency and spend draws) is made on the fork's own state when our sends
are submitted (``make_policy`` reads a mid-match ``MatchState``: his towers, cash, menu) and decides every 30 ticks
on top of his recorded rows (the decision core's device, design §11). ``ReactingProPlayer`` itself still plays only
whole matches. Limits: the window is covered by the ladder game's rows to T(k+3) (``KILL_ROUNDS`` <= 2); a send's
cost is its price less its income over the FW-near payouts (at least 0).
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from ladder_lib.mono import GRANT_CASH, MItem, min_cost


def sell_items(root: Any, me: int, gd: Any, eco: Any, lp: Any) -> list[MItem]:
    """Round 5 item 8: one sale item per tower of the bot on the root: ``cash`` = -its sell value, ``cost`` = the farm
    output it gives up (``farm_rate`` of the tower x ``lp.NEAR_ROUNDS`` x ``lp.FARM_COLLECT``; a non-farm tower: 0, its
    sell value being liquid on the FW measure already and its lost defence in the test)."""
    from bloonsim.economy.ledger import farm_rate

    o = root.observe(int(me), since_tick=int(root.tick))
    out = []
    for tv in o.my_board.towers or ():
        if str(getattr(tv, "kind", "tower")) != "tower":
            continue
        v = float(tv.sell_value or 0.0)
        if v <= 0.0:
            continue
        typ = str(tv.type_name)
        fr = 0.0
        if typ in set(eco or ()):
            try:
                fr = float(farm_rate(gd, [(typ, int(tv.p1), int(tv.p2))]))
            except Exception:  # noqa: BLE001
                fr = 0.0
        cost = fr * float(lp.NEAR_ROUNDS) * float(lp.FARM_COLLECT)
        out.append(MItem(f"sell:{typ}#{int(tv.id)}", float(cost), None,
                         ("sell", int(tv.id), typ, float(tv.x), float(tv.y)), cash=-v))
    return out


def kill_items(root: Any, me: int, p2: Any, budget: float, pay_h: float = 0.0,
               notes: dict | None = None) -> list[MItem]:
    """L7's items: each unlocked send of the root's menu, copies ``send:<set>#i`` (i requires i - 1) up to
    ``KILL_MAX_COPIES`` and the budget. Round 6 item 6: a send's cost is its price less the income it adds over the
    FW-near payouts ``pay_h`` (the measure's own term), at least 0; ``cash`` stays its price (the budget).

    Round 7 item 7: the copies of one send are capped by the queue rule too (:func:`kill_queue_cap`: the sends of a
    set are submitted at the root tick, so at most the queue's free places are accepted); ``notes`` (a dict) gets the
    cap and the sends whose copies ``KILL_MAX_COPIES`` cut below the budget's and the queue's limit (then the space is
    not exhaustive)."""
    o = root.observe(int(me), since_tick=int(root.tick))
    qcap = kill_queue_cap(root, me)
    out = []
    cut: list[str] = []
    for so in getattr(o, "send_menu", None) or ():
        c = float(so.cost or 0.0)
        if not so.unlocked or c <= 0.0:
            continue
        gain = max(0.0, float(getattr(so, "income_change", 0.0) or 0.0)) * float(pay_h)
        lim = min(int(float(budget) // c), qcap)
        n = min(int(p2.KILL_MAX_COPIES), lim)
        if n < lim:
            cut.append(f"{so.bloonset}: {n} of {lim}")
        prev = None
        for i in range(1, n + 1):
            k = f"send:{so.bloonset}#{i}"
            out.append(MItem(k, max(0.0, c - gain), prev, ("send", str(so.bloonset), i), cash=c))
            prev = k
    if notes is not None:
        notes.update({"queue_cap": qcap, "copies_cut_by_KILL_MAX_COPIES": cut})
    return out


def kill_queue_cap(root: Any, me: int) -> int:
    """The sends a set submitted at once can have accepted: the queue's places (SEND_QUEUE_SIZE waiting plus the head
    spawning) less our waves queued against him now."""
    try:
        from bloonsim.constants import SEND_QUEUE_SIZE
    except Exception:  # noqa: BLE001
        SEND_QUEUE_SIZE = 6
    try:
        queued = int(root.queued_against(int(me)))
    except Exception:  # noqa: BLE001
        queued = 0
    return max(0, int(SEND_QUEUE_SIZE) - queued)  # round 8: the "+ 1" (head) over-offered in the search (r8a)


class RushTest:
    """``test(S)`` of :func:`cheapest_defence` (module docstring)."""

    def __init__(self, root: Any, gd: Any, me: int, opp: int, rush_rows: Sequence[tuple], timing: str,
                 land: int, ctx_rows: Sequence[tuple] = (), extra_rounds: int = 0) -> None:
        from bloonsim.fast import Rollout
        from bloonsim.fast.rollout import StopWhen
        from bloonsim.lab.answers import ENACT_TICKS, _gaps
        from bloonsim.match.snapshot import clone_state

        self.me, self.opp, self.timing, self.land = int(me), int(opp), str(timing), int(land)
        self.rows = sorted(rush_rows, key=lambda x: (int(x[0]), int(x[3])))
        self.ctx = sorted(ctx_rows, key=lambda x: (int(x[0]), int(x[3])))
        st = clone_state(root.state, drop_events=True)
        self.cash0 = float(st.players[self.me].cash)
        st.players[self.me].cash = float(st.players[self.me].cash) + GRANT_CASH
        self.rich = Rollout(st, gd, require_native=False)
        try:  # the root's round clock (ladder_lib.clock) carried to the granted clone
            from ladder_lib.clock import clock_like

            self.rich = clock_like(root, self.rich)
        except Exception:  # noqa: BLE001
            pass
        self.plain = root.clone()
        self.t0 = int(root.tick)
        last_round = max((int(x[1]) for x in self.rows), default=int(getattr(root, "round", 1) or 1))
        lb: list[int | None] = [None, None]
        lb[self.me] = 1
        # round 6 item 6: the horizon runs ``extra_rounds`` past the rush's rounds, so a sale's lost defence shows
        # in the rounds after the rush too (the baseline over the same horizon)
        self.end_round = last_round + int(extra_rounds)
        self.stop = StopWhen(lives_below=(lb[0], lb[1]), round_reached=self.end_round + 1)
        self.t_first = int(self.rows[0][0]) if self.rows else self.t0
        self.t_buy = self.t0 if self.timing == "pre" else max(self.t0, self.t_first + int(ENACT_TICKS))
        self.g_same, self.g_change = _gaps()
        self.runs = 0
        self.ticks = 0
        self.baseline = self._lost(self.rich.clone(), (), rush=False)

    def _his(self, c: Any, rush: bool) -> None:
        for at, _rnd, _sl, _q, a in (list(self.ctx) + (list(self.rows) if rush else [])):
            if int(at) >= int(c.tick):
                c.submit(self.opp, a, at_tick=int(at))

    def budget(self) -> float:
        """The cash the set is bought from (the sales' sell value is added by the set's net cash): the root's (pre);
        at the buy tick with the rush and his rows on, nothing bought (react)."""
        if self.timing == "pre":
            return self.cash0
        c = self.plain.clone()
        self._his(c, True)
        if self.t_buy > int(c.tick):
            c.step(self.t_buy - int(c.tick), stop=self.stop)
        return float(c.observe(self.me, since_tick=int(c.tick)).me.cash or 0.0)

    def _lost(self, c: Any, S: Sequence[MItem], rush: bool = True) -> float:
        from bloonsim.match.actions import PlaceTower, SellTower, UpgradeTower

        self.runs += 1
        lives0 = int(c.lives(self.me))
        self._his(c, rush)
        if S:
            if self.t_buy > int(c.tick):
                self.ticks += int(c.step(self.t_buy - int(c.tick), stop=self.stop))
            t = int(c.tick)
            off = 0
            sells = [m for m in S if m.data[0] == "sell"]
            for m in sells:
                c.submit(self.me, SellTower(int(m.data[1])), at_tick=t + off)
                off += 0 if self.timing == "pre" else int(self.g_change)
            if sells and self.timing == "pre":
                off = 1  # the places a tick after the sales (a sold tower's spot is free)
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
                     timing: str, params: Any, cap_s: float = 300.0, land: int = 2,
                     ctx_rows: Sequence[tuple] = (), extra_rounds: int = 0) -> dict[str, Any]:
    """S9's defence drill (module docstring)."""
    if timing not in ("pre", "react"):
        raise ValueError(f"timing {timing!r}: pre or react")
    test = RushTest(root, gd, me, opp, rush_rows, timing, land, ctx_rows, extra_rounds)
    budget = test.budget()
    its = sorted(items, key=lambda m: 0 if m.net_cash < 0 else 1)  # the sales first (mono.MItem.cash)
    sc = min_cost(its, test, budget, params, cap_s=cap_s, max_sets=int(getattr(params, "FRONTIER_MAX_SETS", 5000)),
                  max_neg=int(getattr(params, "DRILL_MAX_SELLS", 2)))
    zero = sorted((c, s) for c, t, s in sc.tested if t <= 1e-9)
    cheapest = zero[0][0] if zero else None
    holds = [{"cost": round(c, 1), "set": list(s)} for c, s in zero if cheapest is not None and c <= cheapest + 1e-6]
    n_sell = sum(1 for m in its if m.net_cash < 0)
    return {"timing": timing, "root_tick": int(root.tick), "buy_tick": test.t_buy, "first_rush_tick": test.t_first,
            "horizon_end_round": test.end_round,
            "rush_rows": len(test.rows), "his_other_rows": len(test.ctx), "baseline_lost": test.baseline,
            "budget": round(budget, 1), "sell_items": n_sell,
            "sold_in_holds": sorted({k for h in holds for k in h["set"] if str(k).startswith("sell:")}),
            "lost_without_defence": next((t for c, t, s in sc.tested if not s), None),
            "holds": holds, "verdict": "holds" if holds else
            ("cannot be defended within the budget" if not sc.counts.get("capped") else "capped before a holding set"),
            "staircase": sc.to_dict(), "forks": test.runs, "ticks": test.ticks,
            "approximations": [
                "sales: at most DRILL_MAX_SELLS per set; a sale's cost is the farm output it gives up (FW near)"
                if n_sell else "no sell items (DRILL_SELLS off or nothing to sell)",
                "his rows (rush and the rest) are his recorded rows at their ticks: his reaction as recorded, no model",
                "defence items: places at the search's kept spots and their tiers (mono.defence_items)"]}


class KillTest:
    """``test(S)`` of :func:`cheapest_kill` (module docstring)."""

    def __init__(self, root: Any, gd: Any, me: int, opp: int, his_rows: Sequence[tuple], end_round: int,
                 react: Mapping[str, Any] | None = None, income_price: float = 0.0) -> None:
        from bloonsim.fast import Rollout
        from bloonsim.fast.rollout import StopWhen
        from bloonsim.match.snapshot import clone_state

        self.me, self.opp = int(me), int(opp)
        self.gd = gd
        #: round 6 item 5: his field played by ``opponent.policy.OpponentPolicy`` on top of his recorded rows
        #: ({dtype, loadout, u_latency, u_spend, period}); None: his recorded rows only
        self.react = dict(react) if react else None
        self.react_log: list[Any] = []
        self.rows = sorted(his_rows, key=lambda x: (int(x[0]), int(x[3])))
        st = clone_state(root.state, drop_events=True)
        self.cash0 = float(st.players[self.me].cash)
        st.players[self.me].cash = float(st.players[self.me].cash) + GRANT_CASH
        self.rich = Rollout(st, gd, require_native=False)
        try:
            from ladder_lib.clock import clock_like

            self.rich = clock_like(root, self.rich)
        except Exception:  # noqa: BLE001
            pass
        # the recorded opponent's engine lives are raised by league.game.LIVES_OFFSET (he never dies in the ladder
        # game): his real lives are the engine's minus the offset
        from bloonsim.league.game import LIVES_OFFSET

        self.off = int(LIVES_OFFSET) if int(root.lives(self.opp)) > int(LIVES_OFFSET) else 0
        lb: list[int | None] = [None, None]
        lb[self.me] = 1
        lb[self.opp] = 1 + self.off
        self.stop = StopWhen(lives_below=(lb[0], lb[1]), round_reached=int(end_round) + 1)
        self.end_round = int(end_round)
        self.runs = 0
        self.ticks = 0
        self.last: dict[str, Any] = {}
        self.baseline = self._left(self.rich.clone(), ())

    def _left(self, c: Any, S: Sequence[MItem]) -> float:
        from bloonsim.match.actions import SendBloons

        self.runs += 1
        for at, _rnd, _sl, _q, a in self.rows:
            if int(at) >= int(c.tick):
                c.submit(self.opp, a, at_tick=int(at))
        t = int(c.tick)
        for k, m in enumerate(S):
            c.submit(self.me, SendBloons(str(m.data[1])), at_tick=t + k)
        if self.react is None:
            self.ticks += int(c.step(60000, stop=self.stop))
        else:
            self._play_reacting(c, t if S else None)
        his, mine = int(c.lives(self.opp)) - self.off, int(c.lives(self.me))
        self.last = {"his_lives": his, "my_lives": mine, "tick": int(c.tick)}
        return float(max(0, his))

    def _play_reacting(self, c: Any, rush_tick: int | None) -> None:
        """Round 6 item 5: step to the window end with his side played by an ``OpponentPolicy`` made on the fork's
        own state at the rush (``make_policy``: his seat type, the median draws), deciding every ``period`` ticks."""
        from bloonsim.opponent.instant import ReactionView
        from bloonsim.opponent.policy import make_policy

        rc = self.react or {}
        pol = make_policy(rc["dtype"], c.state, self.opp, self.gd, u_latency=float(rc.get("u_latency", 0.5)),
                          u_spend=float(rc.get("u_spend", 0.5)), loadout=tuple(rc.get("loadout") or ()),
                          rush_tick=rush_tick)
        period = max(1, int(rc.get("period", 30)))
        acts_n = 0
        while True:
            ran = int(c.step(period, stop=self.stop))
            self.ticks += ran
            if ran <= 0 or c.stopped or c.over:
                break
            if pol.idle:
                continue
            tw = frozenset(int(i) for i in c.state.sides[self.opp].towers) if pol.wants_towers else None
            view = ReactionView(tick=int(c.tick), lives=int(c.lives(self.opp)) - self.off, started=[], results=[],
                                names=[], cash=float(c.cash(self.opp)), towers=tw)
            for a in pol.decide(view):
                c.submit(self.opp, a, at_tick=int(c.tick))
                acts_n += 1
        self.react_log.append({"rush_tick": rush_tick, "type": getattr(rc["dtype"], "name", None),
                               "latency": pol.latency_ticks, "spend": round(pol.spend_fraction, 3), "acts": acts_n})

    def __call__(self, S: Sequence[MItem]) -> float:
        return self._left(self.rich.clone(), S)


def cheapest_kill(root: Any, gd: Any, me: int, opp: int, his_rows: Sequence[tuple], items: Sequence[MItem],
                  end_round: int, params: Any, cap_s: float = 300.0,
                  react: Mapping[str, Any] | None = None, item_notes: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """L7 (module docstring). Round 7 item 7: ``exhaustive`` says whether every set of the space (sends submitted at
    the root tick, within the budget and the queue's free places) was tested, and ``not_exhaustive`` why not."""
    test = KillTest(root, gd, me, opp, his_rows, end_round, react)
    budget = test.cash0
    qcap = kill_queue_cap(root, me)
    sc = min_cost(items, test, budget, params, cap_s=cap_s, max_sets=int(getattr(params, "FRONTIER_MAX_SETS", 5000)),
                  max_pos=qcap)
    not_exh = []
    if sc.counts.get("capped"):
        not_exh.append(f"min_cost capped (time or FRONTIER_MAX_SETS) at cost {sc.counts.get('capped_at')}")
    for x in (item_notes or {}).get("copies_cut_by_KILL_MAX_COPIES") or ():
        not_exh.append(f"copies cut by KILL_MAX_COPIES: {x}")
    zero = sorted((c, s) for c, t, s in sc.tested if t <= 1e-9)
    cheapest = zero[0][0] if zero else None
    kills = [{"cost": round(c, 1), "set": list(s)} for c, s in zero if cheapest is not None and c <= cheapest + 1e-6]
    least = min(((t, c, s) for c, t, s in sc.tested), default=None)
    return {"root_tick": int(root.tick), "end_round": int(end_round), "his_rows": len(test.rows),
            "his_lives_at_root": int(root.lives(opp)) - test.off, "lives_offset": test.off,
            "his_lives_no_sends": test.baseline, "budget": round(budget, 1), "items": len(items),
            "queue_cap": qcap, "exhaustive": not not_exh, "not_exhaustive": not_exh,
            "kills": kills, "verdict": "kills" if kills else
            ("no kill within the budget" if not sc.counts.get("capped") else "capped before a kill"),
            "least_lives_left": None if least is None else
            {"lives": least[0], "cost": round(least[1], 1), "set": list(least[2])},
            "staircase": sc.to_dict(), "forks": test.runs, "ticks": test.ticks,
            "reacting": None if react is None else {
                "type": getattr(react.get("dtype"), "name", None), "evidence": react.get("evidence"),
                "u_latency": react.get("u_latency", 0.5), "u_spend": react.get("u_spend", 0.5),
                "runs": test.react_log[:3], "runs_n": len(test.react_log)},
            "approximations": [
                "his defence as recorded" if react is None else
                "his recorded rows plus an OpponentPolicy (his seat type, median draws) made on the fork's own state "
                "at our rush, deciding every period ticks",
                "the sends submitted at the root tick, one a tick; cost = price less the income added over the "
                "FW-near payouts (at least 0)", "cash only (no sales fund a kill)"]}


def main_drill(argv: Sequence[str] | None = None) -> int:
    """``ladder.py drill-defence --version V --fid F --round K [--loadout own|pro] [--timing pre react] [--cap-s S]
    [--kill] [--set ...]``: the S9 check: the bot's position at T(K+1) of its ladder game (``replay_main`` root at
    round K+1) against the match's recorded sends of round K+1 (the opponent's rows of that round), his other rows
    on as recorded, both timings; ``--kill``: L7 from the same root against his defence as recorded."""
    import argparse
    import dataclasses
    import json
    import sys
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
    ap.add_argument("--timing", nargs="*", default=["pre", "react"])
    ap.add_argument("--cap-s", type=float, default=240.0)
    ap.add_argument("--kill", action="store_true", help="also L7 (cheapest_kill) from the same root")
    ap.add_argument("--set", nargs="*", default=[])
    ap.add_argument("--procs", type=int, default=1, help="with several seats: drills at a time (child processes)")
    ap.add_argument("--from-line", default=None, choices=("best",), dest="from_line",
                    help="round 8: start from the stored search result's best line at T(K+1) on the record clock "
                         "(default: the bot's ladder-game position on its own clock)")
    ap.add_argument("--line-tag", default="", dest="line_tag", help="the stored result's tag (<seat>_r<K>.<tag>.json)")
    a = ap.parse_args(argv)
    from ladder_lib.search2 import expand_fids

    fids = expand_fids(str(a.fid).split(","))
    if len(fids) > 1:
        # round 7 item 9: several seats (--fid all, map:<name> or a comma list): one child process per seat
        import sys
        import time

        from bloonsim.league import version as V
        from bloonsim.league.takeover import run_procs

        from ladder_lib.game import script_path

        root_ = Path(__file__).resolve().parents[2]
        vid_ = str(G.resolve_version(a.version).get("id"))
        jobs = []
        for fid in fids:
            cmd = V.game_cmd(root_, str(script_path()), "drill-defence", "--version", a.version, "--fid", fid,
                             "--round", str(a.k), "--loadout", a.loadout, "--timing", *a.timing, "--cap-s",
                             str(a.cap_s), *(["--kill"] if a.kill else []),
                             *(["--from-line", a.from_line, "--line-tag", a.line_tag] if a.from_line else []),
                             *(["--set", *a.set] if a.set else []))
            jobs.append((fid, cmd, ladder_out(vid_, a.loadout, a.k) / "search2" / "_proc" /
                         f"{safe(fid)}_drill_r{int(a.k) + 1}.log"))
        print(f"drill-defence {vid_} r{a.k}: {len(jobs)} seats, {a.procs} at a time", flush=True)
        t0 = time.perf_counter()
        # a child's own cap: the defence timings and the kill each get cap_s, plus the main replay
        run_procs(jobs, int(a.procs), float(a.cap_s) * (len(a.timing) + (1 if a.kill else 0)) + 600.0,
                  lambda fid, rc, log: print(f"{fid}: rc {rc} (log {log})", flush=True))
        print(f"drill-defence: wall {time.perf_counter() - t0:.0f} s", file=sys.stdout)
        return 0
    p2 = _p2_from(a.set)
    version = G.resolve_version(a.version)
    vid = str(version.get("id"))
    fx = fixture_any(a.fid, vid, a.loadout)
    od = ladder_out(vid, a.loadout, a.k)
    k1 = int(a.k) + 1
    line_info = None
    if a.from_line:
        # round 8 item 3: the start is a searched line's end state on the record clock: the stored result's best line
        # replayed on the search's own root (record clock, his recorded rows) to T(k+1)
        from ladder_lib.search2 import search2_round

        rf = Path(od) / "search2" / f"{safe(a.fid)}_r{int(a.k)}{('.' + a.line_tag) if a.line_tag else ''}.json"
        stored = json.loads(rf.read_text(encoding="utf-8"))
        bl = stored.get("best_line")
        if not bl or bl.get("error") or not bl.get("acts"):
            print(f"drill {a.fid}: {rf} has no best_line with inputs ({(bl or {}).get('error')})", file=sys.stderr)
            return 2
        dr = search2_round(fx, version, int(a.k), a.loadout, p2, od, drill_from=bl)
        gs = dr["gs"]
        gd, me, opp = gs.gd, int(dr["me"]), int(dr["opp"])
        root = dr["drill_root"]
        his = [x for x in dr["pro_rows"] if int(x[0]) >= int(root.tick)]
        line_info = {"file": str(rf), "best_line_v": bl.get("v"), "by": bl.get("by"), "replayed_v": dr["vector"],
                     "tick": dr["tick"], "dead": dr["dead"], "round_clock": dr["round_clock"]}
        print(f"drill {a.fid}: from the best line of {rf.name} ({bl.get('by')}, {bl.get('v')}); replayed to tick "
              f"{dr['tick']} vector {dr['vector']} clock {dr['round_clock']}", flush=True)
    else:
        main = replay_main(fx, version, "fast", a.loadout, k1,
                           Path(od) / "search2" / f"{safe(a.fid)}_drill_main.jsonl.gz", root_round=k1)
        gs = main["gs"]
        gd, me, opp = gs.gd, int(gs.b), int(gs.p)
        root = main["root"]
        # the rush: the opponent's recorded sends (and powers) of round k+1, from the root on; his other rows (his
        # build and reaction as recorded) from the root on
        his = [x for x in main["pro_rows"] if int(x[2]) == opp and int(x[0]) >= int(root.tick)]
    rush = [x for x in his if int(x[1]) == k1 and type(x[4]).__name__ in ("SendBloons", "ActivatePower")]
    rush_ids = {id(x) for x in rush}
    ctx_rows = [x for x in his if id(x) not in rush_ids]
    kinds: dict[str, int] = {}
    for x in his:
        kinds[f"r{int(x[1])}:{type(x[4]).__name__}"] = kinds.get(f"r{int(x[1])}:{type(x[4]).__name__}", 0) + 1
    print(f"drill {a.fid}: root tick {int(root.tick)}; the opponent's rows from the root by round and kind {kinds}",
          flush=True)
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
    sells = sell_items(root, me, gd, asrc.eco, lp) if p2.DRILL_SELLS else []
    out = {"fid": a.fid, "version": a.version, "loadout": a.loadout,
           "position": (f"T({k1}) of the stored best line on the record clock" if line_info else
                        f"T({k1}) of the ladder game"), "from_line": line_info,
           "rush": f"the match's recorded round-{k1} sends of the opponent ({len(rush)} rows)",
           "his_other_rows": len(ctx_rows), "items": len(items), "sell_items": [m.key for m in sells], "results": {}}
    for tm in a.timing:
        r = cheapest_defence(root, gd, me, opp, rush, sells + items, tm, p2, cap_s=float(a.cap_s),
                             land=int(p2.LAND_TICKS), ctx_rows=ctx_rows, extra_rounds=int(p2.DRILL_EXTRA_ROUNDS))
        out["results"][tm] = r
        print(f"drill {a.fid} T({k1}) timing {tm}: rush rows {r['rush_rows']} his other rows {r['his_other_rows']} "
              f"first {r['first_rush_tick']} buy at {r['buy_tick']} budget {r['budget']} sell items "
              f"{r['sell_items']} baseline lost {r['baseline_lost']} lost without defence {r['lost_without_defence']} "
              f"-> {r['verdict']} {json.dumps(r['holds'][:3])} sold in holds {r['sold_in_holds']} forks {r['forks']} "
              f"staircase {json.dumps(r['staircase']['staircase'][:6])} mono {json.dumps(r['staircase']['mono_check'])}",
              flush=True)
    if a.kill:
        end_round = k1 + int(p2.KILL_ROUNDS) - 1
        # the FW-near payouts (the measure's term) price a send's income gain (round 6 item 6)
        from ladder_lib.params import ref_dir
        from ladder_lib.table import Context

        refs = {}
        for f in sorted(ref_dir().glob("*.json")):
            try:
                refs[f.stem] = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
        pay_h, _rounds_h = Context(refs).near(k1, lp.NEAR_ROUNDS, gd)
        knotes: dict[str, Any] = {}
        kitems = kill_items(root, me, p2, float(root.observe(me, since_tick=int(root.tick)).me.cash or 0.0),
                            float(pay_h), notes=knotes)
        react = None
        if p2.KILL_REACTING:  # round 6 item 5: his seat type from his record, the policy made mid-match
            from bloonsim.league import paths as LP
            from bloonsim.league.pool import record_towers
            from bloonsim.league.reacting import seat_type
            from bloonsim.players.pro import load_records

            rec_ = load_records(str(LP.records_dataset(gs.dataset, mid)))[mid]
            dtype, ev = seat_type(rec_, opp, gd=gd)
            react = {"dtype": dtype, "evidence": ev, "loadout": tuple(record_towers(rec_, opp)),
                     "u_latency": 0.5, "u_spend": 0.5, "period": 30}
        r = cheapest_kill(root, gd, me, opp, his, kitems, end_round, p2, cap_s=float(a.cap_s), react=react,
                          item_notes=knotes)
        r["pay_h"] = round(float(pay_h), 2)
        out["kill"] = r
        if r.get("reacting"):
            r["reacting"]["evidence"] = json.loads(json.dumps(r["reacting"].get("evidence"), default=str))
        print(f"kill {a.fid} T({k1}) to the end of round {end_round}: his rows {r['his_rows']} budget {r['budget']} "
              f"items {r['items']} his lives with no sends {r['his_lives_no_sends']} -> {r['verdict']} "
              f"{json.dumps(r['kills'][:3])} least left {json.dumps(r['least_lives_left'])} forks {r['forks']} "
              f"staircase {json.dumps(r['staircase']['staircase'][:6])} mono {json.dumps(r['staircase']['mono_check'])} "
              f"pay_h {r['pay_h']} queue cap {r['queue_cap']} exhaustive {r['exhaustive']} "
              f"{json.dumps(r['not_exhaustive'])} reacting {json.dumps(r.get('reacting'), default=str)}",
              flush=True)
    p = Path(od) / "search2" / f"{safe(a.fid)}_drill_r{k1}{'.line_' + (a.line_tag or 'none') if a.from_line else ''}.json"
    write_json(p, out)
    print(f"-> {p}")
    return 0


__all__ = ["KillTest", "RushTest", "cheapest_defence", "cheapest_kill", "kill_items", "main_drill", "sell_items"]
