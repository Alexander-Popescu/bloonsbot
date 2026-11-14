"""Show the table core's M0 fixes working by running the real code in the situation each was written for
(``docs/REPORT_2026-11-12_STATE_AND_BLOCKERS.md`` §4 items 1, 2, 3, 8, 13, 14; commit b31ea77b). Not a test suite:
each subcommand builds or loads a state, runs the real ``TablesPlayer`` / ``RuleCoreV2`` / ``LiveLoop`` code, and
prints what happened, ending with ``SHOWN`` / ``NOT SHOWN`` lines for its checks.

    python tools/probe_core.py game     [--map park] [--seed 1] [--max-round 10] [--out PATH] ...
    python tools/probe_core.py analyse  PATH [--match-json PATH]
    python tools/probe_core.py reserve
    python tools/probe_core.py emergency
    python tools/probe_core.py live
    python tools/probe_core.py spikes   [--seeds 1,2,3,4,5] [--late]
    python tools/probe_core.py replay   [--session DIR] [--ticks 2400 3200]

* ``game``: one headless game, the table player (p0, ``--record-tables`` log) against the scripted opponent (p1,
  ``--opponent``, default ``meta``), then ``analyse`` of its log and the match: item 1 (hold-back while lives fall,
  held-back runs, the ``rows_predate_last_action`` decisions), item 2 (the reserve by round, eco / farm spends cut
  by it, defence answers not blocked by it), item 4 (actions refused for insufficient cash, decisions costing more
  than cash plus their own sells) and item 5 (exactly one opening spikes action). The log and a match summary
  (``<out>.match.json``) are written; ``analyse`` re-reads them.
* ``reserve``: synthetic tables (``RuleCoreV2`` on a TableSet): ``reserve_by_round`` at rounds 1-25, an eco send and
  a farm purchase cut by the reserve, a defence answer to a failing hold not blocked by it.
* ``emergency``: synthetic tables: the hold fails and every passing answer costs more than cash plus its own sells:
  the emergency picks an affordable row or the hold, never an unaffordable one.
* ``live``: the real ``LiveLoop._act`` / ``_decide`` with a ``TablesPlayer`` on a scenario match and a holding
  enactor: a transaction held behind a running one, a transaction whose submit raised, a queued transaction
  cancelled; the core's memory (labels, last-action tick, the player's acted ticks) before and after each.
* ``spikes``: short games (rounds 1-2) per seed: the drawn spike tick / route fraction differ by seed and repeat for
  the same seed; ``--late``: the drawn tick is set after round 1's end (the core's memory preset) and the spikes are
  placed in round 2.
* ``replay``: ``tools/replay_session.py`` (``tables_at``) on a recorded session: the class that decides and its
  reasons (rule tags).

Output files go under the main checkout's ``game_data/league/smoke/`` (``--out``).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SMOKE = Path("/Users/alex/Documents/Programming Projects/bloonsBot/game_data/league/smoke")
SESSION = Path("/Users/alex/Documents/Programming Projects/bloonsBot/game_data/live_sessions/arena_20261107T210808Z")
LIVE_TOWERS = "BananaFarm,Bloonchipper,MonkeyAce"  # the sim allows 3 towers; a loadout with a pro opening line
META_TOWERS = "Bloonchipper,BananaFarm,MonkeyApprentice"
RHS = "TrackPower_RedHotSpikes"
TICK = 1000


def say(*a: Any) -> None:
    print(*a, flush=True)


def verdict(ok: bool, what: str) -> bool:
    say(f"{'SHOWN' if ok else 'NOT SHOWN'}: {what}")
    return ok


# ==================================================================================================================
# game
# ==================================================================================================================

def _late_core(seed: int, late_tick: int) -> Any:
    """A ``RuleCoreV2`` whose memory, after every reset, already holds a spike tick of ``late_tick`` (the draw done,
    as if round 1 ended before the drawn tick); everything else is the live core."""
    from dataclasses import dataclass

    from bloonsim.decision_core.rules import RuleCoreV2

    @dataclass
    class LateSpikes(RuleCoreV2):
        late_tick: int = 0

        def reset(self) -> None:
            super().reset()
            self.mem.spike_at = int(self.late_tick)

    return LateSpikes(seed=int(seed), late_tick=int(late_tick))


def _drawn_core(seed: int, offset: int, frac: float) -> Any:
    """A ``RuleCoreV2`` whose spike draws (``mem.rng``: tick offset into round 1, route fraction) are preset after
    every reset (to replay a game drawn under another rule, e.g. the ``random.Random`` draw before ``spike_draws``)."""
    from dataclasses import dataclass

    from bloonsim.decision_core.rules import RuleCoreV2

    @dataclass
    class Drawn(RuleCoreV2):
        draw: tuple = (0, 0.0)

        def reset(self) -> None:
            super().reset()
            self.mem.rng = tuple(self.draw)

    return Drawn(seed=int(seed), draw=(int(offset), float(frac)))


def play(*, map_name: str, seed: int, max_round: int | None, max_ticks: int | None, towers0: str, towers1: str,
         opponent: str, lab_budget_s: float, workers: int, out: Path, core_seed: int, core: Any = None,
         echo: bool = False) -> tuple[Any, Any, float]:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision_core.player import TablesPlayer
    from bloonsim.live.declog import JsonlWriter
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.runner import PlayerSlot, run_headless_match
    from bloonsim.players.idle import IdlePlayer
    from bloonsim.players.scripted import ScriptedPlayer, load_strategy

    gd = load_game_data()
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    sink = JsonlWriter(str(out))
    p0 = TablesPlayer(gd, workers=int(workers), log_sink=sink, towers=tuple(t for t in towers0.split(",") if t),
                      lab_budget_s=float(lab_budget_s), background=False, seed=int(core_seed), core=core,
                      echo=say if echo else None)
    p1 = IdlePlayer() if opponent == "idle" else ScriptedPlayer(load_strategy(opponent))
    cfg = MatchConfig(map_name=map_name, seed=int(seed), max_round=max_round, max_ticks=max_ticks,
                      loadouts=(Loadout(tuple(towers0.split(","))), Loadout(tuple(towers1.split(",")))),
                      data_fingerprint=gd.fingerprint)
    t0 = time.perf_counter()
    try:
        match = run_headless_match(cfg, (PlayerSlot(p0), PlayerSlot(p1)), gd,
                                   max_ticks=max_ticks if max_ticks is not None else 60 * 60 * 60)
    finally:
        p0.close()
    return match, p0, time.perf_counter() - t0


def match_summary(match: Any, p0: Any, wall: float) -> dict[str, Any]:
    """What ``analyse`` needs from the match beyond the log: the result, our accepted / refused actions, the core's
    spike draw, the player's forgotten decisions and report."""
    st = match.state
    acts = []
    for tick, sa in match.action_log:
        if int(sa.player) != 0:
            continue
        a = sa.action
        acts.append({"tick": int(tick), "seq": int(sa.seq), "kind": type(a).__name__,
                     "power": getattr(a, "power", None), "x": getattr(a, "x", None), "y": getattr(a, "y", None),
                     "repr": repr(a)[:160]})
    res = []
    for r in st.action_results:
        if int(r.player) != 0:
            continue
        res.append({"tick": int(r.tick), "seq": int(r.seq), "kind": type(r.action).__name__, "accepted": bool(r.accepted),
                    "reason": None if r.reason is None else str(getattr(r.reason, "value", r.reason)),
                    "info": {k: (v if isinstance(v, (int, float, str, bool, type(None))) else repr(v))
                             for k, v in dict(r.info or {}).items()},
                    "repr": repr(r.action)[:160]})
    mem = getattr(getattr(p0, "core", None), "mem", None)
    return {"result": repr(match.result), "tick": int(match.tick), "round": int(st.round.current),
            "lives": [int(st.players[0].lives), int(st.players[1].lives)], "wall_s": round(wall, 1),
            "actions": acts, "results": res,
            "spike_at": getattr(mem, "spike_at", None), "spike_frac": getattr(mem, "spike_frac", None),
            "core_seed": getattr(getattr(p0, "core", None), "seed", None),
            "forgotten": [list(x) for x in getattr(p0, "forgotten", [])],
            "report": {k: v for k, v in p0.report().items() if k != "notes"}, "notes": list(p0.notes[-40:])}


def cmd_game(a: Any) -> int:
    out = Path(a.out) if a.out else SMOKE / f"probe_game_{a.map}_s{a.seed}.jsonl"
    say(f"game: {a.map} seed {a.seed} p0 tables ({a.towers0}, core seed {a.core_seed}) vs {a.opponent} "
        f"({a.towers1}), max round {a.max_round}, lab budget {a.lab_budget_s} s; log {out}")
    core = None
    if a.spike_draw:
        off, fr = a.spike_draw.split(":")
        core = _drawn_core(a.core_seed, int(off), float(fr))
        say(f"spike draw preset: tick offset {int(off)} into round 1, route fraction {float(fr)}")
    match, p0, wall = play(map_name=a.map, seed=a.seed, max_round=a.max_round, max_ticks=a.max_ticks,
                           towers0=a.towers0, towers1=a.towers1, opponent=a.opponent, lab_budget_s=a.lab_budget_s,
                           workers=a.workers, out=out, core_seed=a.core_seed, core=core, echo=a.echo)
    summ = match_summary(match, p0, wall)
    mj = Path(str(out) + ".match.json")
    mj.write_text(json.dumps(summ, default=str), encoding="utf-8")
    say(f"result {summ['result']} at t{summ['tick']} round {summ['round']}, lives {summ['lives']}, wall {wall:.0f} s; "
        f"match summary {mj}")
    return analyse(out, summ)


def cmd_analyse(a: Any) -> int:
    out = Path(a.path)
    mj = Path(a.match_json) if a.match_json else Path(str(out) + ".match.json")
    summ = json.loads(mj.read_text(encoding="utf-8")) if mj.exists() else None
    return analyse(out, summ)


_PREDATE_PLAYER = re.compile(r"tables predate our last action \(t(-?\d+);")
_PREDATE_CORE = re.compile(r"predate our last action \(t(-?\d+)\)")


def _held_predate(r: dict[str, Any]) -> int | None:
    """The acted tick of a record held back because its rows predate our last action (player or core R9)."""
    hb = r.get("held_back") or ""
    m = _PREDATE_PLAYER.search(hb)
    if m:
        return int(m.group(1))
    d = r.get("decision") or {}
    if d.get("how") == "r9":
        m = _PREDATE_CORE.search(d.get("reason") or "")
        if m:
            return int(m.group(1))
    return None


def analyse(path: Path, summ: dict[str, Any] | None) -> int:
    from bloonsim.decision_core.record import read

    rows = sorted(read(path), key=lambda r: (int(r["tick"]), int(r.get("seq") or 0)))
    say(f"\n== log {path}: {len(rows)} tables/1 records, rounds {rows[0]['round'] if rows else '-'}.."
        f"{rows[-1]['round'] if rows else '-'}")
    if not rows:
        return 1
    ok_all = True
    # ---- lives timeline ----
    drops = []
    prev = None
    for r in rows:
        lv = (r.get("lives") or [None])[0]
        if prev is not None and lv is not None and lv < prev:
            drops.append((int(r["tick"]), int(r["round"] or 0), prev, lv))
        prev = lv if lv is not None else prev
    lost = sum(p - q for _t, _r, p, q in drops)
    say(f"lives: start {rows[0]['lives'][0]}, end {rows[-1]['lives'][0]}; {lost} lost over {len(drops)} drops; "
        f"first drops {[(t, f'r{rd}', f'{p}->{q}') for t, rd, p, q in drops[:8]]}")
    falling_n = sum(1 for r in rows if r.get("lives_falling"))
    say(f"records with lives falling (player's 300-tick window): {falling_n}")

    # ---- item 1: the hold-back ----
    say("\n== item 1: acts while lives fall; hold-back at most max_holdback_ticks (120)")
    held = [r for r in rows if r.get("held_back")]
    r9 = [r for r in rows if (r.get("decision") or {}).get("how") == "r9"]
    pre = [(r, _held_predate(r)) for r in rows]
    pre = [(r, t) for r, t in pre if t is not None]
    say(f"records {len(rows)}: held back by the player {len(held)} (reasons "
        f"{sorted({re.sub(r'[0-9]+', 'N', str(r['held_back']))[:48] for r in held})}), core R9 holds {len(r9)}; "
        f"held back because the rows predate our last action: {len(pre)} of {len(rows)} "
        f"({100.0 * len(pre) / len(rows):.1f} %)")
    fall_held = [(r, t) for r, t in pre if r.get("lives_falling")]
    gaps = [int(r["tick"]) - t for r, t in pre]
    over = [(int(r["tick"]), t) for r, t in pre if int(r["tick"]) - t >= 120]
    say(f"predate-held records while lives fell: {len(fall_held)} {[(int(r['tick']), t) for r, t in fall_held[:6]]}")
    say(f"predate-held: ticks since our last action max {max(gaps, default=None)}, at or over 120: {len(over)} "
        f"{over[:6]}")
    # after each action: the first decision taken (not held for predating rows), how long after the action
    waits = []
    for r, t in pre:
        nxt = next((x for x in rows if int(x["tick"]) > int(r["tick"]) and _held_predate(x) is None
                    and not x.get("held_back")), None)
        if nxt is not None:
            waits.append((int(nxt["tick"]) - t, t, int(nxt["tick"])))
    waits = sorted(set(waits), reverse=True)
    say(f"after an action whose rows were held back: (ticks to the next decision, action tick, decision tick), "
        f"longest {waits[:5]}")
    # runs of consecutive held records (any reason) and their span to the next decided record
    runs = []
    cur: list[dict[str, Any]] = []
    for r in rows:
        is_held = bool(r.get("held_back")) or (r.get("decision") or {}).get("how") == "r9"
        if is_held:
            cur.append(r)
        else:
            if cur:
                runs.append((cur, int(r["tick"])))
            cur = []
    if cur:
        runs.append((cur, None))
    pruns = [(c, nxt) for c, nxt in runs if all(_held_predate(x) is not None for x in c)]
    spans = [((nxt if nxt is not None else int(c[-1]["tick"])) - int(c[0]["tick"]), int(c[0]["tick"]), len(c),
              any(x.get("lives_falling") for x in c)) for c, nxt in pruns]
    spans.sort(reverse=True)
    say(f"runs of predate-held records: {len(pruns)}; longest (span ticks, first tick, records, lives fell in it): "
        f"{spans[:5]}")
    flagged = [r for r in rows if "rows_predate_last_action" in ((r.get("decision") or {}).get("flags") or ())
               and (r.get("decision") or {}).get("how") != "r9"]
    ff = [r for r in flagged if r.get("lives_falling")]
    say(f"decisions taken on rows that predate our last action (flag rows_predate_last_action): {len(flagged)}; "
        f"while lives fell: {len(ff)}")
    for r in ff[:8]:
        d = r["decision"]
        say(f"  t{r['tick']} r{r['round']} lives {r['lives'][0]} {d['id']} ({d['how']}) hold row "
            f"t{(r.get('hold') or {}).get('base_tick')} flags {d['flags']} | {d['reason'][:110]}")
    acted_while_falling = [r for r in rows if r.get("lives_falling") and (r.get("decision") or {}).get("actions")]
    say(f"decisions with actions while lives fell: {len(acted_while_falling)} of {falling_n} falling records")
    if falling_n:
        ok_all &= verdict(len(fall_held) == 0, "no decision held back for predating rows while lives fell")
        ok_all &= verdict(len(ff) > 0, "decisions taken with rows_predate_last_action while lives fell")
    else:
        verdict(False, "the bot never lost lives in this game: item 1's falling case not exercised")
        ok_all = False
    ok_all &= verdict(not over, "no decision held back for predating rows 120 or more ticks after our last action")

    # ---- item 2: the reserve ----
    say("\n== item 2: the reserve (reserve_by_round 150 from r4, 300 from r10, 500 from r15, 350 from r20)")
    by_round: dict[int, set] = {}
    for r in rows:
        d = r.get("decision") or {}
        p1 = d.get("p1") or {}
        if "reserve_floor" in p1:
            by_round.setdefault(int(r["round"] or 0), set()).add((p1.get("reserve_floor"), p1.get("reserve")))
    for rd in sorted(by_round):
        fl = sorted({f for f, _x in by_round[rd]})
        rs = sorted({x for _f, x in by_round[rd]})
        say(f"  round {rd}: reserve_floor {fl}, reserve {rs[:6]}{' ...' if len(rs) > 6 else ''}")
    from bloonsim.decision_core.rules import RuleCoreV2

    core = RuleCoreV2()
    bad = [(rd, f) for rd, s in by_round.items() for f, _x in s if f != core._reserve_floor(rd)]
    ok_all &= verdict(not bad and bool(by_round), f"p1.reserve_floor follows reserve_by_round in every record "
                                                  f"(mismatches {bad[:5]})")
    cut = []
    for r in rows:
        d = r.get("decision") or {}
        fl = [f for f in d.get("flags") or () if f.startswith(("r5_keeps_too_little", "r4_reserve", "r6_reserve"))]
        if fl:
            cut.append((r, fl))
    say(f"decisions where an eco send / farm / rush was cut by the reserve: {len(cut)}")
    for r, fl in cut[:6]:
        d = r["decision"]
        say(f"  t{r['tick']} r{r['round']} cash ${r['cash']} reserve ${d['p1'].get('reserve')} (floor "
            f"${d['p1'].get('reserve_floor')}): {fl[:3]} -> chose {d['id']} ({d['how']})")
    notblocked = []
    for r in rows:
        d = r.get("decision") or {}
        if d.get("how") in ("p1", "lethal") and d.get("actions") and r.get("cash") is not None:
            left = float(r["cash"]) - float(d.get("cost") or 0.0)
            if left < float((d.get("p1") or {}).get("reserve") or 0.0) - 1e-6:
                notblocked.append((r, left))
    say(f"defence answers to a failing hold that left less than the reserve (not blocked by it): {len(notblocked)}")
    for r, left in notblocked[:4]:
        d = r["decision"]
        say(f"  t{r['tick']} r{r['round']} cash ${r['cash']} -> {d['id']} ${d['cost']:,.0f}, left ${left:,.0f} < "
            f"reserve ${d['p1']['reserve']} | {d['reason'][:100]}")

    # ---- item 4: never a row we cannot pay ----
    say("\n== item 4: never a row we cannot pay")
    dear = []
    for r in rows:
        d = r.get("decision") or {}
        if not d.get("actions") or r.get("cash") is None:
            continue
        got = 0.0
        eco = ((r.get("tables") or {}).get("eco") or {}).get("ours") or {}
        sv = {int(f.get("tower_id")): float(f.get("sell_value") or 0.0) for f in (eco.get("farms") or ())
              if isinstance(f, dict)}
        sv.update({int(f.get("tower_id")): float(f.get("sell_value") or 0.0) for f in (eco.get("defence") or ())
                   if isinstance(f, dict)})
        for t in d.get("sells") or ():
            got += sv.get(int(t), 0.0)
        if float(d.get("cost") or 0.0) > float(r["cash"]) + got + 1.0:
            dear.append((r, got))
    say(f"decisions whose cost exceeds cash + their own sells' proceeds (record cash): {len(dear)}")
    for r, got in dear[:6]:
        d = r["decision"]
        say(f"  t{r['tick']} r{r['round']} cash ${r['cash']} + sells ${got:,.0f} < {d['id']} ${d['cost']:,.0f} "
            f"({d['how']}) | {d['reason'][:100]}")
    ok_all &= verdict(not dear, "no decision chose a row costing more than cash plus its own sells")
    if summ is not None:
        refused = [x for x in summ["results"] if not x["accepted"]]
        poor = [x for x in refused if x["reason"] == "insufficient_cash"]
        say(f"our actions: {len(summ['actions'])} submitted, {len(summ['results'])} results, refused "
            f"{len(refused)} ({sorted({x['reason'] for x in refused})}), insufficient cash {len(poor)}")
        for x in poor[:8]:
            near = [r for r in rows if int(r["tick"]) <= x["tick"]]
            last = next((r for r in reversed(near) if (r.get("decision") or {}).get("actions")), None)
            d = (last or {}).get("decision") or {}
            say(f"  t{x['tick']} {x['repr'][:70]} {x['info']} | last acting decision t{(last or {}).get('tick')} "
                f"{d.get('id')} ({d.get('how')}) cost {d.get('cost')} cash {(last or {}).get('cash')}")
        ok_all &= verdict(not poor, "0 actions refused for insufficient cash over the game")
        notes = [n for n in summ.get("notes") or () if "dropped" in n or "unaffordable" in n]
        if notes:
            say(f"harness notes (rows dropped): {notes[:6]}")

    # ---- item 5: the opening spikes ----
    say("\n== item 5: the opening spikes")
    open_sp = [r for r in rows if (r.get("decision") or {}).get("keys", {}).get("answer") == "open:spikes"
               and (r.get("decision") or {}).get("actions")]
    say(f"decisions open:spikes: {[(int(r['tick']), int(r['round'])) for r in open_sp]}")
    r2 = next((int(r["tick"]) for r in rows if int(r["round"] or 0) >= 2), None)
    say(f"first record of round 2: t{r2}")
    if summ is not None:
        rhs = [x for x in summ["actions"] if x["kind"] == "ActivatePower" and RHS in str(x["power"])]
        rhs_ok = [x for x in summ["results"] if x["kind"] == "ActivatePower" and "RedHotSpikes" in x["repr"]
                  and x["accepted"]]
        say(f"core draw: spike tick t{summ.get('spike_at')}, route fraction {summ.get('spike_frac')} (core seed "
            f"{summ.get('core_seed')}); Red Hot Spikes submitted {[(x['tick'], x['x'], x['y']) for x in rhs]}, "
            f"accepted {[x['tick'] for x in rhs_ok]}")
        ot = {int(r["tick"]) for r in open_sp}
        say(f"Red Hot Spikes uses other than the opening's (R2 / R8 power answers): "
            f"{[x['tick'] for x in rhs if x['tick'] not in ot]}")
        at = summ.get("spike_at")
        timely = all(int(r["round"] or 0) >= 1 and at is not None and int(r["tick"]) >= int(at) for r in open_sp)
        ok_all &= verdict(len(open_sp) == 1 and sum(1 for x in rhs if x["tick"] in ot) == 1 and timely,
                          "exactly one opening spikes decision (open:spikes) and its one action in the game, in "
                          "round 1-2 at or after the drawn tick")
    return 0 if ok_all else 2


# ==================================================================================================================
# synthetic tables (RuleCoreV2 on a TableSet, as tests/core/test_rules.py builds them)
# ==================================================================================================================

def _ours(cash=1000.0, farms=(), banks=(), defence=(), rnd=13):
    return SimpleNamespace(cash=float(cash), round=int(rnd), farms=tuple(farms), banks=tuple(banks),
                           defence=tuple(defence))


def _answer(key, pde, *, cost=0.0, sells=(), kind="upgrade", tid=5, forks=13, e_lives=0.0, power=None,
            by_h=None, place=None):
    from bloonsim.lab.answers import AnswerSpec
    from bloonsim.match.actions import ActivatePower, PlaceTower, SellTower, UpgradeTower

    acts = tuple((0, SellTower(int(t))) for t, _v in sells)
    if kind == "power":
        acts += ((48, ActivatePower(str(power), x=100.0, y=200.0)),)
    elif place is not None:
        acts += ((48, PlaceTower(str(place), 100.0, 200.0)),)
    elif kind != "hold":
        acts += ((48, UpgradeTower(int(tid), 0)),)
    spec = AnswerSpec(kind=kind, actions=acts if kind != "hold" else (), cost=float(cost), sells=tuple(sells),
                      net_cash=float(cost) - sum(v for _t, v in sells), key=key, power=power)
    return {"key": key, "base_tick": TICK, "kind": "answer", "confidence": {"forks": forks}, "answer_kind": kind,
            "spec": spec.to_dict(), "cost": float(cost), "sells": [[int(t), float(v)] for t, v in sells],
            "net_cash": spec.net_cash, "priced_cost": float(cost), "eco_delta": 0.0,
            "p_death_expected": float(pde), "passes_p1": pde <= 0.02, "rank_eco": 1,
            "rank_survive_rush": 1, "e_lives_lost": float(e_lives), "refused": False, "power": power,
            "p_death_by_horizon": by_h or {"now": float(pde), "+1": float(pde), "+2": float(pde)}}


def _tables(answers=(), ours=None):
    from bloonsim.lab.store import TableStore

    store = TableStore()

    def mut(d):
        d.eco = (ours if ours is not None else _ours(), None)
        for r in answers:
            d.put("answer", r)

    store.publish(mut, tick=TICK)
    return store.latest()


def _move(key, gain, cost, move="farm.tier", tid=7):
    from bloonsim.economy.moves import EconomyMove
    from bloonsim.match.actions import SendBloons, UpgradeTower

    act = SendBloons("RedGroup1") if move == "eco.chain" else UpgradeTower(int(tid), 0)
    return EconomyMove(key=key, move=move, actions=((0, act),), cost=float(cost),
                       eco_gain={"+3": float(gain), "end": float(gain)}, tower_id=None if move == "eco.chain" else tid)


def _d2(core, snap, moves=(), cash=None):
    from bloonsim.decision_core.interface import CoreContext

    return core.decide(snap, tick=TICK, ctx=CoreContext(economy_moves=tuple(moves), cash=cash))


_DEF = (SimpleNamespace(tower_id=5, sell_value=20000.0),)  # a board above the defence curve (no R3 buy)


def _show(tag: str, d: Any) -> None:
    say(f"  [{tag}] {d.id} how {d.how} cost ${d.cost:,.0f} reserve ${d.p1.get('reserve')} (floor "
        f"${d.p1.get('reserve_floor')}) flags {list(d.flags)}\n      reason: {d.reason}")


def cmd_reserve(a: Any) -> int:
    from bloonsim.decision_core.rules import LIVE_CORE

    say("== item 2: the reserve (RuleCoreV2 = LIVE_CORE on synthetic tables)")
    core = LIVE_CORE()
    say(f"reserve_by_round = {core.reserve_by_round}")
    say("  floor by round: " + ", ".join(f"r{r}:{core._reserve_floor(r):.0f}" for r in range(1, 26)))
    exp = {3: 0, 4: 150, 9: 150, 10: 300, 14: 300, 15: 500, 19: 500, 20: 350, 25: 350}
    ok = True
    for rd, want in exp.items():
        d = _d2(LIVE_CORE(), _tables([_answer("hold", 0.0, kind="hold")], ours=_ours(cash=5000, rnd=rd,
                                                                                     defence=_DEF)))
        got = d.p1.get("reserve_floor")
        ok &= got == want
        say(f"  round {rd}: decision p1.reserve_floor {got} p1.reserve {d.p1.get('reserve')} (want floor {want})")
    verdict(ok, "p1.reserve_floor in the decision follows reserve_by_round")
    safe = [_answer("hold", 0.0, kind="hold"), _answer("tgt:free", 0.0, cost=0.0, tid=6),
            _answer("up:cheap", 0.0, cost=120.0, tid=8)]
    say("\nround 10 (floor $300), the hold passes, a free and a $120 passing answer (the old reserve: $0 / $120):")
    eco = _move("eco:RedGroup1x8", 0.0, 200.0, move="eco.chain")
    d = _d2(LIVE_CORE(), _tables(safe, ours=_ours(cash=450.0, rnd=10, defence=_DEF)), moves=[eco])
    _show("eco send $200 with cash $450 (would leave $250 < $300)", d)
    ok1 = d.how != "r5" and any(f.startswith("r5_keeps_too_little") for f in d.flags)
    d = _d2(LIVE_CORE(), _tables(safe, ours=_ours(cash=600.0, rnd=10, defence=_DEF)), moves=[eco])
    _show("eco send $200 with cash $600 (leaves $400 >= $300)", d)
    ok1 &= d.how == "r5"
    verdict(ok1, "an eco send cut by the reserve, and sent once the cash covers it")
    farm = _move("farm.tier:7:0", 900.0, 250.0)
    d = _d2(LIVE_CORE(), _tables(safe, ours=_ours(cash=450.0, rnd=10, defence=_DEF)), moves=[farm])
    _show("farm tier $250 with cash $450 (no own ANSWER row; would leave $200 < $300)", d)
    ok2 = d.how != "r4" and any(f.startswith("r4_reserve") for f in d.flags)
    d = _d2(LIVE_CORE(), _tables(safe, ours=_ours(cash=600.0, rnd=10, defence=_DEF)), moves=[farm])
    _show("farm tier $250 with cash $600 (leaves $350)", d)
    ok2 &= d.how == "r4"
    verdict(ok2, "a farm purchase refused by the reserve, and bought once the cash covers it")
    say("\nround 15 (floor $500), the hold FAILS (P(death) 0.4), a passing $400 upgrade, cash $450:")
    fail = [_answer("hold", 0.4, kind="hold"), _answer("up:def", 0.0, cost=400.0, tid=9)]
    d = _d2(LIVE_CORE(), _tables(fail, ours=_ours(cash=450.0, rnd=15, defence=_DEF)))
    _show("defence answer leaving $50 < reserve $500", d)
    verdict(d.how == "p1" and d.keys.get("answer") == "up:def", "a defence answer to a failing hold not blocked by "
                                                                 "the reserve")
    return 0


def cmd_emergency(a: Any) -> int:
    from bloonsim.decision_core.rules import LIVE_CORE

    say("== item 4: the emergency never picks a row we cannot pay (RuleCoreV2 on synthetic tables)")
    farms = (SimpleNamespace(tower_id=9, sell_value=700.0, is_bank=False),)
    ours = _ours(cash=1000.0, farms=farms, defence=_DEF, rnd=12)
    dear = [_answer("up:dear", 0.0, cost=3000.0, tid=6),                               # passes, $3,000 > $1,000
            _answer("sell:9|up:big", 0.0, cost=5000.0, sells=((9, 700.0),), tid=7, kind="sell_fund")]  # $5,000 > $1,700
    say("cash $1,000, farm 9 sells for $700; passing rows: up:dear $3,000, sell:9|up:big $5,000 (+$700 sells)")
    rows = [_answer("hold", 0.5, kind="hold", e_lives=40.0)] + dear + [
        _answer("up:mid", 0.3, cost=800.0, tid=8, e_lives=20.0), _answer("tgt:flip", 0.45, cost=0.0, tid=10)]
    d = _d2(LIVE_CORE(), _tables(rows, ours=ours))
    _show("hold 0.5; affordable failing rows up:mid 0.3 ($800), tgt:flip 0.45 ($0)", d)
    ok = d.keys.get("answer") == "up:mid" and d.cost <= 1000.0
    rows2 = [_answer("hold", 0.2, kind="hold", e_lives=10.0)] + dear + [
        _answer("up:mid", 0.3, cost=800.0, tid=8, e_lives=20.0)]
    d2 = _d2(LIVE_CORE(), _tables(rows2, ours=ours))
    _show("hold 0.2 is better than every affordable row (up:mid 0.3)", d2)
    ok &= d2.kind == "hold" and d2.how == "lethal"
    say(f"  (before the fix the pool held every row: the lowest P(death) was up:dear 0.0 at $3,000 with $1,000)")
    verdict(ok, "the emergency picks an affordable row or the hold, never up:dear / sell:9|up:big")
    return 0 if ok else 2


# ==================================================================================================================
# live: LiveLoop._act / _decide with the table player
# ==================================================================================================================

class HoldingEnactor:
    """A gap-taking enactor that keeps every ticket in flight until :meth:`release` (so a transaction keeps
    running); ``raise_next``: the next submit raises (a transaction whose first step never goes out)."""

    def __init__(self, clock: Any) -> None:
        self.clock = clock
        self.n = 0
        self.flight: list[Any] = []
        self.done: list[Any] = []
        self.raise_next = False
        self.submitted: list[Any] = []

    def submit(self, action: Any, *, tick: int, obs: Any = None, decision: int = 0, early: bool = False,
               gap_s: float | None = None) -> Any:
        from bloonsim.live.enact import Ticket

        if self.raise_next:
            self.raise_next = False
            raise RuntimeError("probe: the input ring refused the order")
        self.n += 1
        t = Ticket(id=self.n, action=action, tick=int(tick), t_submit=float(self.clock()), decision=int(decision))
        self.flight.append(t)
        self.submitted.append((int(tick), type(action).__name__))
        return t

    def release(self) -> None:
        from bloonsim.live.enact import ActionResult

        now = float(self.clock())
        self.done += [ActionResult(ticket=t, action=t.action, status="ok", reason="", t_submit=t.t_submit,
                                   t_input=now, t_effect=now) for t in self.flight]
        self.flight = []

    def poll(self) -> list[Any]:
        out, self.done = self.done, []
        return out

    def pending(self) -> int:
        return len(self.flight)

    def capabilities(self) -> frozenset:
        return frozenset()

    def observe(self, st: Any) -> None:
        pass

    def close(self) -> None:
        pass


def _mem(p: Any) -> dict[str, Any]:
    m = p.core.mem
    return {"acted": dict(m.acted), "last_action_tick": m.last_action_tick, "touched": dict(m.touched),
            "undo_tokens": [r["token"] for r in m.undo], "player_acted": dict(p._acted),
            "player_acted_tick": p._acted_tick}


def cmd_live(a: Any) -> int:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision_core.player import TablesPlayer, _LabForks
    from bloonsim.live.loop import DecisionRequest, LiveLoop, LivePlayer
    from bloonsim.live.transaction import Transaction
    from bloonsim.maps_ai.book import load_book, side_spots
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match, match_info
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state
    from bloonsim.match.snapshot import clone_state

    say("== item 3: live, a decision that never ran is forgotten (LiveLoop._act / _decide, TablesPlayer)")
    gd = load_game_data()
    meta = tuple(META_TOWERS.split(","))

    def spot(side, tower):
        return side_spots(load_book(), "park", side)[tower][0]

    def board(side):
        x, y = spot(side, "Bloonchipper")
        wx, wy = spot(side, "MonkeyApprentice")
        return (TowerSpec("Bloonchipper", x, y, (0, 0)), TowerSpec("MonkeyApprentice", wx, wy, (1,)))

    cfg = MatchConfig(map_name="park", loadouts=(Loadout(meta), Loadout(meta)), seed=1)
    sc = Scenario(config=cfg, round=8, time_into_round=0.0,
                  players=(PlayerSpec(cash=6000.0, income=300.0, lives=150, towers=board("left")),
                           PlayerSpec(cash=6000.0, income=300.0, lives=150, towers=board("right"))))
    m = Match.from_state(build_state(sc, gd), gd)
    p = TablesPlayer(gd, workers=0, own_schedule=False, background=False, lab_budget_s=float(a.lab_budget_s),
                     towers=meta, echo=None)
    lp = LivePlayer(p, 0, _LabForks(p))
    lp.reset(match_info(m.state, gd, 0))
    clock = time.monotonic
    enactor = HoldingEnactor(clock)
    loop = LiveLoop(SimpleNamespace(speed=1.0, clock=clock), lp, enactor, clock, realtime=False, warm_up=False,
                    transactions=True, aim=False, screen_probe=False)
    say(f"loop: Runner on ({type(loop.tx_runner).__name__}), player {type(p).__name__} core {type(p.core).__name__}")
    seq = [0]
    last = [m.state.tick]

    def req_now() -> Any:
        seq[0] += 1
        obs = m.observe(0, since_tick=last[0])
        last[0] = m.state.tick
        t = clock()
        return DecisionRequest(seq=seq[0], kind="periodic", obs=obs, fork=clone_state(m.state), since=int(obs.tick),
                               deadline=None, t_frame_source=t, t_frame_built=t, t_dispatch=t, dispatch_ms=0.0)

    def next_decision(limit: int = 40) -> tuple[Any, Any, Any]:
        """Step the match 60 ticks at a time until the player decides on actions (a transaction). The Runner is
        not stepped here (its running transaction stays running)."""
        for _ in range(limit):
            for _k in range(60):
                m.step()
            req = req_now()
            acts, info = lp.decide(req)
            tx = info.get("transaction")
            if isinstance(tx, Transaction):
                return req, acts, info
        raise SystemExit("no decision with a transaction in time")

    ok = True
    # (1) decision 1 starts a transaction that keeps running (its tickets stay in flight)
    req1, acts1, info1 = next_decision()
    d1 = p.last_decision
    loop._act(acts1, req1, info1)
    tx1 = loop.tx_runner.active()
    say(f"\n(1) t{req1.obs.tick} d1 {d1.id} token {d1.token}: transaction {info1['transaction'].id} started; "
        f"Runner active {getattr(tx1, 'id', None)} (token {getattr(tx1, 'token', None)}); memory {_mem(p)}")
    ok &= tx1 is not None and tx1.token == d1.token
    k1 = str(d1.keys.get(d1.kind))
    say(f"    tx1 steps: {[(s.kind, s.offset_ticks) for s in tx1.steps]}")

    def urgent_info(info: dict, tag: str) -> dict:
        if info.get("tx_cancel"):
            say(f"    {tag}: the player marked it urgent itself (tx_cancel {info['tx_cancel']}, how "
                f"{p.last_decision.how})")
            return info
        say(f"    {tag}: not urgent by itself (how {p.last_decision.how}): marked tx_cancel p1_flip for the probe")
        return dict(info, tx_cancel="p1_flip")

    # (2) an urgent decision while tx1's step is in flight: kept as the next to run, not held, not forgotten
    ureq, uacts, uinfo = next_decision()
    du = p.last_decision
    uinfo = urgent_info(uinfo, "d2")
    before = _mem(p)
    loop._act(uacts, ureq, uinfo)
    loop._flush_unsent()
    after = _mem(p)
    pend = loop.tx_runner.pending_urgent()
    ku = str(du.keys.get(du.kind))
    say(f"\n(2) t{ureq.obs.tick} d2 {du.id} token {du.token} while {tx1.id} has a step in flight: req.tx_held "
        f"{ureq.tx_held}, Runner active {getattr(loop.tx_runner.active(), 'id', None)}, pending urgent "
        f"{getattr(pend, 'id', None)}\n    before _act: {before}\n    after  _act: {after}")
    ok &= verdict(pend is not None and pend.token == du.token and ureq.tx_held is None
                  and after["acted"].get(ku) == du.tick and du.token in after["undo_tokens"],
                  "an urgent answer that cancelled a transaction with a step in flight is kept as the next to run "
                  "(not held, not forgotten)")
    # (2b) a newer urgent decision replaces it: the replaced one is reported unsent with its token and forgotten
    vreq, vacts, vinfo = next_decision()
    dv = p.last_decision
    vinfo = urgent_info(vinfo, "d3")
    loop._act(vacts, vreq, vinfo)
    loop._flush_unsent()
    after = _mem(p)
    pend = loop.tx_runner.pending_urgent()
    say(f"\n(2b) t{vreq.obs.tick} d3 {dv.id} token {dv.token}: pending urgent now {getattr(pend, 'id', None)}; Runner "
        f"unsent {loop.tx_runner.unsent[-1:]}\n    memory {after}")
    ok &= verdict(pend is not None and pend.token == dv.token
                  and any(t == du.token for _i, t, _w in loop.tx_runner.unsent)
                  and du.token not in after["undo_tokens"] and dv.token in after["undo_tokens"],
                  "a newer urgent decision replaces the pending one; the replaced one is reported unsent with its "
                  "token and forgotten")
    # (2c) the in-flight step completes: the urgent transaction becomes active on that frame
    done_tick = None
    for _ in range(100):
        for _k in range(10):
            m.step()
        enactor.release()
        loop.tx_runner.on_frame(m.observe(0, since_tick=m.state.tick), enactor.poll())
        if loop.tx_runner.urgent_started:
            done_tick = int(m.state.tick)
            break
        time.sleep(0.02)
    us = loop.tx_runner.urgent_started[-1] if loop.tx_runner.urgent_started else None
    before = _mem(p)
    loop._flush_unsent()
    after = _mem(p)
    say(f"\n(2c) tx1's in-flight step completed on the frame of t{done_tick}; urgent started {us}: active "
        f"{getattr(loop.tx_runner.active(), 'id', None)}, its first step submitted {enactor.submitted[-1:]}; delay "
        f"{None if us is None else int(us[2]) - int(us[1])} ticks after d3's decision (t{dv.tick}), "
        f"{None if us is None else int(us[2]) - int(done_tick)} ticks after the in-flight step completed\n"
        f"    tx1 partly sent: {loop.tx_runner.partial[-1:]}\n    before the flush: {before}\n"
        f"    after the flush:  {after}\n    loop.not_enacted {loop.not_enacted[-1:]}")
    ok &= verdict(us is not None and us[0] == pend.id and int(us[2]) == int(done_tick)
                  and enactor.submitted and enactor.submitted[-1][0] == int(done_tick),
                  "the urgent transaction became active and sent its first step on the frame the in-flight step "
                  "completed")
    if len(tx1.steps) > 1:
        ok &= verdict(any(t == d1.token for _i, t, _w, _x in loop.tx_runner.partial)
                      and before["acted"].get(k1) == d1.tick and after["acted"].get(k1) != d1.tick
                      and d1.token in after["undo_tokens"] and after["last_action_tick"] == before["last_action_tick"],
                      "tx1's cancelled remainder is reported unsent (partly sent, with its token): d1's label ban is "
                      "lifted, its touched marks of towers whose step ran and the last-action tick stay")
    else:
        say("    tx1 had one step: no remainder to report")
    # (2d) a non-urgent decision while the urgent transaction runs: held behind it and forgotten
    req2, acts2, info2 = next_decision()
    d2 = p.last_decision
    if info2.get("tx_cancel"):
        say(f"    d4 was urgent (how {d2.how}): its tx_cancel removed for the probe (the non-urgent path)")
        info2 = {k: v for k, v in info2.items() if k != "tx_cancel"}
    before = _mem(p)
    loop._act(acts2, req2, info2)
    after = _mem(p)
    k2 = str(d2.keys.get(d2.kind))
    say(f"\n(2d) t{req2.obs.tick} d4 {d2.id} token {d2.token}: req.tx_held {req2.tx_held}\n"
        f"    before _act: {before}\n    after  _act: {after}\n    loop.not_enacted {loop.not_enacted[-1:]}")
    ok &= verdict(req2.tx_held is not None and before["acted"].get(k2) == d2.tick
                  and after["acted"].get(k2) != d2.tick and d2.token not in after["player_acted"]
                  and d2.token not in after["undo_tokens"] and dv.token in after["undo_tokens"],
                  "held behind a running transaction: d4's label ban, its last-action tick and its acted tick are "
                  "cleared; the running urgent d3 is still remembered")
    tx1 = loop.tx_runner.active() or tx1
    # (3) tx1 finishes; decision 3's transaction: its first submit raises -> the Runner ends it with no step sent
    for _ in range(50):
        enactor.release()
        for _k in range(30):
            m.step()
        loop.tx_runner.on_frame(m.observe(0, since_tick=m.state.tick), enactor.poll())
        if not loop.tx_runner.busy():
            break
        time.sleep(0.05)
    say(f"\n(3) {tx1.id} released and finished: Runner busy {loop.tx_runner.busy()}, unsent so far "
        f"{loop.tx_runner.unsent}")
    req3, acts3, info3 = next_decision()
    d3 = p.last_decision
    enactor.raise_next = True
    before = _mem(p)
    loop._act(acts3, req3, info3)
    mid = _mem(p)
    say(f"    t{req3.obs.tick} d3 {d3.id} token {d3.token}: started {req3.tx}; Runner unsent {loop.tx_runner.unsent}"
        f"\n    before _act: {before}\n    right after _act (queued for the decider thread): {mid}")
    loop._flush_unsent()  # what LiveLoop._decide does after _act and before the next decision
    after = _mem(p)
    say(f"    after the flush: {after}\n    loop.not_enacted {loop.not_enacted[-1:]}")
    k3 = str(d3.keys.get(d3.kind))
    ok &= verdict(bool(loop.tx_runner.unsent) and loop.tx_runner.unsent[-1][1] == d3.token
                  and mid["acted"].get(k3) == d3.tick and after["acted"].get(k3) != d3.tick
                  and d3.token not in after["undo_tokens"] and d3.token not in after["player_acted"],
                  "a transaction whose submit raised ended with no step sent: reported with d3's token, d3 forgotten")
    # (4) a queued transaction cancelled before it ever became active, through the real _decide (flush first)
    req4, acts4, info4 = next_decision()
    d4 = p.last_decision
    loop._act(acts4, req4, info4)  # starts (the Runner is idle)
    tx4 = loop.tx_runner.active()
    req5, acts5, info5 = next_decision()
    d5 = p.last_decision
    tx5 = info5["transaction"]
    with loop._tx_lock:
        loop.tx_runner.start(tx5, req5.obs, decision=req5.seq)  # queued behind tx4 (an early order's path)
        before = _mem(p)
        loop.tx_runner.cancel(tx5.id, "p1_flip")
    say(f"\n(4) d4 {d4.id} running as {getattr(tx4, 'id', None)}; d5 {d5.id} token {d5.token} queued as {tx5.id}, "
        f"cancelled before any step: Runner unsent {loop.tx_runner.unsent[-1:]}\n    before: {before}")
    m.step()
    req6 = req_now()
    loop._decide(req6)  # the real decision path: the flush runs before the player decides
    after = _mem(p)
    say(f"    after LiveLoop._decide t{req6.obs.tick}: {after}\n    loop.not_enacted {loop.not_enacted[-1:]}")
    ok &= verdict(any(x["token"] == d5.token and x["undone"] for x in loop.not_enacted)
                  and d5.token not in after["undo_tokens"] and d4.token in after["undo_tokens"],
                  "a queued transaction cancelled before any step: d5 forgotten by its token, d4 (running) kept")
    say("\nloop notes:")
    for n in loop.result_notes:
        if "unsent" in n or "not_enacted" in n or "held" in n or "cancel" in n:
            say(f"  {n}")
    say(f"Runner unsent {loop.tx_runner.unsent}; loop.not_enacted {len(loop.not_enacted)}; enactor submitted "
        f"{enactor.submitted}")
    p.close()
    return 0 if ok else 2


# ==================================================================================================================
# stall: the harness drops a decision's rows (RootPlayer._due) -> the table core is told
# ==================================================================================================================

def cmd_stall(a: Any) -> int:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision_core.interface import CoreContext
    from bloonsim.decision_core.player import TablesPlayer
    from bloonsim.lab.answers import AnswerSpec
    from bloonsim.lab.store import TableStore
    from bloonsim.maps_ai.book import load_book, side_spots
    from bloonsim.match.actions import PlaceTower, UpgradeTower
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match, match_info
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state
    from bloonsim.opponent.instant import RED_HOT_SPIKES, track_point

    say("== the harness (own_schedule) drops queued rows: the table core is told (TablesPlayer, RootPlayer._due)")
    gd = load_game_data()
    meta = tuple(META_TOWERS.split(","))
    x0, y0 = side_spots(load_book(), "park", "left")["Bloonchipper"][0]
    cfg = MatchConfig(map_name="park", loadouts=(Loadout(meta), Loadout(meta)), seed=1)
    sc = Scenario(config=cfg, round=8, time_into_round=0.0,
                  players=(PlayerSpec(cash=6000.0, income=300.0, lives=150,
                                      towers=(TowerSpec("Bloonchipper", x0, y0, (0, 0)),)),
                           PlayerSpec(cash=6000.0, income=300.0, lives=150, towers=())))
    m = Match.from_state(build_state(sc, gd), gd)
    p = TablesPlayer(gd, workers=0, own_schedule=True, background=False, lab_budget_s=0.0, towers=meta, echo=None)
    p.bind_match(m, 0)
    p.reset(match_info(m.state, gd, 0))
    core = p.core
    side = m.state.sides[0]
    ids = sorted(int(t) for t in side.towers)
    chip = ids[0]
    new_id = max(ids) + 1  # the id the placement would get: its upgrade waits for it on the board
    bad = track_point(gd, "park", str(side.map_side), RED_HOT_SPIKES, 0.5)  # on the track: no tower fits there
    say(f"our board: {ids} (Bloonchipper {chip}); the unplaceable spot (on the track) {bad}")
    last = [m.state.tick]

    def obs_now() -> Any:
        o = m.observe(0, since_tick=last[0])
        last[0] = m.state.tick
        return o

    def decide_on(key: str, acts: tuple, cost: float) -> Any:
        """RuleCoreV2 on a TableSet whose hold fails and whose one passing answer is ``key`` (``acts``)."""
        now = int(m.state.tick)
        spec = AnswerSpec(kind="place", actions=acts, cost=float(cost), sells=(), net_cash=float(cost), key=key)
        rows = [_answer("hold", 0.3, kind="hold"),
                {**_answer(key, 0.0, cost=cost), "spec": spec.to_dict(), "answer_kind": "place"}]
        for r in rows:
            r["base_tick"] = now
        store = TableStore()

        def mut(dd):
            dd.eco = (_ours(cash=float(m.state.players[0].cash), defence=_DEF, rnd=int(m.state.round.current)), None)
            for r in rows:
                dd.put("answer", r)

        store.publish(mut, tick=now)
        return core.decide(store.latest(), tick=now, ctx=CoreContext(gd=gd, seq=p.decisions + 1))

    def enact(d: Any) -> None:
        """What TablesPlayer._decide does with a decision (the harness branch of _enact, then its acted tick)."""
        p.decisions += 1
        p.last_decision = d
        p._enact(d, obs_now(), None, int(m.state.tick), busy=bool(p._queue))
        if p.transaction is not None:
            p._acted[str(d.token)] = int(m.state.tick)
            p._acted_tick = int(m.state.tick)

    def play(tok: str, limit: int = 400) -> int:
        """The harness: act every tick (no decision of the player's own: _next far away), submit, step."""
        for _ in range(limit):
            p._next = 10 ** 9
            acts = p.act(obs_now())
            if acts:
                m.submit(0, list(acts), at_tick=m.state.tick)
            m.step()
            if tok not in p._runs:
                return int(m.state.tick)
        return -1

    ok = True
    # (1) a placement on an unplaceable spot and the tier of the tower it would place
    for _ in range(30):
        m.step()
    key = f"place_chain:Bloonchipper@{bad[0]:.1f},{bad[1]:.1f}->10"
    d = decide_on(key, ((0, PlaceTower("Bloonchipper", float(bad[0]), float(bad[1]))), (0, UpgradeTower(new_id, 0))),
                  900.0)
    say(f"\n(1) t{m.state.tick} decision {d.id} ({d.how}) token {d.token}: actions "
        f"{[type(x).__name__ + ('(' + str(getattr(x, 'tower_id', '')) + ')') for _o, x in d.actions]}")
    enact(d)
    before = _mem(p)
    say(f"    memory after the decision: {before}")
    end = play(d.token)
    after = _mem(p)
    res = [(r.tick, type(r.action).__name__, r.accepted, getattr(r.reason, "value", r.reason))
           for r in m.state.action_results if r.player == 0]
    say(f"    engine results: {res}\n    player notes: {[n for n in p.notes if 'dropped' in n or 'never ran' in n]}\n"
        f"    bad spots: {sorted(p._bad_spots)}\n    settled at t{end}; memory after: {after}\n"
        f"    forgotten: {p.forgotten[-1:]}")
    ok &= verdict(before["acted"].get(key) is not None and key not in after["acted"]
                  and new_id in before["touched"] and new_id not in after["touched"]
                  and d.token not in after["undo_tokens"] and after["last_action_tick"] is None
                  and d.token not in after["player_acted"],
                  "placement refused by the engine and its dependent tier dropped: the core forgets the whole decision "
                  "(label ban, touched mark of the never-placed tower, last-action tick)")
    for _ in range(5):
        m.step()
    d2 = decide_on(key, ((0, PlaceTower("Bloonchipper", float(bad[0]), float(bad[1]))), (0, UpgradeTower(new_id, 0))),
                   900.0)
    say(f"    the next decision on the same rows t{m.state.tick}: {d2.id} ({d2.how}) | {d2.reason[:110]}")
    ok &= verdict(d2.keys.get("answer") == key, "the next decision is free to choose the row again")
    # (2) the partial case: a tier that runs, then the tier of a tower not on the board (dropped)
    for _ in range(5):
        m.step()
    key2 = f"cmp:up:{chip}.0->10&up:{new_id + 7}.0->10"
    d3 = decide_on(key2, ((0, UpgradeTower(chip, 0)), (0, UpgradeTower(new_id + 7, 0))), 400.0)
    enact(d3)
    before = _mem(p)
    end = play(d3.token)
    after = _mem(p)
    say(f"\n(2) t{d3.tick} decision {d3.id} token {d3.token}: tier on {chip} (on the board) then a tier on "
        f"{new_id + 7} (not on the board)\n    before: {before}\n    settled at t{end}; after: {after}\n"
        f"    partly run: {p.partly_run[-1:]}; notes {[n for n in p.notes if d3.token in n or 'not on the board' in n][-2:]}")
    ok &= verdict(key2 not in after["acted"] and (new_id + 7) not in after["touched"]
                  and after["touched"].get(chip) == before["touched"].get(chip)
                  and after["last_action_tick"] == before["last_action_tick"] and d3.token in after["undo_tokens"],
                  "part of a decision ran: the label ban and the touched mark of the never-upgraded tower are undone; "
                  "the tower that was upgraded stays touched and the last-action tick stays")
    p.close()
    return 0 if ok else 2


# ==================================================================================================================
# spikes
# ==================================================================================================================

def _round2_tick(map_name: str, seed: int) -> int:
    """The tick round 2 starts on this map / seed (an idle game: the engine's round clock)."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match

    gd = load_game_data()
    t = tuple(LIVE_TOWERS.split(","))
    m = Match.new(MatchConfig(map_name=map_name, seed=int(seed), loadouts=(Loadout(t), Loadout(t)),
                              data_fingerprint=gd.fingerprint), gd)
    while int(m.state.round.current) < 2 and m.state.tick < 20000:
        m.step()
    return int(m.state.tick)


def cmd_spikes(a: Any) -> int:
    say("== item 5: seeded opening spikes")
    seeds = [int(s) for s in a.seeds.split(",") if s]
    rows = []
    runs = [(s, i) for s in seeds for i in range(2 if s == seeds[0] else 1)]
    for s, i in runs:
        out = SMOKE / f"probe_spikes_{a.map}_core{s}_{i}.jsonl"
        match, p0, wall = play(map_name=a.map, seed=1, max_round=2, max_ticks=None, towers0=LIVE_TOWERS,
                               towers1=META_TOWERS, opponent=a.opponent, lab_budget_s=a.lab_budget_s, workers=0,
                               out=out, core_seed=s)
        summ = match_summary(match, p0, wall)
        rhs = [x for x in summ["actions"] if x["kind"] == "ActivatePower" and RHS in str(x["power"])]
        from bloonsim.decision_core.record import read

        recs = read(out)
        r1 = next((int(r["tick"]) for r in recs if int(r["round"] or 0) == 1), None)
        opens = [int(r["tick"]) for r in recs if (r.get("decision") or {}).get("keys", {}).get("answer") == "open:spikes"
                 and (r.get("decision") or {}).get("actions")]
        open_rhs = [(x["tick"], round(float(x["x"]), 1), round(float(x["y"]), 1)) for x in rhs if x["tick"] in opens]
        other = [(x["tick"], next((f"{(r.get('decision') or {}).get('id')} ({(r.get('decision') or {}).get('how')})"
                                   for r in recs if int(r["tick"]) == x["tick"] and (r.get("decision") or {})
                                   .get("actions")), "?")) for x in rhs if x["tick"] not in opens]
        rows.append((s, i, summ["spike_at"], summ["spike_frac"], open_rhs, opens, r1))
        say(f"  core seed {s} run {i}: first round-1 decision t{r1}, drawn spike tick t{summ['spike_at']}, route "
            f"fraction {summ['spike_frac']:.4f}; open:spikes decisions {opens}, their Red Hot Spikes "
            f"(tick, x, y) {open_rhs}; other Red Hot Spikes uses {other}; wall {wall:.0f} s")
    draws = {}
    ok = True
    for s, i, at, fr, rhs, opens, r1 in rows:
        draws.setdefault(s, []).append((at, round(float(fr), 6)))
        ok &= len(opens) == 1 and len(rhs) == 1 and r1 is not None and opens[0] >= int(at) >= r1
    ok_rep = len(set(draws[seeds[0]])) == 1
    ok_diff = len({v[0] for v in draws.values()}) == len(draws)
    verdict(ok_rep, f"the same seed ({seeds[0]}) draws the same tick and fraction: {draws[seeds[0]]}")
    verdict(ok_diff, f"the draw differs by seed: {[(s, v[0]) for s, v in draws.items()]}")
    verdict(ok, "every game has exactly one opening spikes decision, with its one Red Hot Spikes action, at or after "
                "the drawn tick inside round 1-2")
    ok_late = True
    if a.late:
        r2 = _round2_tick(a.map, 1)
        late = r2 + 90
        say(f"\n--late: round 2 starts at t{r2} (idle engine run); the core's memory preset with spike tick t{late} "
            f"(after round 1's end)")
        out = SMOKE / f"probe_spikes_{a.map}_late.jsonl"
        match, p0, wall = play(map_name=a.map, seed=1, max_round=2, max_ticks=None, towers0=LIVE_TOWERS,
                               towers1=META_TOWERS, opponent=a.opponent, lab_budget_s=a.lab_budget_s, workers=0,
                               out=out, core_seed=seeds[0], core=_late_core(seeds[0], late))
        summ = match_summary(match, p0, wall)
        rhs = [x for x in summ["actions"] if x["kind"] == "ActivatePower" and RHS in str(x["power"])]
        from bloonsim.decision_core.record import read

        recs = read(out)
        opens = [(int(r["tick"]), int(r["round"])) for r in recs
                 if (r.get("decision") or {}).get("keys", {}).get("answer") == "open:spikes"
                 and (r.get("decision") or {}).get("actions")]
        r2_rec = next((int(r["tick"]) for r in recs if int(r["round"] or 0) >= 2), None)
        say(f"  this game's round 1 ended by t{r2_rec} (first round-2 record), before the drawn tick t{late}; "
            f"open:spikes decisions (tick, round) {opens}; Red Hot Spikes submitted "
            f"{[(x['tick'], round(float(x['x']), 1), round(float(x['y']), 1)) for x in rhs]}; result {summ['result']}")
        ok_late = (len(opens) == 1 and opens[0][1] == 2 and sum(1 for x in rhs if x["tick"] == opens[0][0]) == 1
                   and r2_rec is not None and late > r2_rec)
        verdict(ok_late, "round 1 ended before the drawn tick: the spikes were placed in round 2, once")
    return 0 if (ok and ok_rep and ok_diff and ok_late) else 2


# ==================================================================================================================
# replay
# ==================================================================================================================

def cmd_replay(a: Any) -> int:
    import importlib.util

    say(f"== item 6: tools/replay_session.py studies the live core ({a.session})")
    spec = importlib.util.spec_from_file_location("replay_session", ROOT / "tools" / "replay_session.py")
    rs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rs)
    from bloonsim.decision_core.rules import LIVE_CORE

    trace = rs.trace_of(Path(a.session))
    say(f"trace {trace}; LIVE_CORE = {LIVE_CORE.__module__}.{LIVE_CORE.__name__}")
    ok = True
    tag = re.compile(r"^(R\d+: |hold: )")  # RuleCoreV2's reasons (V1's: "hold passes P1", "kill:", "economy:")
    for tick in a.ticks:
        t0 = time.perf_counter()
        runner, d, rec = rs.tables_at(trace, int(tick), workers=a.workers)
        try:
            row = rs.tables_row(rec, d)
        finally:
            runner.close()
        reason = None if d is None else d.reason
        say(f"  t{tick} r{rec.get('round')} lives {rec.get('lives')} cash {rec.get('cash')}: {row['chosen']} "
            f"({row['how']}) hold P(death) {row['hold_p1']['p_death']} | {reason} [{time.perf_counter() - t0:.0f} s]")
        ok &= d is not None and bool(tag.search(reason or ""))
    verdict(ok, "every replayed tick was decided by RuleCoreV2 (reasons carry its rule tags R0..R9 / hold)")
    return 0 if ok else 2


# ==================================================================================================================
# keep-alive games: the idle opponent's lives refilled, our sends on his field popped (eco_probe's keep-alive)
# ==================================================================================================================

def _probe_player(gd: Any, **kw: Any) -> Any:
    """A ``TablesPlayer`` that also notes each enacted decision (tick, round, id, kind, how, token, its SendBloons
    count, its sells) and each action the harness issued, by the decision token stamped on it."""
    from bloonsim.decision_core.player import TablesPlayer
    from bloonsim.search.root import token_of

    class ProbePlayer(TablesPlayer):
        def _t_reset(self) -> None:
            super()._t_reset()
            self.enacted: list[dict[str, Any]] = []
            self.issued: dict[str, list[tuple[int, str]]] = {}

        def _enact(self, d: Any, obs: Any, snap: Any, tick: int, *, busy: bool) -> list[Any]:
            out = super()._enact(d, obs, snap, tick, busy=busy)
            if self.transaction is not None:
                self.enacted.append({"tick": int(tick), "round": int(getattr(obs, "round", 0) or 0), "id": d.id,
                                     "kind": d.kind, "how": d.how, "token": str(d.token),
                                     "sends": sum(1 for _o, x in d.actions if type(x).__name__ == "SendBloons"),
                                     "last_offset": max((int(o) for o, _x in d.actions), default=0),
                                     "sells": list(d.sells or ()), "cancel": self.tx_cancel})
            return out

        def _due(self, obs: Any) -> list[Any]:
            out = super()._due(obs)
            for x in out:
                self.issued.setdefault(str(token_of(x)), []).append((int(obs.tick), type(x).__name__))
            return out

    return ProbePlayer(gd, **kw)


def keepalive_game(*, map_name: str, seed: int, max_round: int, towers: str, lab_budget_s: float, workers: int,
                   out: Path, his_lives: int = 150, max_ticks: int | None = None) -> tuple[Any, Any, float]:
    """The table player (p0, ``towers``) against the idle player on ``map_name``; every 10 ticks the idle player's
    lives are set back to ``his_lives`` and our bloons on his field are popped (no cash, no lives), so neither our eco
    sends nor a rush end the game before ``max_round``: a kill rush never lands (the game that showed the kill-rush
    loop)."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.live.declog import JsonlWriter
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players
    from bloonsim.players.idle import IdlePlayer

    gd = load_game_data()
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    sink = JsonlWriter(str(out))
    t0s = tuple(t for t in towers.split(",") if t)
    p0 = _probe_player(gd, workers=int(workers), log_sink=sink, towers=t0s, lab_budget_s=float(lab_budget_s),
                       background=False, seed=1)
    cfg = MatchConfig(map_name=map_name, seed=int(seed), max_round=int(max_round),
                      loadouts=(Loadout(t0s), Loadout(tuple(META_TOWERS.split(",")))), data_fingerprint=gd.fingerprint)
    slots = (PlayerSlot(p0), PlayerSlot(IdlePlayer()))
    t0 = time.perf_counter()
    match = Match.new(cfg, gd)
    p0.bind_match(match, 0)
    start_players(match, slots)
    try:
        while match.result is None:
            drive(match, slots, 10)  # 10 ticks: a fast rush on his short field lands no kill between two refills
            if max_ticks is not None and int(match.tick) >= int(max_ticks):
                break
            if match.result is None and int(match.state.players[1].lives) < int(his_lives):
                match.state.players[1].lives = int(his_lives)
            b = match.state.sides[1].bloons
            if b.n:
                b.alive[: b.n] &= ~b.sent[: b.n]
    finally:
        p0.close()
    return match, p0, time.perf_counter() - t0


def cmd_killloop(a: Any) -> int:
    """Defect 1: R6's kill rush chosen at every decision, each cancelling the last (farms sold for each)."""
    from bloonsim.decision_core.record import read

    out = Path(a.out) if a.out else SMOKE / f"probe_killloop_{a.map}_s{a.seed}.jsonl"
    say(f"== the kill-rush loop: {a.map} seed {a.seed}, tables ({a.towers}, {a.workers} workers, lab budget "
        f"{a.lab_budget_s} s) vs idle with his lives held at {a.his_lives} (our sends on his field popped: no kill "
        f"lands), to round {a.max_round}; log {out}")
    match, p0, wall = keepalive_game(map_name=a.map, seed=a.seed, max_round=a.max_round, towers=a.towers,
                                     lab_budget_s=a.lab_budget_s, workers=a.workers, out=out, his_lives=a.his_lives,
                                     max_ticks=a.max_ticks)
    st = match.state
    say(f"result {match.result} at t{match.tick} round {st.round.current}; our lives {st.players[0].lives}, cash "
        f"${float(st.players[0].cash):,.0f}; wall {wall:.0f} s")
    recs = sorted(read(out), key=lambda r: (int(r["tick"]), int(r.get("seq") or 0)))
    rush_recs = [r for r in recs if ((r.get("decision") or {}).get("kind")) == "rush"]
    first = int(rush_recs[0]["tick"]) if rush_recs else None
    after_first = [r for r in recs if first is not None and int(r["tick"]) >= first]
    say(f"records {len(recs)}; rush decisions (chosen by the core) {len(rush_recs)}; from the first rush "
        f"(t{first}) on: {len(rush_recs)} of {len(after_first)} records chose a rush")
    cancels = [n for n in p0.notes if "tx: cancel" in n]
    p3c = [n for n in cancels if "p3_flip" in n]
    held = [n for n in p0.notes if "tx: held" in n]
    held_rush = [n for n in held if "behind running rush" in n]
    say(f"cancels {len(cancels)} (p3_flip {len(p3c)}): {p3c[:4]}")
    say(f"held behind a running transaction {len(held)} (behind a running rush {len(held_rush)}): "
        f"{held_rush[:3]}")
    rushes = [e for e in p0.enacted if e["kind"] == "rush"]
    say(f"enacted rushes {len(rushes)}:")
    for e in rushes[:30]:
        sent = sum(1 for _t, k in p0.issued.get(e["token"], ()) if k == "SendBloons")
        e["sent"] = sent
        say(f"  t{e['tick']} r{e['round']} {e['id']} ({e['how']}) sells {e['sells']} sends {sent}/{e['sends']} "
            f"(last offset {e['last_offset']}) cancel-flag {e['cancel']}")
    for e in rushes[30:]:
        e["sent"] = sum(1 for _t, k in p0.issued.get(e["token"], ()) if k == "SendBloons")
    farm_sale: dict[int, int] = {}
    for e in rushes:
        if e["sells"] or any(t in ("L1", "L1b") for t in str(e["id"]).split("|")):  # funded by farm sells
            farm_sale[e["round"]] = farm_sale.get(e["round"], 0) + 1
    say(f"farm-sale rushes enacted per round: {dict(sorted(farm_sale.items()))}")
    others: dict[str, int] = {}
    for e in p0.enacted:
        if first is not None and e["tick"] >= first and e["kind"] != "rush":
            others[f"{e['kind']}:{e['how']}"] = others.get(f"{e['kind']}:{e['how']}", 0) + 1
    say(f"other decisions enacted from the first rush on: {others}")
    end = int(match.tick)
    cut = [e for e in rushes if e.get("sent", 0) < e["sends"] and e["tick"] + e["last_offset"] < end]
    say(f"rushes not sent to their end (their last send due before the game ended at t{end}): {len(cut)} "
        f"{[(e['tick'], e['id'], e['sent'], e['sends']) for e in cut[:6]]}")
    p3r = [n for n in p3c if " p3_flip for " in n and n.split(" tx: cancel ", 1)[1].startswith("rush:")]
    say(f"p3_flip cancels of a running rush: {len(p3r)} {p3r[:4]}")
    ok = verdict(bool(rushes), "a rush was chosen and enacted (the loop's precondition)")
    ok &= verdict(not p3r, "no kill cancelled a running rush (p3_flip)")
    ok &= verdict(not cut, "every enacted rush was sent to its end (unless the game ended first)")
    ok &= verdict(all(v <= 1 for v in farm_sale.values()), "farms sold for a rush at most once per round")
    ok &= verdict(sum(others.values()) > 0, "other decisions (economy, defence) enacted between the rushes")
    say(f"player report: { {k: v for k, v in p0.report().items() if k != 'notes'} }")
    return 0 if ok else 2


def _held_kind(r: dict[str, Any]) -> str | None:
    hb = str(r.get("held_back") or "")
    if not hb:
        return "r9" if (r.get("decision") or {}).get("how") == "r9" else None
    if hb.startswith("no hold row") or "ticks old" in hb or "nothing to decide" in hb:
        return "stale"
    if "predate" in hb:
        return "predate"
    return "other"


def cmd_livelock(a: Any) -> int:
    """Defect 2: the in-process lab on a small budget re-based after every action and never finished a hold row."""
    out = Path(a.out) if a.out else SMOKE / f"probe_livelock_{a.map}_s{a.seed}.jsonl"
    say(f"== the lab livelock: {a.map} seed {a.seed}, tables ({a.towers}, in-process lab {a.workers} workers, budget "
        f"{a.lab_budget_s} s per decision) vs idle (his lives held at {a.his_lives}), to round {a.max_round}; log "
        f"{out}")
    match, p0, wall = keepalive_game(map_name=a.map, seed=a.seed, max_round=a.max_round, towers=a.towers,
                                     lab_budget_s=a.lab_budget_s, workers=a.workers, out=out, his_lives=a.his_lives,
                                     max_ticks=a.max_ticks)
    st = match.state
    say(f"result {match.result} at t{match.tick} round {st.round.current}; our lives {st.players[0].lives}, cash "
        f"${float(st.players[0].cash):,.0f}; wall {wall:.0f} s")
    return livelock_analyse(out, p0)


def _lost_by_round(rows: list[dict[str, Any]]) -> dict[int, int]:
    out: dict[int, int] = {}
    for a, b in zip(rows, rows[1:]):
        la, lb = (a.get("lives") or [0])[0], (b.get("lives") or [0])[0]
        if la is not None and lb is not None and lb < la:
            out[int(b.get("round") or 0)] = out.get(int(b.get("round") or 0), 0) + int(la - lb)
    return out


def livelock_analyse(path: Path, p0: Any = None) -> int:
    from bloonsim.decision_core.record import read

    rows = sorted(read(path), key=lambda r: (int(r["tick"]), int(r.get("seq") or 0)))
    n = len(rows)
    kinds: dict[str, int] = {}
    for r in rows:
        k = _held_kind(r)
        if k:
            kinds[k] = kinds.get(k, 0) + 1
    stale = kinds.get("stale", 0)
    say(f"records {n}; held: {kinds}; held for a stale or missing hold row {stale} of {n} "
        f"({100.0 * stale / max(1, n):.1f} %)")
    runs = []
    cur: list[dict[str, Any]] = []
    for r in rows + [None]:
        if r is not None and _held_kind(r):
            cur.append(r)
            continue
        if cur:
            end = int(r["tick"]) if r is not None else int(cur[-1]["tick"])
            runs.append((end - int(cur[0]["tick"]), int(cur[0]["tick"]), len(cur),
                         sorted({_held_kind(x) for x in cur})))
        cur = []
    runs.sort(reverse=True)
    say(f"runs of held decisions (span ticks to the next decision taken, first tick, records, reasons): longest "
        f"{runs[:5]}")
    srun = []
    cur = []
    for r in rows + [None]:
        if r is not None and _held_kind(r) == "stale":
            cur.append(r)
            continue
        if cur:
            end = int(r["tick"]) if r is not None else int(cur[-1]["tick"])
            srun.append((end - int(cur[0]["tick"]), int(cur[0]["tick"]), len(cur)))
        cur = []
    srun.sort(reverse=True)
    say(f"runs of decisions held for a stale or missing hold row: longest {srun[:5]}")
    ages = [int(r["hold_age_ticks"]) for r in rows if r.get("hold_age_ticks") is not None]
    say(f"hold row age at the decisions: max {max(ages, default=None)}, mean "
        f"{round(sum(ages) / len(ages), 1) if ages else None}")
    # after each enacted decision (not one held behind a running transaction): decisions until one reads a hold row
    # newer than it (the enacted ticks from the player, or from <path>.enacted.json)
    ej = Path(str(path) + ".enacted.json")
    if p0 is not None:
        ticks = sorted({int(e["tick"]) for e in p0.enacted})
        ej.write_text(json.dumps(ticks), encoding="utf-8")
    elif ej.exists():
        ticks = json.loads(ej.read_text(encoding="utf-8"))
    else:
        ticks = None  # unknown: every decision with actions
    tset = None if ticks is None else set(int(t) for t in ticks)
    acted = [(i, int(r["tick"])) for i, r in enumerate(rows) if (r.get("decision") or {}).get("actions")
             and (tset is None or int(r["tick"]) in tset)]
    say(f"enacted decisions {len(acted)} ({'from the player' if tset is not None else 'every decision with actions'})")
    lag = []
    for i, t in acted:
        for j in range(i + 1, n):
            bt = (rows[j].get("hold") or {}).get("base_tick")
            if bt is not None and int(bt) > t:
                lag.append((j - i, int(rows[j]["tick"]) - t, t))
                break
        else:
            if i < n - 1:
                lag.append((n - i, None, t))
    lag.sort(key=lambda x: (x[0], x[1] or 10 ** 9), reverse=True)
    say(f"after an enacted decision: (decisions until a hold row newer than it, ticks, acted tick), longest "
        f"{lag[:5]}")
    say(f"our lives: start {(rows[0].get('lives') or [None])[0]}, end {(rows[-1].get('lives') or [None])[0]}; lost "
        f"by round: {_lost_by_round(rows)}")
    em = [r for r in rows if (r.get("decision") or {}).get("how") == "lethal"]
    say(f"decisions where no answer passed P1 (lethal): {len(em)}; the DefenceLab generation at the last of them "
        f"(tick, gen tick, answers done / answers, pending, done, scheduler queued, rebases):")
    for r in em[-6:]:
        lab = r.get("lab") or {}
        dfn = lab.get("defence") or {}
        say(f"  t{r['tick']} gen t{dfn.get('tick')} {dfn.get('answers_done')}/{dfn.get('answers')} pending "
            f"{dfn.get('pending')} done {dfn.get('done')} queued {(lab.get('scheduler') or {}).get('queued')} "
            f"rebases {lab.get('rebases')}")
    abandoned = None
    if p0 is not None:
        rep = p0.report()
        abandoned = rep.get("abandoned_generations")
        say(f"player report: decisions {rep.get('decisions')}, held_back {rep.get('held_back')}, "
            f"held_stale_hold {rep.get('held_stale_hold')}, abandoned_generations {abandoned} "
            f"(falling-lives exception {rep.get('abandoned_falling')}), forks_run {rep.get('forks_run')}")
    longest = srun[0][0] if srun else 0
    ok = verdict(longest <= 600, f"no run of decisions held for a stale or missing hold row longer than 600 ticks "
                                 f"(longest {longest})")
    worst = lag[0][0] if lag else 0
    ok &= verdict(worst <= 5, f"a hold row newer than every action lands within 5 decisions (worst {worst})")
    if abandoned is not None:
        ok &= verdict(int(abandoned) == 0, "no generation abandoned unfinished outside the falling-lives exception")
    return 0 if ok else 2


# ==================================================================================================================
# fix3: F1 / F4 / F7 / F8 / issue 47 (docs/league/LOSS_READING_2026-11-12_TABLES_V2.md §4)
# ==================================================================================================================

FGH = ("BananaFarm", "GlueGunner", "HeliPilot")  # the league's per-map best loadout on 13 of 16 fixtures


def _scenario(gd: Any, *, rnd: int, cash: float, lives: int, towers: tuple = (), his_cash: float = 2000.0,
              his_income: float = 400.0, loadout: tuple = FGH, powers: tuple = (), power_elapsed: dict | None = None,
              mode: str | None = None, ruleset: str | None = None) -> Any:
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    kw = {} if mode is None else {"mode": mode, "ruleset": ruleset}
    cfg = MatchConfig(map_name="park", loadouts=(Loadout(tuple(loadout), tuple(powers)),
                                                 Loadout(tuple(META_TOWERS.split(",")), tuple(powers))), seed=1, **kw)
    sc = Scenario(config=cfg, round=int(rnd), time_into_round=0.0,
                  players=(PlayerSpec(cash=float(cash), income=250.0, lives=int(lives), towers=tuple(towers),
                                      power_elapsed=dict(power_elapsed or {})),
                           PlayerSpec(cash=float(his_cash), income=float(his_income), lives=150, towers=())))
    return build_state(sc, gd)


def _fix3_f1(gd: Any) -> bool:
    """F1: an empty board at round 3+: the hold's forks in which we are dead read P(death) 1.0."""
    from bloonsim.fork.pool import InProcessExecutor
    from bloonsim.lab import defence as D
    from bloonsim.lab.scheduler import LabScheduler
    from bloonsim.lab.store import TableStore

    say("\n== F1: a dead fork is a death (DefenceLab on a round-3 empty board, our lives 150, his cash $600, income "
        "$300; game 6 t1428: hold 0.016 with the board empty)")
    st = _scenario(gd, rnd=3, cash=300.0, lives=150, his_cash=600.0, his_income=300.0)
    need = D.lives_need(150)
    out = {}
    for flag in (False, True):
        store = TableStore()
        sch = LabScheduler(InProcessExecutor(strict=False), store)
        lab = D.DefenceLab(gd, store, sch, max_answers=1, dead_fork_is_death=flag)
        t0 = time.perf_counter()
        lab.refresh(st, 0, int(st.tick), loadout=FGH)
        lab.run_until_idle(timeout_s=900)
        hold = store.latest().row("answer", "hold")
        per = dict(hold.get("per_threat") or {})
        dead = sorted(((k, v.get("lives_lost"), round(float(v.get("p_death", 1.0)), 4)) for k, v in per.items()
                       if v.get("lives_lost") is not None and int(v["lives_lost"]) >= need), key=lambda x: -x[1])
        out[flag] = (float(hold["p_death_expected"]), bool(hold["passes_p1"]), dead)
        say(f"  dead_fork_is_death={flag}: t{st.tick} r3 hold P(death) {hold['p_death_expected']:.4f} by horizon "
            f"{ {h: round(v, 4) for h, v in (hold.get('p_death_by_horizon') or {}).items()} } passes_p1 "
            f"{hold['passes_p1']}; forks with raw leak >= need {need}: {len(dead)} of {len(per)} "
            f"(key, raw leak, P(death)) {dead[:4]}; natural fork leak "
            f"{(hold.get('natural_lives_lost') or {}).get('fork')} [{time.perf_counter() - t0:.0f} s]")
        sch.close()
    ok = bool(out[True][2]) and all(p == 1.0 for _k, _l, p in out[True][2]) and not out[True][1] \
        and out[True][0] > out[False][0]
    return verdict(ok, f"F1 t{st.tick}: with a dead fork on the empty board the hold reads P(death) "
                       f"{out[True][0]:.4f} (fails P1: {not out[True][1]}) against {out[False][0]:.4f} with the "
                       f"calibrated dead-fork value")


def _fix3_f4() -> bool:
    """F4: game 6 (DUDOLAP) at t2256: a fresh farm, the hold dies, the only passing row sells the farm for a Heli."""
    from bloonsim.decision_core.rules import LIVE_CORE

    say("\n== F4: the emergency may sell a fresh farm (RuleCoreV2 on synthetic tables, game 6 t2256: cash $486, "
        "farm 41 placed r1 / tiered r2, round 3)")
    farms = (SimpleNamespace(tower_id=41, sell_value=880.0, is_bank=False),)
    ours = _ours(cash=486.0, farms=farms, rnd=3)
    rows = [_answer("hold", 0.30, kind="hold", e_lives=60.0),
            _answer("up:glue", 0.25, cost=200.0, tid=56, e_lives=50.0),
            _answer("sell:41|place:HeliPilot", 0.002, cost=1200.0, sells=((41, 880.0),), kind="sell_fund",
                    place="HeliPilot", e_lives=0.0)]
    ok = True
    got = {}
    for flag in (False, True):
        core = LIVE_CORE(emergency_sells_recent_farms=flag)
        core.mem.touched[41] = 2  # tiered in round 2: "recent" in round 3
        d = _d2(core, _tables(rows, ours=ours))
        got[flag] = d
        say(f"  emergency_sells_recent_farms={flag}: t{TICK} {d.id} ({d.how}) cost ${d.cost:,.0f} sells "
            f"{list(d.sells)} | {d.reason}")
    ok &= got[True].keys.get("answer") == "sell:41|place:HeliPilot" and got[True].how == "p1"
    ok &= got[False].keys.get("answer") != "sell:41|place:HeliPilot"
    rows2 = [_answer("hold", 0.60, kind="hold", e_lives=90.0),
             _answer("sell:41|place:HeliPilot", 0.05, cost=1200.0, sells=((41, 880.0),), kind="sell_fund",
                     place="HeliPilot", e_lives=8.0)]
    core = LIVE_CORE()
    core.mem.touched[41] = 3
    d2 = _d2(core, _tables(rows2, ours=ours))
    say(f"  lethal (nothing passes, hold 0.60, the farm-sale Heli 0.05): t{TICK} {d2.id} ({d2.how}) | {d2.reason}")
    ok &= d2.keys.get("answer") == "sell:41|place:HeliPilot" and d2.how == "lethal"
    core = LIVE_CORE()
    rows3 = [_answer("hold", 0.30, kind="hold"),
             _answer("sell:56|place:HeliPilot", 0.0, cost=1200.0, sells=((56, 900.0),), kind="sell_fund",
                     place="HeliPilot")]
    d3 = _d2(core, _tables(rows3, ours=_ours(cash=486.0, farms=farms, rnd=3,
                                            defence=(SimpleNamespace(tower_id=56, sell_value=900.0),))))
    say(f"  a defence tower (56) is still never sold: t{TICK} {d3.id} ({d3.how})")
    ok &= d3.keys.get("answer") != "sell:56|place:HeliPilot"
    return verdict(ok, f"F4 t{TICK}: {got[True].id} ({got[True].how}) with the fresh farm sold; the guard's old "
                       f"choice {got[False].id} ({got[False].how}); defence towers still unsold")


def _fix3_f7() -> bool:
    """F7: no power row while the engine refuses the power (our own global power lock, Default ruleset)."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision_core.interface import CoreContext
    from bloonsim.decision_core.rules import LIVE_CORE
    from bloonsim.lab import answers as A
    from bloonsim.match.actions import ActivatePower
    from bloonsim.match.match import Match
    from bloonsim.opponent.instant import RHS_FRACTION, track_point

    say("\n== F7: no power row while the engine refuses it (Arena / Default: PowerGlobalCooldown "
        "4 s after any power use)")
    gd = load_game_data(None, "Arena", "Default")
    say(f"  rules.power_global_cooldown = {gd.rules.power_global_cooldown}")
    pw = ("TowerPower_Boost", RHS)
    st = _scenario(gd, rnd=6, cash=500.0, lives=150, powers=pw, power_elapsed={p: 100.0 for p in pw},
                   mode="Arena", ruleset="Default")
    m = Match.from_state(st, gd)

    def power_rows(state: Any) -> tuple[list[str], list[str]]:
        notes: list[str] = []
        specs = A.enumerate_answers(state, 0, gd, loadout=FGH, round=6, notes=notes)
        return [s.key for s in specs if s.power], [n for n in notes if n.startswith("power")]

    k0, n0 = power_rows(m.state)
    say(f"  our trackers {[(t.power, int(t.uses), int(t.max_uses), round(float(t.elapsed), 1)) for t in m.state.players[0].powers]}")
    say(f"  t{m.state.tick} lock {m.state.players[0].global_power_lock}: power rows {k0} notes {n0}")
    pt = track_point(gd, "park", str(m.state.sides[0].map_side), RHS, RHS_FRACTION)
    m.submit(0, [ActivatePower(RHS, x=float(pt[0]), y=float(pt[1]))], at_tick=m.state.tick)
    m.step()
    t_use = int(m.state.tick)
    k1, n1 = power_rows(m.state)
    lock = float(m.state.players[0].global_power_lock)
    say(f"  t{t_use} after our Red Hot Spikes (engine result "
        f"{[(r.tick, type(r.action).__name__, r.accepted) for r in m.state.action_results if r.player == 0][-1:]}): "
        f"lock {lock:.3f} s; power rows {k1}; notes {n1}")
    for _ in range(12):
        m.step()
    m.submit(0, [ActivatePower("TowerPower_Boost")], at_tick=m.state.tick)
    m.step()
    res = [(r.tick, type(r.action).__name__, r.accepted, getattr(r.reason, "value", r.reason))
           for r in m.state.action_results if r.player == 0][-1:]
    say(f"  the engine on a Tower Boost 12 ticks later (game 6 t2445): {res}")
    ok_enum = bool(k0) and not k1 and lock > 0 and bool(res) and res[0][3] == "power_locked"
    # the core: rows that predate our last power use (lives falling lifts R9 and the power gap) offer a power
    core = LIVE_CORE()
    rows = [_answer("hold", 0.30, kind="hold"), _answer("power:Boost", 0.0, kind="power", power="TowerPower_Boost")]
    snap = _tables(rows, ours=_ours(cash=100.0, rnd=6))
    obs = SimpleNamespace(me=SimpleNamespace(lives=140))
    out = {}
    for ago in (12, 300):
        core.reset()
        core.mem.power_tick = TICK - ago
        core.mem.lives = [(TICK - 10, 150)]
        d = core.decide(snap, tick=TICK, obs=obs, ctx=CoreContext(gd=gd, cash=100.0))
        out[ago] = d
        say(f"  core, lives falling, our last power {ago} ticks ago: t{TICK} {d.id} ({d.how}) flags {list(d.flags)}")
    ok_core = out[12].keys.get("answer") != "power:Boost" and "r8_power_global_lock" in out[12].flags \
        and out[300].keys.get("answer") == "power:Boost"
    return verdict(ok_enum and ok_core,
                   f"F7 t{t_use}: no power row while the lock is {lock:.2f} s (rows before the use {k0}, after {k1}); "
                   f"the engine refuses the Tower Boost {res[0][3] if res else None}; the core takes no power 12 ticks "
                   f"after its last one ({out[12].id}) and does 300 ticks after ({out[300].id})")


def _harness(gd: Any) -> tuple[Any, Any, Any, int]:
    """A round-8 park match (our Bloonchipper; his empty board) and a harness TablesPlayer bound to it."""
    from bloonsim.decision_core.player import TablesPlayer
    from bloonsim.maps_ai.book import load_book, side_spots
    from bloonsim.match.match import Match, match_info
    from bloonsim.match.scenario import TowerSpec

    meta = tuple(META_TOWERS.split(","))
    x0, y0 = side_spots(load_book(), "park", "left")["Bloonchipper"][0]
    st = _scenario(gd, rnd=8, cash=6000.0, lives=150, towers=(TowerSpec("Bloonchipper", x0, y0, (0, 0)),),
                   loadout=meta, his_cash=6000.0)
    m = Match.from_state(st, gd)
    p = TablesPlayer(gd, workers=0, own_schedule=True, background=False, lab_budget_s=0.0, towers=meta, echo=None)
    p.bind_match(m, 0)
    p.reset(match_info(m.state, gd, 0))
    chip = sorted(int(t) for t in m.state.sides[0].towers)[0]
    return m, p, p.core, chip


def _hand_decision(kind: str, how: str, key: str, acts: tuple, tick: int, token: str) -> Any:
    from bloonsim.decision_core.interface import Decision

    return Decision(tick=int(tick), round=8, kind=kind, how=how, keys={kind: key}, actions=acts, cost=0.0, sells=(),
                    reason=f"probe {kind} {key}", p1={}, p3={}, table_versions={}, tables_version=0, token=token)


def _harness_run(m: Any, p: Any, ticks: int, *, broke: bool = False) -> list[tuple[int, str, Any]]:
    """The harness: act every tick (no decision of the player's own), submit, step; (tick, kind, action) issued.
    ``broke``: our cash set to 0 before every act (every send unaffordable: it stalls)."""
    issued = []
    last = [m.state.tick]
    for _ in range(int(ticks)):
        p._next = 10 ** 9
        if broke:
            m.state.players[0].cash = 0.0
        obs = m.observe(0, since_tick=last[0])
        last[0] = m.state.tick
        acts = p.act(obs)
        if acts:
            m.submit(0, list(acts), at_tick=m.state.tick)
            issued += [(int(m.state.tick), type(x).__name__, x) for x in acts]
        m.step()
    return issued


def _r3_decision(core: Any, m: Any, chip: int, path: int, key: str) -> Any:
    from bloonsim.decision_core.interface import CoreContext
    from bloonsim.lab.store import TableStore

    now = int(m.state.tick)
    rows = [_answer("hold", 0.0, kind="hold", by_h={"now": 0.0, "+1": 0.05, "+2": 0.05}),
            _answer(key, 0.0, cost=300.0, tid=chip)]
    if path:
        from bloonsim.lab.answers import AnswerSpec
        from bloonsim.match.actions import UpgradeTower

        spec = AnswerSpec(kind="upgrade", actions=((0, UpgradeTower(int(chip), int(path))),), cost=300.0, sells=(),
                          net_cash=300.0, key=key)
        rows[1]["spec"] = spec.to_dict()
    for r in rows:
        r["base_tick"] = now
    store = TableStore()

    def mut(dd: Any) -> None:
        dd.eco = (_ours(cash=float(m.state.players[0].cash), defence=_DEF, rnd=8), None)
        for r in rows:
            dd.put("answer", r)

    store.publish(mut, tick=now)
    return core.decide(store.latest(), tick=now, ctx=CoreContext(seq=1))


def _enact_harness(p: Any, m: Any, d: Any) -> None:
    """What TablesPlayer._decide does with a decision in the harness (``_enact``, then its acted tick)."""
    obs = m.observe(0, since_tick=m.state.tick)
    p.decisions += 1
    p.last_decision = d
    p._enact(d, obs, None, int(m.state.tick), busy=bool(p._queue))
    if p.transaction is not None:
        p._acted[str(d.token)] = int(m.state.tick)
        p._acted_tick = int(m.state.tick)


def _fix3_f8(gd: Any) -> bool:
    """F8: an R3 answer pre-empts a running eco-send chain (harness TablesPlayer, the real RuleCoreV2 R3)."""
    from bloonsim.lab.answers import ENACT_TICKS
    from bloonsim.match.actions import SendBloons

    say(f"\n== F8: an R3 answer is not held behind a queued eco chain (harness; enact delay {ENACT_TICKS} ticks)")
    m, p, core, chip = _harness(gd)
    for _ in range(30):
        m.step()
    t0 = int(m.state.tick)
    eco = _hand_decision("economy", "r5", "eco:RedGroup1x8", tuple((i * 120, SendBloons("RedGroup1"))
                                                                  for i in range(8)), t0, "probe-eco-1")
    _enact_harness(p, m, eco)
    say(f"  t{t0} enacted {eco.id} ({eco.how}): 8 sends every 120 ticks, the chain's last send due t{t0 + 840}")
    _harness_run(m, p, 130)
    d = _r3_decision(core, m, chip, 0, "up:def")
    td = int(m.state.tick)
    left = len(p._queue)
    _enact_harness(p, m, d)
    cancel = p.tx_cancel
    say(f"  t{td} decision {d.id} ({d.how}) with {left} eco sends still queued: tx_cancel {cancel}; queue now "
        f"{[(t, type(x).__name__) for t, x in p._queue]}; notes {[n for n in p.notes if 'tx:' in n][-2:]}")
    _harness_run(m, p, ENACT_TICKS + 5)
    up = [(r.tick, r.accepted) for r in m.state.action_results if r.player == 0
          and type(r.action).__name__ == "UpgradeTower" and int(r.action.tower_id) == chip]
    landed = up[0][0] if up else None
    ok = d.how == "r3" and cancel == "eco_preempt" and landed is not None and up[0][1] \
        and landed - td <= ENACT_TICKS
    p.close()
    # live: the player sets the cancel for an eco-send transaction (the loop's Runner cancels the running one)
    from bloonsim.decision_core.player import TablesPlayer

    lp = TablesPlayer(gd, workers=0, own_schedule=False, background=False, lab_budget_s=0.0,
                      towers=tuple(META_TOWERS.split(",")), echo=None)
    obs = m.observe(0, since_tick=m.state.tick)
    tl = int(m.state.tick)
    eco2 = _hand_decision("economy", "r5", "eco:RedGroup1x8", tuple((i * 120, SendBloons("RedGroup1"))
                                                                   for i in range(8)), tl, "probe-eco-live")
    lp.tx_cancel = None
    lp._enact(eco2, obs, None, tl, busy=False)
    r3 = _r3_decision(LIVE_CORE_NEW(), m, chip, 0, "up:def")
    lp.tx_cancel = None
    lp._enact(r3, obs, None, tl + 100, busy=False)
    live_cancel = lp.tx_cancel
    rush2 = _hand_decision("rush", "p3:template", "rush:live", ((0, SendBloons("RedGroup1")),
                                                                (600, SendBloons("RedGroup1"))), tl, "probe-rush-live")
    lp.tx_cancel = None
    lp._enact(rush2, obs, None, tl + 200, busy=False)
    r3b = _r3_decision(LIVE_CORE_NEW(), m, chip, 1, "up:def1")
    lp.tx_cancel = None
    lp._enact(r3b, obs, None, tl + 300, busy=False)
    rush_cancel = lp.tx_cancel
    say(f"  live: t{tl + 100} {r3.id} ({r3.how}) while the eco chain handed at t{tl} runs: tx_cancel {live_cancel}; "
        f"t{tl + 300} {r3b.id} while a rush handed at t{tl + 200} runs: tx_cancel {rush_cancel}")
    ok &= live_cancel == "eco_preempt" and rush_cancel is None
    lp.close()
    return verdict(ok, f"F8 t{td}: the R3 answer {d.id} pre-empted the eco chain ({left} sends left) and landed at "
                       f"t{landed} ({None if landed is None else landed - td} ticks after the decision, enact delay "
                       f"{ENACT_TICKS}); held behind the chain it would have waited until t{t0 + 840}; live, the player "
                       f"sets tx_cancel {live_cancel} for an eco chain and none for a rush ({rush_cancel})")


def LIVE_CORE_NEW() -> Any:
    from bloonsim.decision_core.rules import LIVE_CORE

    return LIVE_CORE()


def _fix3_i47(gd: Any) -> bool:
    """Issue 47: a defence answer taken during a spaced rush is queued alongside its sends (harness)."""
    from bloonsim.lab.answers import ENACT_TICKS
    from bloonsim.match.actions import SendBloons

    say("\n== issue 47: a running rush of spaced sends does not hold an economy / defence decision (harness)")
    m, p, core, chip = _harness(gd)
    for _ in range(30):
        m.step()
    t0 = int(m.state.tick)
    rush = _hand_decision("rush", "p3:template", "rush:probe", tuple((i * 150, SendBloons("RedGroup1"))
                                                                    for i in range(10)), t0, "probe-rush-1")
    _enact_harness(p, m, rush)
    say(f"  t{t0} enacted {rush.id}: 10 sends every 150 ticks, the last due t{t0 + 1350}")
    _harness_run(m, p, 160)
    d = _r3_decision(core, m, chip, 1, "up:def1")
    td = int(m.state.tick)
    _enact_harness(p, m, d)
    cancel = p.tx_cancel
    say(f"  t{td} decision {d.id} ({d.how}): tx_cancel {cancel}; queue "
        f"{[(t, type(x).__name__) for t, x in p._queue][:4]}...; notes {[n for n in p.notes if 'tx:' in n][-1:]}")
    issued = _harness_run(m, p, 1300)
    up = [(r.tick, r.accepted) for r in m.state.action_results if r.player == 0
          and type(r.action).__name__ == "UpgradeTower" and int(r.action.tower_id) == chip]
    sends = [t for t, k, _x in issued if k == "SendBloons"]
    landed = up[0][0] if up else None
    ok = landed is not None and up[0][1] and landed - td <= ENACT_TICKS and cancel is None \
        and len(sends) >= 8 and not p._queue
    p.close()
    return verdict(ok, f"issue 47 t{td}: {d.id} landed at t{landed} ({None if landed is None else landed - td} "
                       f"ticks after the decision) while the rush kept sending ({len(sends)} sends after it, the last "
                       f"t{max(sends) if sends else None}); before, it waited until t{t0 + 1350}")


# ==================================================================================================================
# leak: F2 + F3 + F6 (the def-leak challenger)
# ==================================================================================================================

def _leak_row(key: str, pde: float, *, cost: float, raw: dict, nat: int, kind: str = "upgrade", tid: int = 56,
              place: str | None = None, threats: dict | None = None) -> dict:
    """A synthetic ANSWER row carrying what ``rules.expected_leak`` reads: per THREAT key its mass / horizon and the
    raw fork leak, the natural fork leak and p_none per horizon."""
    r = _answer(key, pde, cost=cost, kind=kind, tid=tid, place=place)
    th = threats or {}
    r["per_threat"] = {k: {"p_death": pde, "lives_lost": int(raw[k]), "p": th[k][0], "horizon": th[k][1],
                           "inherited": False} for k in raw}
    r["natural_lives_lost"] = {"fork": int(nat)}
    hs = sorted({h for _p, h in th.values()})
    r["p_none_by_horizon"] = {h: max(0.0, 1.0 - sum(p for p, hh in th.values() if hh == h)) for h in hs}
    return r


def _leak_synthetic() -> bool:
    from bloonsim.decision_core.rules import LIVE_CORE, expected_leak

    say("== F2 + F3 (synthetic tables, Farm / Glue Gunner / Heli Pilot, round 6, 150 lives, cash $1,300): the hold "
        "dies (P(death) 0.30)")
    th = {"40xBlueSpaced1|now": (0.3, "now"), "60xGreenSpaced1|now": (0.2, "now")}
    rows = [_leak_row("hold", 0.30, cost=0.0, kind="hold", raw={"40xBlueSpaced1|now": 150, "60xGreenSpaced1|now": 150},
                      nat=20, threats=th),
            _leak_row("up:56.0->10", 0.010, cost=120.0, raw={"40xBlueSpaced1|now": 145, "60xGreenSpaced1|now": 148},
                      nat=19, threats=th),
            _leak_row("place:GlueGunner@60,196", 0.015, cost=275.0, kind="place", place="GlueGunner",
                      raw={"40xBlueSpaced1|now": 140, "60xGreenSpaced1|now": 145}, nat=17, threats=th),
            _leak_row("place:HeliPilot@120,150", 0.000, cost=1200.0, kind="place", place="HeliPilot",
                      raw={"40xBlueSpaced1|now": 4, "60xGreenSpaced1|now": 10}, nat=0, threats=th),
            _leak_row("tgt:56->Strong", 0.050, cost=0.0, kind="targeting", tid=56,
                      raw={"40xBlueSpaced1|now": 147, "60xGreenSpaced1|now": 148}, nat=19, threats=th),
            _leak_row("tgt:57->Close", 0.060, cost=0.0, kind="targeting", tid=57,
                      raw={"40xBlueSpaced1|now": 150, "60xGreenSpaced1|now": 150}, nat=20, threats=th)]
    for r in rows:
        if r["key"].startswith("tgt:"):
            from bloonsim.lab.answers import AnswerSpec
            from bloonsim.match.actions import SetTargeting

            spec = AnswerSpec(kind="targeting", actions=((0, SetTargeting(int(r["key"][4:6]), r["key"].split(">")[1])),),
                              cost=0.0, sells=(), net_cash=0.0, key=r["key"])
            r["spec"] = spec.to_dict()
    hold_leak = expected_leak(rows[0])
    for r in rows:
        el = expected_leak(r)
        say(f"  {r['key']:<26} cost ${r['cost']:>6,.0f} P(death) {r['p_death_expected']:.3f} expected leak {el:6.1f} "
            f"saves {hold_leak - el:6.1f} net ${20.0 * (hold_leak - el) - r['cost']:,.0f} (life $20)")
    ours = _ours(cash=1300.0, rnd=6, defence=(SimpleNamespace(tower_id=56, sell_value=200.0),
                                               SimpleNamespace(tower_id=57, sell_value=200.0)))
    got = {}
    for flag in (False, True):
        d = _d2(LIVE_CORE(leak_priced_defence=flag), _tables(rows, ours=ours))
        got[flag] = d
        say(f"  leak_priced_defence={flag}: t{TICK} {d.id} ({d.how}) ${d.cost:,.0f} actions "
            f"{[type(x).__name__ for _o, x in d.actions]} flags {list(d.flags)}\n      reason: {d.reason}")
    ok = got[False].keys.get("answer") == "up:56.0->10" and got[True].keys.get("answer") == "place:HeliPilot@120,150" \
        and any(f == "free_row_compounded:tgt:56->Strong" for f in got[True].flags)
    # R3 (the hold passes P1, its expected leak is above 0): the old rule's cheapest passing upgrade, the new one's
    ok3 = True
    small = None
    for tag, hraw, hnat, uraw in (("big leak", 150, 20, 148), ("small leak", 60, 5, 58)):
        th3 = {"40xBlueSpaced1|+1": (0.5, "+1")}
        rows3 = [_leak_row("hold", 0.010, cost=0.0, kind="hold", raw={"40xBlueSpaced1|+1": hraw}, nat=hnat,
                           threats=th3),
                 _leak_row("up:56.0->10", 0.008, cost=120.0, raw={"40xBlueSpaced1|+1": uraw}, nat=hnat, threats=th3),
                 _leak_row("place:HeliPilot@120,150", 0.000, cost=1200.0, kind="place", place="HeliPilot",
                           raw={"40xBlueSpaced1|+1": 0}, nat=0, threats=th3)]
        ours3 = _ours(cash=2000.0, rnd=6, defence=(SimpleNamespace(tower_id=56, sell_value=200.0),))
        hl3 = expected_leak(rows3[0])
        for r in rows3:
            el = expected_leak(r)
            say(f"  R3 ({tag}) rows: {r['key']:<26} cost ${r['cost']:>6,.0f} expected leak {el:5.1f} net "
                f"${20.0 * (hl3 - el) - r['cost']:,.0f}")
        got3 = {}
        for flag in (False, True):
            d = _d2(LIVE_CORE(leak_priced_defence=flag), _tables(rows3, ours=ours3))
            got3[flag] = d
            say(f"  R3 ({tag}) leak_priced_defence={flag}: t{TICK} {d.id} ({d.how}) flags {list(d.flags)} | "
                f"{d.reason}")
        if tag == "big leak":
            ok3 &= got3[False].keys.get("answer") == "up:56.0->10" and got3[True].keys.get("answer") == \
                "place:HeliPilot@120,150" and got3[True].how == "r3"
            big = got3
        else:
            ok3 &= got3[True].how != "r3" and "r3_no_positive_net" in got3[True].flags
            small = got3
    ok &= verdict(ok, f"F2/F3 t{TICK}: the old rule bought {got[False].id} (${got[False].cost:,.0f}); the new one "
                      f"{got[True].id} (${got[True].cost:,.0f}) with the largest net value, the free row "
                      f"tgt:56->Strong compounded (flag free_row_not_forked); tgt:57->Close (saves 0) dropped")
    ok &= verdict(ok3, f"F6 t{TICK}: the hold passes P1; the old R3 buys {big[False].id} on the dollar trigger; the new "
                       f"R3 buys {big[True].id} (net > 0) and nothing when every net is <= 0 ({small[True].id}, "
                       f"flag r3_no_positive_net)")
    return ok


def _leak_real(a: Any) -> bool:
    """The real DefenceLab on a Farm / Glue / Heli board; RuleCoreV2 with the switch off and on, same rows."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision_core.interface import CoreContext
    from bloonsim.decision_core.rules import LIVE_CORE, expected_leak
    from bloonsim.economy.eco_table import eco_rows
    from bloonsim.fork.pool import InProcessExecutor
    from bloonsim.lab import defence as D
    from bloonsim.lab.scheduler import LabScheduler
    from bloonsim.lab.store import TableStore
    from bloonsim.maps_ai.book import load_book, side_spots
    from bloonsim.match.scenario import TowerSpec

    gd = load_game_data()
    spots = side_spots(load_book(), "park", "left")
    fx, fy = spots["BananaFarm"][0]
    gx, gy = (spots.get("GlueGunner") or spots["Bloonchipper"])[0]  # the book has no Glue spot on park
    st = _scenario(gd, rnd=a.round, cash=a.cash, lives=150, his_cash=a.his_cash, his_income=a.his_income,
                   towers=(TowerSpec("BananaFarm", fx, fy, (1, 0)), TowerSpec("GlueGunner", gx, gy, (1, 0))))
    say(f"\n== real DefenceLab: park round {a.round}, Farm 1-0 + Glue 1-0, cash ${a.cash:,.0f}, his cash "
        f"${a.his_cash:,.0f} income ${a.his_income:,.0f}")
    store = TableStore()
    sch = LabScheduler(InProcessExecutor(strict=False), store)
    lab = D.DefenceLab(gd, store, sch)
    t0 = time.perf_counter()
    lab.refresh(st, 0, int(st.tick), loadout=FGH)
    lab.run_until_idle(timeout_s=1800)
    snap = store.latest()
    ans = [r for r in snap.answer if r.get("kind") == "answer"]
    hold = snap.row("answer", "hold")
    hl = expected_leak(hold)
    say(f"  {len(ans)} answer rows in {time.perf_counter() - t0:.0f} s; hold P(death) {hold['p_death_expected']:.3f} "
        f"expected leak {hl:.1f}")
    eco = tuple(eco_rows(st, gd, me=0))
    got = {}
    for flag in (False, True):
        core = LIVE_CORE(leak_priced_defence=flag)
        core.mem.opening_done = True
        d = core.decide(snap, eco=eco, state=st, me=0, tick=int(st.tick), ctx=CoreContext(gd=gd))
        got[flag] = d
        say(f"  leak_priced_defence={flag}: {d.id} ({d.how}) ${d.cost:,.0f} | {d.reason}")
    for flag, d in got.items():
        k = d.keys.get("answer")
        r = snap.row("answer", k) if k else None
        if r is not None:
            say(f"    {k}: cost ${r['cost']:,.0f} expected leak {expected_leak(r):.1f} (saves {hl - expected_leak(r):.1f})"
                f" P(death) {r['p_death_expected']:.3f}")
    keys = [k for k in (got[False].keys.get("answer"), got[True].keys.get("answer")) if k]
    keys += [r["key"] for r in sorted(ans, key=lambda r: hl - expected_leak(r), reverse=True)[:1] if r["key"] not in keys]
    for k in keys:
        r = snap.row("answer", k)
        s = hl - expected_leak(r)
        pc = float(r.get("priced_cost") or r["cost"])
        say(f"    net of {k} (P(death) {r['p_death_expected']:.3f}, saves {s:.1f}, ${pc:,.0f}): at 150 lives "
            f"${20.0 * s - pc:,.0f}, at 40 lives ${20.0 * 150.0 / 40.0 * s - pc:,.0f}")
    top = sorted(ans, key=lambda r: hl - expected_leak(r), reverse=True)[:6]
    say("  rows saving the most: " + "; ".join(f"{r['key']} ${r['cost']:,.0f} saves {hl - expected_leak(r):.1f}"
                                               for r in top))
    sch.close()
    # informational (no verdict): what the two rules choose on real rows of this state
    say(f"INFO: real rows (round {a.round}): the switch off chose {got[False].id} ({got[False].how}), on "
        f"{got[True].id} ({got[True].how})")
    return True


def cmd_leak(a: Any) -> int:
    ok = _leak_synthetic()
    if a.real:
        ok &= _leak_real(a)
    return 0 if ok else 2


def _fix3_stall(gd: Any) -> bool:
    """A rush send stalled past STALL_TICKS drops the rush's rows only; a decision queued alongside keeps its rows."""
    from bloonsim.match.actions import SendBloons, SetTargeting
    from bloonsim.search.player import STALL_TICKS

    say(f"\n== stall: a rush's sends stall past STALL_TICKS ({STALL_TICKS}): the rows of a decision queued "
        f"alongside stay (harness)")
    m, p, core, chip = _harness(gd)
    for _ in range(30):
        m.step()
    t0 = int(m.state.tick)
    rush = _hand_decision("rush", "p3:template", "rush:stall", tuple((i * 100, SendBloons("RedGroup1"))
                                                                    for i in range(10)), t0, "probe-rush-stall")
    _enact_harness(p, m, rush)
    _harness_run(m, p, 20)
    off = STALL_TICKS + 150
    tg = _hand_decision("answer", "r3", "tgt:probe", ((off, SetTargeting(int(chip), "Last")),), int(m.state.tick),
                        "probe-tgt-stall")
    td = int(m.state.tick)
    _enact_harness(p, m, tg)
    say(f"  t{t0} rush of 10 sends every 100 ticks; t{td} {tg.id} queued alongside, its targeting due t{td + off}; "
        f"our cash held at $0 from now (every send stalls)")
    _harness_run(m, p, off + 60, broke=True)
    res = [(r.tick, r.accepted) for r in m.state.action_results if r.player == 0
           and type(r.action).__name__ == "SetTargeting"]
    notes = [n for n in p.notes if "dropped" in n or "kept" in n]
    say(f"  notes {notes[-3:]}; queue now {len(p._queue)} rows; targeting results {res}")
    ok = bool(res) and res[0][1] and any("kept 1 rows" in n for n in notes) and not p._queue
    p.close()
    return verdict(ok, f"stall: the rush's sends were dropped after the stall and the queued targeting landed at "
                       f"t{res[0][0] if res else None} (due t{td + off})")


def _fix3_r0lock() -> bool:
    """R0's opening spikes wait for the global power lock."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision_core.interface import CoreContext
    from bloonsim.decision_core.rules import LIVE_CORE

    say("\n== R0 spikes and the global power lock (Arena / Default, synthetic tables, round 1)")
    gd = load_game_data(None, "Arena", "Default")
    rows = [_answer("hold", 0.0, kind="hold"), _answer("power:RedHotSpikes", 0.0, kind="power", power=RHS)]
    out = {}
    for ago in (12, 300):
        core = LIVE_CORE()
        core.mem.power_tick = TICK - ago
        core.mem.spike_at = TICK - 1
        core.mem.spike_frac = 0.85
        d = core.decide(_tables(rows, ours=_ours(cash=100.0, rnd=1, defence=_DEF)), tick=TICK,
                        ctx=CoreContext(gd=gd, cash=100.0))
        out[ago] = d
        say(f"  our last power {ago} ticks ago: t{TICK} {d.id} ({d.how}) flags {list(d.flags)}")
    ok = out[12].keys.get("answer") != "open:spikes" and "r0_power_global_lock" in out[12].flags \
        and out[300].keys.get("answer") == "open:spikes"
    return verdict(ok, f"R0 lock t{TICK}: no opening spikes 12 ticks after a power ({out[12].id}), spikes 300 ticks "
                       f"after ({out[300].id})")


def _fix3_rebuy() -> bool:
    """After R2's emergency sold a farm, R4 buys no farm in the same round (no_farm_rebuy_after_emergency_sale)."""
    from bloonsim.decision_core.interface import CoreContext
    from bloonsim.decision_core.rules import LIVE_CORE
    from bloonsim.lab.store import TableStore

    say("\n== no farm re-bought in the round R2's emergency sold one (smoke game t1758 sale, t1800 re-buy)")
    farms = (SimpleNamespace(tower_id=21, sell_value=880.0, is_bank=False),)
    sale = [_answer("hold", 0.15, kind="hold"),
            _answer("sell:21|place:GlueGunner", 0.0, cost=445.0, sells=((21, 880.0),), kind="sell_fund",
                    place="GlueGunner")]
    farm = _move("farm.tier:9:0", 1779.0, 1100.0, tid=9)
    out = {}
    for flag in (True, False):
        core = LIVE_CORE(no_farm_rebuy_after_emergency_sale=flag)
        d1 = core.decide(_tables(sale, ours=_ours(cash=225.0, farms=farms, rnd=2)), tick=TICK,
                         ctx=CoreContext(cash=225.0))
        t2 = TICK + 200
        rows = [_answer("hold", 0.0, kind="hold")]
        for r in rows:
            r["base_tick"] = t2
        store = TableStore()

        def mut(dd: Any, rows: list = rows) -> None:
            dd.eco = (_ours(cash=1355.0, rnd=2, defence=_DEF), None)
            for r in rows:
                dd.put("answer", r)

        store.publish(mut, tick=t2)
        d2 = core.decide(store.latest(), tick=t2, ctx=CoreContext(economy_moves=(farm,), cash=1355.0))
        out[flag] = (d1, d2)
        say(f"  no_farm_rebuy_after_emergency_sale={flag}: t{TICK} {d1.id} ({d1.how}); t{t2} {d2.id} ({d2.how}) "
            f"flags {list(d2.flags)}")
    ok = out[True][0].keys.get("answer") == "sell:21|place:GlueGunner" and out[True][1].how != "r4" \
        and "r4_farm_sold_this_round" in out[True][1].flags and out[False][1].how == "r4"
    return verdict(ok, f"rebuy: after the emergency farm sale the same round's farm purchase waits "
                       f"({out[True][1].id}); with the switch off R4 buys it ({out[False][1].id})")


def cmd_fix3(a: Any) -> int:
    from bloonsim.data.gamedata import load_game_data

    gd = load_game_data()
    items = [x for x in a.items.split(",") if x]
    ok = True
    if "f1" in items:
        ok &= _fix3_f1(gd)
    if "f4" in items:
        ok &= _fix3_f4()
    if "f7" in items:
        ok &= _fix3_f7()
    if "f8" in items:
        ok &= _fix3_f8(gd)
    if "i47" in items:
        ok &= _fix3_i47(gd)
    if "stall" in items:
        ok &= _fix3_stall(gd)
    if "r0lock" in items:
        ok &= _fix3_r0lock()
    if "rebuy" in items:
        ok &= _fix3_rebuy()
    return 0 if ok else 2


def cmd_show(a: Any) -> int:
    """One line per record of a tables/1 log in a tick range (what each decision did and why)."""
    from bloonsim.decision_core.record import read

    for r in sorted(read(a.path), key=lambda r: int(r["tick"])):
        t = int(r["tick"])
        if t < a.start or (a.end is not None and t > a.end):
            continue
        d = r.get("decision") or {}
        if a.grep and a.grep not in json.dumps(r, default=str):
            continue
        acts = [x[1].get("type") if isinstance(x[1], dict) else str(x[1]) for x in d.get("actions") or ()]
        say(f"t{t} r{r.get('round')} lives {r.get('lives')} cash {r.get('cash')} fall {int(bool(r.get('lives_falling')))}"
            f" held {r.get('held_back')!r:.60} | {d.get('id')} ({d.get('how')}) ${d.get('cost')} {acts} flags "
            f"{d.get('flags')} hold t{(r.get('hold') or {}).get('base_tick')} | {str(d.get('reason'))[:a.width]}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("game")
    g.add_argument("--map", default="park")
    g.add_argument("--seed", type=int, default=1)
    g.add_argument("--core-seed", type=int, default=1)
    g.add_argument("--max-round", type=int, default=10)
    g.add_argument("--max-ticks", type=int, default=None)
    g.add_argument("--towers0", default=LIVE_TOWERS)
    g.add_argument("--towers1", default=META_TOWERS)
    g.add_argument("--opponent", default="meta")
    g.add_argument("--lab-budget-s", type=float, default=1.0)
    g.add_argument("--workers", type=int, default=0)
    g.add_argument("--out", default=None)
    g.add_argument("--echo", action="store_true")
    g.add_argument("--spike-draw", default=None, metavar="OFFSET:FRAC",
                   help="preset the core's spike draws (tick offset into round 1, route fraction)")
    an = sub.add_parser("analyse")
    an.add_argument("path")
    an.add_argument("--match-json", default=None)
    sub.add_parser("reserve")
    sub.add_parser("emergency")
    sub.add_parser("stall")
    lv = sub.add_parser("live")
    lv.add_argument("--lab-budget-s", type=float, default=2.0)
    sp = sub.add_parser("spikes")
    sp.add_argument("--map", default="park")
    sp.add_argument("--seeds", default="1,2,3,4,5")
    sp.add_argument("--opponent", default="meta")
    sp.add_argument("--lab-budget-s", type=float, default=0.3)
    sp.add_argument("--late", action="store_true")
    rp = sub.add_parser("replay")
    rp.add_argument("--session", default=str(SESSION))
    rp.add_argument("--ticks", type=int, nargs="+", default=[2400, 3200])
    rp.add_argument("--workers", type=int, default=None)
    sh = sub.add_parser("show")
    sh.add_argument("path")
    sh.add_argument("--start", type=int, default=0)
    sh.add_argument("--end", type=int, default=None)
    sh.add_argument("--grep", default=None)
    sh.add_argument("--width", type=int, default=160)
    for name, workers, budget, rnd in (("killloop", 4, 1.0, 10), ("livelock", 0, 0.2, 14)):
        k = sub.add_parser(name)
        k.add_argument("--map", default="park")
        k.add_argument("--seed", type=int, default=1)
        k.add_argument("--max-round", type=int, default=rnd)
        k.add_argument("--max-ticks", type=int, default=None)
        k.add_argument("--towers", default=LIVE_TOWERS)
        k.add_argument("--his-lives", type=int, default=150)
        k.add_argument("--workers", type=int, default=workers)
        k.add_argument("--lab-budget-s", type=float, default=budget)
        k.add_argument("--out", default=None)
    la = sub.add_parser("livelock-analyse")
    la.add_argument("path")
    fx = sub.add_parser("fix3")
    fx.add_argument("--items", default="f1,f4,f7,f8,i47,stall,r0lock,rebuy")
    lk = sub.add_parser("leak")
    lk.add_argument("--real", action="store_true")
    lk.add_argument("--round", type=int, default=6)
    lk.add_argument("--cash", type=float, default=1300.0)
    lk.add_argument("--his-cash", type=float, default=1500.0)
    lk.add_argument("--his-income", type=float, default=450.0)
    a = ap.parse_args(argv)
    if a.cmd == "livelock-analyse":
        return livelock_analyse(Path(a.path))
    fn = {"game": cmd_game, "analyse": cmd_analyse, "reserve": cmd_reserve, "emergency": cmd_emergency,
          "live": cmd_live, "stall": cmd_stall, "spikes": cmd_spikes, "replay": cmd_replay, "show": cmd_show,
          "killloop": cmd_killloop, "livelock": cmd_livelock, "fix3": cmd_fix3, "leak": cmd_leak}[a.cmd]
    return fn(a)


if __name__ == "__main__":
    sys.exit(main())
