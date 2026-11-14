"""The per-round search, one fixture and round (``ROUND_LADDER.md`` §2.3, brief L4).

    tools/ladder.py search --version V --round J --fids F [F ...] [--loadout own|pro] [--procs 1] [--cap-s 1500]
        [--tier full]
    tools/ladder.py search-one --fid F --version V --round J [--loadout own|pro] [--tier full]   (the child;
        PYTHONHASHSEED=0)

The main run is replayed at ``--tier`` (default ``ladder_lib.params.LADDER_TIER``, the ladder games' tier).

From the bot's own state at T(j) (round 1: tick 0), every line reachable on the ``SLICE_TICKS`` grid by the atoms of
:mod:`ladder_lib.atoms`, with the opponent doing exactly what he did in the bot's main run (his logged submissions
of rounds <= j replayed at their ticks; round j+1's for the frozen hold). The main run is replayed in process (the
ladder game's construction, :func:`ladder_lib.game.setup_game`) to T(j+2): it gives the root state, the bot's
logged line, the opponent's log (``Action`` objects) and T(j+1), T(j+2).

**Search.** A time-sliced beam on the engine, no value function. A node is a ``Rollout`` at a slice boundary;
its children are the node with up to ``ATOMS_PER_SLICE`` atoms submitted now (every affordable combination, at most
``MAX_COMBOS``), plus the node itself (wait); each is stepped to the next boundary or its own round j+1 start
(``StopWhen(round_reached=j+1)``; a node that started round j+1 is finished). A free node collects its bananas
every slice (a ``CollectAt`` on every pickup of its field). Merge: equal (board with targeting, both send queues
and in-flight sends, cash rounded to ``MERGE_CASH``, income, lives, powers left). Exact-board dominance: among
nodes of one (board, queues, powers), only those not dominated on (lives, cash, income) are kept. Beam: at most
``BEAM`` nodes; the forced lines always; ``BEAM_DEFENCE_SHARE`` of the beam by defence spend; the rest round-robin
over the distinct lives values, best ``FW(NEAR_ROUNDS)`` first (the owner, 2026-11-13: lives are not a hard
constraint). ``exhaustive`` = the beam, the combination cap and the wall cap never cut anything (merging and the
exact-board dominance are the only reductions).

**Forced lines.** ``bot``: the bot's logged submissions of rounds <= j (banana clicks included) from the root;
``pro``: the pro in the seat (the record's slot the bot takes) played by ``players.pro.ProReplayPlayer`` on a
clone of the root, his submissions logged and replayed the same way (in the own loadout his placements of towers
the bot does not own are refused by the engine). Both stay in the beam and their prefixes are expanded like any
node.

**Finals.** The finished nodes on the pre-hold frontier (lives, income, farm rate, liquid, defence spend, powers
left), at most ``FINALS`` (round-robin over lives by ``FW``), plus the forced lines, get the frozen hold of round
j+1 (``hold.frozen_hold``; the opponent's round-(j+1) submissions moved by the fork's T(j+1) minus the main run's,
``HOLD_RETIME``) and the measure of §2.2 against P (``table.judge_fixture``). Reported: the frontier on (lives,
frozen-hold lives lost, income, farm rate, liquid moved to P's clock, powers left), the bot's line, the pro's line
(run P from the reference file, and the forced pro line), the line of most ``FW(near)`` at the starting lives, the
line of most ``FW(near)`` overall and the lives it paid, whether any line dominates P, and ``LIFE_PRICE``'s priced
best when set. Output: ``<ladder>/<version>/<loadout>/r<j>/search/<fid>_r<j>.json``.
"""

from __future__ import annotations

import argparse
import itertools
import json
import sys
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

from ladder_lib.params import LADDER_TIER

SCHEMA = "ladder-search/1"
#: the pre-hold frontier of the finished nodes (more is better on each; ``powers`` = uses left)
FREE_KINDS = frozenset({"targeting", "ability", "power"})
PREHOLD_DIMS =(("lives", 1), ("income", 1), ("farm_rate", 1), ("liquid", 1), ("defspend", 1), ("powers", 1))


# ------------------------------------------------------------------------------------------------------------------
# nodes
# ------------------------------------------------------------------------------------------------------------------
class Node:
    __slots__ = ("r", "line", "defspend", "spend", "forced", "fi", "obs", "done", "dead", "T", "name", "fw",
                 "liquid", "farm_rate", "nopow", "tiers", "fresh")

    def __init__(self, r: Any, line: list, defspend: float = 0.0, spend: float = 0.0, forced: list | None = None,
                 fi: int = 0, name: str | None = None) -> None:
        self.r, self.line, self.defspend, self.spend = r, line, defspend, spend
        self.forced, self.fi, self.name = forced, fi, name
        self.obs: Any = None
        self.done = self.dead = False
        self.nopow = 0  # no power atom is offered before this tick (a power refused on this line, e.g. locked)
        self.tiers: dict | None = None  # tower id -> (p1, p2) at the last observation
        self.fresh: set = set()  # towers placed or upgraded since the observation before it
        self.T: int | None = None
        self.fw = self.liquid = self.farm_rate = 0.0


def _lives(n: Node, me: int) -> int:
    return max(0, int(n.r.lives(me)))


def _powers_left(obs: Any) -> tuple:
    return tuple(sorted((str(p.power), int(p.uses_left)) for p in (getattr(obs.me, "powers", None) or ())))


def board_of(obs: Any) -> tuple:
    """Our board from an observation: (type, p1, p2, x, y, targeting) per tower, sorted (``answers.board_signature``
    without the plane path, which the observation's ``flight_path`` gives for an aircraft)."""
    rows = []
    for t in getattr(obs.my_board, "towers", None) or ():
        if str(getattr(t, "kind", "tower")) != "tower":
            continue
        rows.append((str(t.type_name), int(t.p1), int(t.p2), round(float(t.x), 1), round(float(t.y), 1),
                     None if t.targeting is None else str(t.targeting), getattr(t, "flight_path", None)))
    return tuple(sorted(rows, key=repr))


def signature(n: Node, me: int, opp: int, params: Any) -> tuple:
    """The merge key (module docstring)."""
    r, obs = n.r, n.obs
    q = (r.queue_len(me), r.queue_len(opp), r.inflight_sends(me), r.inflight_sends(opp))
    cash = float(obs.me.cash or 0.0)
    return (board_of(obs), q, _powers_left(obs), int(round(cash / float(params.MERGE_CASH))),
            round(float(obs.me.income or 0.0), 1), _lives(n, me), bool(n.done))


# ------------------------------------------------------------------------------------------------------------------
# the main run, replayed in process
# ------------------------------------------------------------------------------------------------------------------
def replay_main(fixture: Mapping[str, Any], version: Mapping[str, Any], tier: str, loadout: str, j: int,
                sink_path: Path, root_round: int | None = None) -> dict[str, Any]:
    """Play the ladder game of ``fixture`` to T(j+2) (the bot acting), keep a clone at T(root_round) (default j;
    round 1: right after ``start_players``) and the logs. ``{gs, root, bot_rows, pro_rows, round_ticks, stop_ticks,
    snaps, digest, wall_s}``; ``bot_rows`` / ``pro_rows``: the submissions made after the clone point, ``(apply tick,
    round at submission, slot, seq, action)``."""
    from bloonsim.league import game as G
    from bloonsim.league import row as R
    from bloonsim.league.bots import close_bot

    from ladder_lib.game import Driver, setup_game, snapshot

    t0 = time.perf_counter()
    sink_path.parent.mkdir(parents=True, exist_ok=True)
    sink = R.ForecastSink(sink_path)
    gs = setup_game(fixture, version, tier, loadout, sink)
    try:
        r = gs.r
        bot_log: list[tuple] = []
        pro_log: list[tuple] = []
        drv = Driver(r, gs.slots, gs.b, bot_log, pro_log, gs.sampler, int(gs.cfg.max_ticks) + G.CHUNK_TICKS)
        snaps: dict[str, Any] = {}
        root = None
        nb = npro = 0
        rr = int(j if root_round is None else root_round)
        if rr <= 1:
            root = r.clone()
        for jj in range(1, int(j) + 2):
            if not drv.to_round(jj + 1):
                break
            snaps[str(jj)] = {"bot": snapshot(r.state, gs.b, gs.gd, gs.sampler),
                              "opp": snapshot(r.state, gs.p, gs.gd, gs.sampler)}
            if jj + 1 == rr:
                root = r.clone()
                nb, npro = len(bot_log), len(pro_log)
        rep = gs.bot.report() if hasattr(gs.bot, "report") else {}
        out = {"gs": gs, "root": root, "bot_rows": bot_log[nb:], "pro_rows": pro_log[npro:],
               "round_ticks": {int(k): int(v) for k, v in gs.sampler._round_tick.items()},
               "stop_ticks": dict(drv.stop_ticks), "snaps": snaps, "digest": r.digest(),
               "forks": (rep or {}).get("forks_run"), "wall_s": round(time.perf_counter() - t0, 2)}
    finally:
        close_bot(gs.bot)
        try:
            sink.close()
        except Exception:  # noqa: BLE001
            pass
    return out


class _LoadoutFilter:
    """A pro player whose placements of towers outside ``loadout`` are dropped before they are submitted (the
    simulator does not refuse a tower outside the player's loadout; the bot cannot place it). Counts the drops."""

    def __init__(self, player: Any, loadout: Sequence[str]) -> None:
        self.player = player
        self.loadout = frozenset(str(t) for t in loadout)
        self.dropped: dict[str, int] = {}

    def __getattr__(self, name: str) -> Any:
        return getattr(self.player, name)

    def act(self, obs: Any) -> list[Any]:
        out = []
        for a in self.player.act(obs) or ():
            if type(a).__name__ == "PlaceTower" and str(a.tower) not in self.loadout:
                self.dropped[str(a.tower)] = self.dropped.get(str(a.tower), 0) + 1
                continue
            out.append(a)
        return out


def pro_line(root: Any, gd: Any, me: int, opp: int, j: int, opp_rows: Sequence[tuple], dataset: str,
             match_id: str, loadout: Sequence[str]) -> dict[str, Any]:
    """The pro in the seat (record slot ``me``) on a clone of ``root`` to his own T(j+1), his placements of towers
    outside ``loadout`` dropped (:class:`_LoadoutFilter`): ``{rows, T, stats, dropped}`` (``rows`` his submissions
    as the Driver logs them)."""
    from bloonsim.league import game as G
    from bloonsim.league import paths
    from bloonsim.league import validity as VV
    from bloonsim.match.runner import PlayerSlot
    from bloonsim.players.pro import load_records

    from ladder_lib.game import Driver

    ds = paths.records_dataset(dataset, match_id)
    rec = load_records(str(ds))[match_id]
    _cfg, seats = VV.record_match_config(rec, gd)
    fx = {"fid": f"{match_id}/{me}#0", "seat": f"{match_id}/{me}", "seed": VV.seat_seed(match_id, me),
          "opp_kind": "pro_recorded", "withhold": True, "seat_row": {**seats[me], "match_id": match_id}}
    player = _LoadoutFilter(G.make_opponent(fx, gd, me, str(ds)), loadout)
    c = root.clone()
    for at, rnd, _s, _q, a in opp_rows:
        if int(rnd) <= int(j) and int(at) >= int(c.tick):
            c.submit(opp, a, at_tick=int(at))
    slots = [PlayerSlot(player, decision_period_ticks=1, reaction_delay_ticks=0) for _ in (0, 1)]
    slots[opp] = PlayerSlot(None, decision_period_ticks=1 << 30, next_decision_tick=1 << 40)  # type: ignore[arg-type]
    bind = getattr(player, "bind_match", None)
    if bind is not None:
        bind(c, me)
    from bloonsim.match.match import match_info

    player.reset(match_info(c.state, gd, me))
    slots[me].next_decision_tick = int(c.tick)
    slots[me].last_observed_tick = int(c.tick)
    log: list[tuple] = []
    drv = Driver(c, slots, me, log, [], None, int(c.tick) + 20000)
    ok = drv.to_round(int(j) + 1)
    return {"rows": log, "T": int(c.tick) - 1 if ok else None, "stats": dict(player.player.stats()),
            "dropped": dict(player.dropped), "rollout": c}


# ------------------------------------------------------------------------------------------------------------------
# the search
# ------------------------------------------------------------------------------------------------------------------
class Search:
    def __init__(self, root: Any, gd: Any, me: int, opp: int, j: int, src: Any, params: Any, near: tuple[float, float],
                 forced: Mapping[str, list], cap_s: float) -> None:
        self.root, self.gd, self.me, self.opp, self.j = root, gd, int(me), int(opp), int(j)
        self.src, self.p, self.near, self.cap_s = src, params, near, float(cap_s)
        self.forced = dict(forced)
        self.children = 0
        self.step_ticks = 0
        self.t_child = 0.0
        self.t_obs = 0.0
        self.t_atoms = 0.0
        self.refused = 0
        self.refused_by: dict[str, int] = {}
        self.merged = 0
        self.pruned = 0
        self.beam_cut = 0
        self.combo_cut = 0
        self.capped = False
        self.slices: list[dict[str, Any]] = []
        self.finished: dict[tuple, Node] = {}
        self.forced_done: dict[str, Node] = {}
        self.t0 = time.perf_counter()

    # ---- helpers ----
    def _observe(self, n: Node) -> None:
        t = time.perf_counter()
        n.obs = n.r.observe(self.me, since_tick=int(n.r.tick))
        o = n.obs
        tiers = {int(t.id): (int(t.p1), int(t.p2)) for t in (o.my_board.towers or ()) if str(t.kind) == "tower"}
        prev = n.tiers
        n.fresh = {i for i, v in tiers.items() if prev is None or prev.get(i) != v}
        n.tiers = tiers
        cash = float(o.me.cash or 0.0)
        sell = sum(float(t.sell_value or 0.0) for t in (o.my_board.towers or ()) if str(t.kind) == "tower")
        n.liquid = cash + sell
        n.farm_rate = self.src.farm_rate(o)
        pay, rounds = self.near
        n.fw = n.liquid + float(o.me.income or 0.0) * pay + n.farm_rate * rounds * float(self.p.FARM_COLLECT)
        self.t_obs += time.perf_counter() - t

    def _collect(self, n: Node) -> None:
        from bloonsim.match.actions import CollectAt

        cols = getattr(n.obs.my_board, "collectables", None) or ()
        clicks: list[tuple[float, float]] = []
        for c in cols:
            if any((c.x - x) ** 2 + (c.y - y) ** 2 <= 40.0 ** 2 for x, y in clicks):
                continue
            clicks.append((float(c.x), float(c.y)))
        for x, y in clicks:
            n.r.submit(self.me, CollectAt(x, y), at_tick=int(n.r.tick))

    def _combos(self, atoms: list, cash: float) -> list[tuple]:
        out: list[tuple] = [(a,) for a in atoms]
        k = int(self.p.ATOMS_PER_SLICE)
        # combinations are of purchases only (a free move is a single atom; the next slice can add it)
        buy = [a for a in atoms if a.kind not in FREE_KINDS] if self.p.FREE_SINGLE else list(atoms)
        if k >= 2:
            for size in range(2, k + 1):
                for combo in itertools.combinations(range(len(buy)), size):
                    cs = [buy[i] for i in combo]
                    if sum(a.cost for a in cs) > cash + 1e-6:
                        continue
                    if not self._compatible(cs):
                        continue
                    out.append(tuple(cs))
                    if len(out) > int(self.p.MAX_COMBOS):
                        self.combo_cut += 1
                        return out[:int(self.p.MAX_COMBOS)]
        return out

    def _compatible(self, cs: Sequence[Any]) -> bool:
        towers: set = set()
        places = []
        sends = 0
        for a in cs:
            if a.kind == "send":
                sends += 1
                if sends > 1:
                    return False
                continue
            if a.kind == "place":
                pa = a.action
                for t, x, y in places:
                    if self.src._overlaps(str(pa.tower), (float(pa.x), float(pa.y)),
                                          [_Fake(t, x, y)]):
                        return False
                places.append((str(pa.tower), float(pa.x), float(pa.y)))
                continue
            tid = getattr(a.action, "tower_id", None)
            if a.kind == "power":
                tid = ("power", a.key)
            if tid is not None:
                if tid in towers:
                    return False
                towers.add(tid)
        return True

    def _step(self, n: Node, end: int, seqs: Sequence[int]) -> bool:
        """Step ``n`` to ``end`` (or its round j+1 start, or its death); False when one of ``seqs`` was refused."""
        from bloonsim.fast.rollout import StopWhen

        lb: list[int | None] = [None, None]
        lb[self.me] = 1
        stop = StopWhen(lives_below=(lb[0], lb[1]), round_reached=self.j + 1)
        r = n.r
        if n.forced is not None:
            rows = n.forced
            while n.fi < len(rows) and int(rows[n.fi][0]) < end:
                at, _rnd, _s, _q, a = rows[n.fi]
                r.submit(self.me, a, at_tick=max(int(at), int(r.tick)))
                n.fi += 1
        nt = max(0, int(end) - int(r.tick))
        if nt:
            self.step_ticks += r.step(nt, stop=stop)
        ok = True
        if seqs:
            want = set(int(s) for s in seqs)
            for seq, acc, why in r.poll_results():
                if int(seq) in want and not acc:
                    ok = False
                    self.refused_by[str(why)] = self.refused_by.get(str(why), 0) + 1
        else:
            r.poll_results()
        if r.stopped == "round" or int(r.round) >= self.j + 1:
            n.done = True
            n.T = int(r.tick) - 1
        elif r.stopped and r.stopped.startswith("lives") or r.lives(self.me) <= 0 or r.over:
            n.done = n.dead = True
            n.T = int(r.tick)
        return ok

    def _finish_forced(self, n: Node) -> None:
        """At a forced line's end: the rest of its logged submissions of rounds <= j are submitted (they land in the
        hold, as in the main run)."""
        rows = n.forced or []
        while n.fi < len(rows):
            at, rnd, _s, _q, a = rows[n.fi]
            if int(rnd) <= self.j:
                n.r.submit(self.me, a, at_tick=max(int(at), int(n.r.tick)))
            n.fi += 1

    # ---- the loop ----
    def run(self) -> None:
        p = self.p
        nodes: list[Node] = []
        free = Node(self.root.clone(), [])
        self._observe(free)
        nodes.append(free)
        for name, rows in self.forced.items():
            fn = Node(self.root.clone(), [], forced=list(rows), name=name)
            self._observe(fn)
            nodes.append(fn)
        slice_ticks = int(p.SLICE_TICKS)
        tick = int(self.root.tick)
        end = (tick // slice_ticks + 1) * slice_ticks
        beam = p.beam(self.j)
        while nodes:
            ts = time.perf_counter()
            over_time = (time.perf_counter() - self.t0) > self.cap_s
            if over_time and not self.capped:
                self.capped = True
            n_children = 0
            live: dict[tuple, Node] = {}

            def take(ch: Node) -> None:
                if ch.forced is not None and ch.done:
                    self._finish_forced(ch)
                self._observe(ch)
                if ch.forced is not None:
                    if ch.done:
                        self.forced_done[ch.name] = ch
                    else:
                        live[("forced", ch.name)] = ch
                    return
                sig = signature(ch, self.me, self.opp, p)
                tgt = self.finished if ch.done else live
                if sig in tgt:
                    self.merged += 1
                    if ch.r.cash(self.me) > tgt[sig].r.cash(self.me):
                        tgt[sig] = ch
                    return
                tgt[sig] = ch

            for n in nodes:
                if not self.capped and (time.perf_counter() - self.t0) > self.cap_s:
                    self.capped = True
                cash = float(n.obs.me.cash or 0.0)
                combos: list[tuple] = []
                if not self.capped:
                    ta = time.perf_counter()
                    ats = self.src.atoms_for(n.obs, n.r, int(n.r.round),
                                             n.fresh if self.p.TARGETING_ON_CHANGE else None)
                    if n.nopow > int(n.r.tick):
                        ats = [a for a in ats if a.kind != "power"]
                    combos = self._combos(ats, cash)
                    self.t_atoms += time.perf_counter() - ta
                if n.forced is None:
                    self._collect(n)
                    base_line = n.line
                else:  # a child of a forced line carries the forced prefix it branched from
                    base_line = [[int(x[0]), f"{n.name}:{_act_str(x[4])}", None] for x in n.forced[:n.fi]
                                 if type(x[4]).__name__ not in ("CollectAt", "HoverCollect")]
                for combo in combos:
                    tc = time.perf_counter()
                    c = n.r.clone()
                    seqs = []
                    t = int(c.tick)
                    for a in combo:
                        gaps = a.gaps or tuple(0 for _ in a.actions)
                        for act, g in zip(a.actions, gaps):
                            seqs.append(int(c.submit(self.me, act, at_tick=t + int(g)).seq))
                    keys = "+".join(a.key for a in combo)
                    cost = sum(a.cost for a in combo)
                    dsp = sum(a.cost for a in combo if a.defence)
                    ch = Node(c, base_line + [[t, keys, round(cost, 1)]], n.defspend + dsp, n.spend + cost)
                    ch.nopow = n.nopow
                    ch.tiers = n.tiers
                    ok = self._step(ch, end, seqs)
                    self.t_child += time.perf_counter() - tc
                    self.children += 1
                    n_children += 1
                    if not ok:
                        self.refused += 1
                        if any(a.kind == "power" for a in combo):  # locked: not offered again for a while
                            n.nopow = int(end) + int(self.p.POWER_RETRY_TICKS)
                        continue
                    take(ch)
                self._step(n, end, ())
                take(n)
                if len(live) > 3 * beam:  # bounded memory: an intermediate cut (counted as a beam cut)
                    cut = self._dominance(list(live.values()))
                    if len(cut) > beam:
                        self.beam_cut += len(cut) - beam
                        cut = self._select(cut, beam)
                    live = {(signature(x, self.me, self.opp, p) if x.forced is None else ("forced", x.name)): x
                            for x in cut}
                if len(self.finished) > 4 * beam:
                    self._cut_finished(beam)
            act = self._dominance(list(live.values()))
            if len(act) > beam:
                self.beam_cut += len(act) - beam
                act = self._select(act, beam)
            self.slices.append({"end": end, "nodes_in": len(nodes), "children": n_children, "live": len(act),
                                "finished": len(self.finished), "wall_s": round(time.perf_counter() - ts, 2)})
            print(f"slice {end}: in {len(nodes)} children {n_children} live {len(act)} finished "
                  f"{len(self.finished)} cut {self.beam_cut} wall {time.perf_counter() - ts:.1f} s total "
                  f"{time.perf_counter() - self.t0:.0f} s", flush=True)
            nodes = act
            end += slice_ticks

    def _cut_finished(self, beam: int) -> None:
        """Bounded memory: the finished nodes off the pre-hold frontier are dropped (counted as a beam cut)."""
        rows = [{"n": n, "lives": _lives(n, self.me), "income": float(n.obs.me.income or 0.0), "farm_rate": n.farm_rate,
                 "liquid": n.liquid, "defspend": n.defspend, "powers": sum(u for _p, u in _powers_left(n.obs))}
                for n in self.finished.values()]
        keep = pareto(rows, PREHOLD_DIMS)
        if len(keep) > 2 * beam:  # a wide frontier: round-robin over lives by FW, as the finals
            keep = _round_robin(keep, 2 * beam)
        self.beam_cut += len(rows) - len(keep)
        self.finished = {signature(x["n"], self.me, self.opp, self.p): x["n"] for x in keep}

    def _dominance(self, nodes: list[Node]) -> list[Node]:
        groups: dict[tuple, list[Node]] = {}
        out = []
        for n in nodes:
            if n.forced is not None:
                out.append(n)
                continue
            r = n.r
            key = (board_of(n.obs), r.queue_len(self.me), r.queue_len(self.opp), r.inflight_sends(self.me),
                   r.inflight_sends(self.opp), _powers_left(n.obs))
            groups.setdefault(key, []).append(n)
        for g in groups.values():
            g.sort(key=lambda n: (-_lives(n, self.me), -float(n.obs.me.cash or 0.0), -float(n.obs.me.income or 0.0)))
            kept: list[Node] = []
            for n in g:
                lv, c, i = _lives(n, self.me), float(n.obs.me.cash or 0.0), float(n.obs.me.income or 0.0)
                if any(_lives(k, self.me) >= lv and float(k.obs.me.cash or 0.0) >= c and
                       float(k.obs.me.income or 0.0) >= i for k in kept):
                    self.pruned += 1
                    continue
                kept.append(n)
            out += kept
        return out

    def _select(self, nodes: list[Node], beam: int) -> list[Node]:
        forced = [n for n in nodes if n.forced is not None]
        rest = [n for n in nodes if n.forced is None]
        room = max(0, beam - len(forced))
        nd = int(room * float(self.p.BEAM_DEFENCE_SHARE))
        ne = int(room * float(self.p.BEAM_ECONOMY_SHARE))
        rest.sort(key=lambda n: (-n.defspend, -n.fw))
        pick = rest[:nd]
        chosen = set(id(n) for n in pick)
        for n in sorted(rest, key=lambda n: -n.fw):
            if len(pick) >= nd + ne:
                break
            if id(n) not in chosen:
                pick.append(n)
                chosen.add(id(n))
        by_lives: dict[int, list[Node]] = {}
        for n in rest:
            if id(n) not in chosen:
                by_lives.setdefault(_lives(n, self.me), []).append(n)
        for v in by_lives.values():
            v.sort(key=lambda n: -n.fw)
        queues = [by_lives[k] for k in sorted(by_lives, reverse=True)]
        i = 0
        while len(pick) < room and any(queues):
            q = queues[i % len(queues)]
            if q:
                pick.append(q.pop(0))
            i += 1
        return forced + pick


def _round_robin(rows: list[dict], k: int) -> list[dict]:
    """At most ``k`` of ``rows`` (dicts with ``lives`` and the node ``n``): round-robin over the distinct lives,
    highest first, best ``FW`` first within one."""
    by: dict[int, list] = {}
    for x in rows:
        by.setdefault(int(x["lives"]), []).append(x)
    for v in by.values():
        v.sort(key=lambda x: -x["n"].fw)
    qs = [by[key] for key in sorted(by, reverse=True)]
    pick: list = []
    i = 0
    while len(pick) < k and any(qs):
        q = qs[i % len(qs)]
        if q:
            pick.append(q.pop(0))
        i += 1
    return pick


class _Fake:
    def __init__(self, t: str, x: float, y: float) -> None:
        self.type_name, self.x, self.y = t, x, y


# ------------------------------------------------------------------------------------------------------------------
# the measure and the frontier
# ------------------------------------------------------------------------------------------------------------------
def pareto(rows: Sequence[dict], dims: Sequence[tuple[str, int]]) -> list[dict]:
    """The rows not dominated on ``dims`` ((key, +1 more is better / -1 less is better))."""
    import numpy as np

    rows = list(rows)
    if not rows:
        return []
    m = np.array([[float(s) * float(r[k]) for k, s in dims] for r in rows], dtype=np.float64)
    out = []
    for i in range(len(rows)):
        ge = np.all(m >= m[i] - 1e-9, axis=1)
        gt = np.any(m > m[i] + 1e-9, axis=1)
        if np.any(ge & gt):
            continue
        out.append(rows[i])
    return out


def score_line(n: Node, *, name: str, me: int, opp: int, j: int, gd: Any, hold_rows: Sequence[tuple],
               T_main: Mapping[int, int], params: Any, ref: Any, ctx: Any, game_base: Mapping[str, Any],
               powers0: int, src: Any = None, main_next: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Snapshot at the node's T(j+1), the frozen hold of round j+1, the §2.2 verdict against P."""
    from ladder_lib.game import snapshot
    from ladder_lib.hold import frozen_hold
    from ladder_lib.table import judge_fixture

    ms = n.r.state
    snap = snapshot(ms, me, gd)
    T = int(n.T if n.T is not None else n.r.tick)
    d = (T - int(T_main.get(j + 1, T))) if params.HOLD_RETIME else 0
    rows = [(max(int(at) + d, int(n.r.tick)), rnd, s, q, a) for at, rnd, s, q, a in hold_rows]
    cap = int(T_main.get(j + 2, T + 1500)) + d + int(params.HOLD_PAD_TICKS)
    hold = frozen_hold(n.r, gd, me, opp, rows, j + 1, j + 1, cap) if not n.dead else \
        {"lost": 0, "dead": True, "lives_before": 0}
    game = dict(game_base)
    snaps = dict(game_base.get("snaps") or {})
    snaps[str(j)] = {"bot": snap}
    game.update({"snaps": snaps, "hold": {str(j): {"h1": hold}}, "round_ticks": {str(j + 1): T},
                 "end": {"bot_dead": bool(n.dead)}, "crash": None})
    # the whole verdict at T(j+2): the bot's own line as it really played round j+1 (the main run); a search line
    # continued by the greedy "cheapest single defence atom that holds round j+1, else nothing" (a lower bound)
    cont = None
    if params.CONTINUE_LINES and not n.dead:
        if main_next is not None:
            cont = dict(main_next)
        elif src is not None:
            cont = continue_line(n, src, me=me, opp=opp, j=j, gd=gd, rows=rows, cap=cap, params=params)
    if cont is not None and cont.get("snap") is not None:
        snaps[str(j + 1)] = {"bot": cont["snap"]}
        game["round_ticks"] = {str(j + 1): T, str(j + 2): cont.get("T")}
        if cont.get("dead"):
            game["end"] = {"bot_dead": True}
    elif cont is not None and cont.get("dead"):
        game["end"] = {"bot_dead": True}
    v = judge_fixture(game, ref, ctx, params, j)
    from ladder_lib.table import judge_whole

    w = judge_whole(game, ref, ctx, params, j) if cont is not None else None
    h3 = (v.get("tests") or {}).get("H3") or {}
    pw_left = sum(int(u) for _p, u in _powers_left(n.obs)) if n.obs is not None else powers0
    out = {"name": name, "line": n.line if n.forced is None else None, "T": T, "lives": int(snap["lives"]),
           "cash": snap["cash"], "income": snap["income"], "farm_rate": float(snap.get("farm_rate") or 0.0),
           "sell_total": snap["sell_total"], "liquid": snap["liquid"], "liquid_clock": h3.get("liquid_B_clock"),
           "towers": snap["towers"], "def_value": snap["def_value"], "hold1_lost": int(hold.get("lost") or 0)
           if not hold.get("dead") else int(hold.get("lives_before") or snap["lives"]), "hold1": hold,
           "fw_near": h3.get("fw_near_B"), "fw_end": h3.get("fw_end_B"), "verdict_failed": v.get("failed"),
           "tests": v.get("tests"), "gaps": v.get("gaps"), "defspend": round(n.defspend, 1),
           "spend": round(n.spend, 1), "powers_used": max(0, powers0 - pw_left), "dead": bool(n.dead)}
    if w is not None:
        WB, WP = w.get("B") or {}, w.get("P") or {}
        out.update({"whole": {"fail": w.get("fail"), "failed": w.get("failed"), "cls": w.get("cls"),
                              "why": w.get("why"), "lives": WB.get("lives"), "W_near": WB.get("W_near"),
                              "W_end": WB.get("W_end"), "fw_near": WB.get("fw_near"), "fw_end": WB.get("fw_end"),
                              "liquid": WB.get("liquid"), "T": WB.get("T"), "towers": WB.get("towers"),
                              "P_lives": WP.get("lives"), "P_W_near": WP.get("W_near"), "P_W_end": WP.get("W_end"),
                              "P_fw_near": WP.get("fw_near"), "gap": w.get("gap"),
                              # [P_SOURCE] where P came from and both sources' P (record / run P)
                              "p_source": w.get("p_source"), "p_mode": w.get("p_mode"),
                              "p_simulated": w.get("p_simulated"), "P_record": w.get("P_record"),
                              "P_sim": w.get("P_sim"), "P_diff": w.get("P_diff")},
                    "continuation": {k: v for k, v in (cont or {}).items() if k != "snap"}})
        out["W_near"], out["W_end"] = WB.get("W_near"), WB.get("W_end")
        out["whole_lives"] = WB.get("lives")
        out["beats_P_whole"] = bool(WB and WP and WB.get("W_near") is not None and WP.get("W_near") is not None
                                    and float(WB["W_near"]) >= float(WP["W_near"])
                                    and float(WB["W_end"]) >= float(WP["W_end"]))
    return out


def continue_line(n: Node, src: Any, *, me: int, opp: int, j: int, gd: Any, rows: Sequence[tuple], cap: int,
                  params: Any) -> dict[str, Any]:
    """Continue a finished line (at its own T(j+1)) through round j+1: the opponent's round-(j+1) submissions
    ``rows`` (already moved to the line's clock), our bananas collected every ``SLICE_TICKS``, and the cheapest
    single defence atom (place / upgrade of a defence tower) bought at T(j+1) after which no life is lost before
    round j+2 starts; none: nothing bought. A greedy lower bound on what the line can reach at T(j+2) (no later
    purchase, no sale, no send). ``{choice, cost, lost, tried, snap, T, dead}``."""
    from bloonsim.fast.rollout import StopWhen
    from bloonsim.match.actions import CollectAt

    from ladder_lib.game import snapshot

    base = n.r
    lb: list[int | None] = [None, None]
    lb[me] = 1
    stop = StopWhen(lives_below=(lb[0], lb[1]), round_reached=int(j) + 2)

    def run(atom: Any) -> tuple[Any, int | None]:
        c = base.clone()
        for at, _rnd, _s, _q, a in rows:
            c.submit(opp, a, at_tick=max(int(at), int(c.tick)))
        seq = None
        if atom is not None:
            seq = int(c.submit(me, atom.action, at_tick=int(c.tick)).seq)
        c.poll_results()
        lives0 = int(c.lives(me))
        refused = False
        while int(c.round) < int(j) + 2 and int(c.tick) < int(cap) and c.lives(me) > 0 and not c.over:
            o = c.observe(me, since_tick=int(c.tick))
            clicks: list[tuple[float, float]] = []
            for col in getattr(o.my_board, "collectables", None) or ():
                if not any((col.x - x) ** 2 + (col.y - y) ** 2 <= 1600.0 for x, y in clicks):
                    clicks.append((float(col.x), float(col.y)))
            for x, y in clicks:
                c.submit(me, CollectAt(x, y), at_tick=int(c.tick))
            c.step(max(1, min(int(params.SLICE_TICKS), int(cap) - int(c.tick))), stop=stop)
            if seq is not None:
                for s_, acc, _w in c.poll_results():
                    if int(s_) == seq and not acc:
                        refused = True
            else:
                c.poll_results()
        if refused:
            return None, None
        return c, max(0, lives0 - max(0, int(c.lives(me))))

    tried = 0
    best = None
    c0, lost0 = run(None)
    if lost0 == 0:
        best = (None, c0, 0)
    else:
        obs = base.observe(me, since_tick=int(base.tick))
        cands = [a for a in src.atoms_for(obs, base, int(j) + 1, set())
                 if a.kind in ("place", "upgrade") and a.defence]
        cands.sort(key=lambda a: (a.cost, a.key))
        for a in cands:
            tried += 1
            c, lost = run(a)
            if c is None:
                continue
            if lost == 0:
                best = (a, c, 0)
                break
        if best is None:
            best = (None, c0, lost0)
    a, c, lost = best
    dead = bool(c.lives(me) <= 0)
    snap = None if dead else snapshot(c.state, me, gd)
    T = int(c.tick) - 1 if int(c.round) >= int(j) + 2 else int(c.tick)
    return {"choice": None if a is None else a.key, "cost": 0.0 if a is None else float(a.cost), "lost": lost,
            "lost_nothing": lost0, "tried": tried, "snap": snap, "T": T, "dead": dead,
            "reached": bool(int(c.round) >= int(j) + 2)}


def _p_row(v: Mapping[str, Any]) -> dict[str, Any] | None:
    """P's quantities from a verdict (``table.judge_fixture``)."""
    P = v.get("P") or {}
    h3 = (v.get("tests") or {}).get("H3") or {}
    if not P:
        return None
    hp = ((v.get("tests") or {}).get("H2") or {}).get("hold_P") or {}
    return {"name": f"P ({v.get('p_source')})", "T": P.get("T"), "lives": P.get("lives"), "cash": P.get("cash"),
            "income": P.get("income"), "farm_rate": float(P.get("farm_rate") or 0.0),
            "sell_total": P.get("sell_total"), "liquid": P.get("liquid"), "liquid_clock": P.get("liquid"),
            "towers": P.get("towers"), "def_value": P.get("def_value"),
            "hold1_lost": None if not hp else (int(hp.get("lost") or 0) if not hp.get("dead")
                                               else int(hp.get("lives_before") or 0)),
            "hold1": hp or None, "fw_near": h3.get("fw_near_P"), "fw_end": h3.get("fw_end_P"),
            "powers_used": None}


def dominates(a: Mapping[str, Any], P: Mapping[str, Any], keys: Sequence[str]) -> bool:
    """``a`` at least P on lives and hold (fewer lost) and on every key, better on one."""
    if P.get("lives") is None or P.get("hold1_lost") is None:
        return False
    cmp = [(float(a["lives"]), float(P["lives"])), (-float(a["hold1_lost"]), -float(P["hold1_lost"]))]
    for k in keys:
        if a.get(k) is None or P.get(k) is None:
            return False
        cmp.append((float(a[k]), float(P[k])))
    return all(x >= y - 1e-9 for x, y in cmp) and any(x > y + 1e-9 for x, y in cmp)


# ------------------------------------------------------------------------------------------------------------------
# one search
# ------------------------------------------------------------------------------------------------------------------
def search_round(fixture: Mapping[str, Any], version: Mapping[str, Any], j: int, loadout: str, params: Any,
                 out_dir: Path, tier: str = LADDER_TIER, cap_s: float | None = None) -> dict[str, Any]:
    """The whole search of one fixture and round (module docstring); the result dict is also written."""
    from ladder_lib.atoms import AtomSource
    from ladder_lib.game import safe
    from ladder_lib.ref import load_ref
    from ladder_lib.table import Context, judge_fixture

    t0 = time.perf_counter()
    j = int(j)
    fid = str(fixture["fid"])
    sf = safe(fid)
    sdir = Path(out_dir) / "search"
    res: dict[str, Any] = {"schema": SCHEMA, "fid": fid, "version": version.get("id"), "round": j,
                           "loadout": loadout, "tier": tier, "params": params.to_dict()}
    main = replay_main(fixture, version, tier, loadout, j, sdir / f"{sf}_r{j}_main.jsonl.gz")
    gs = main["gs"]
    gd, me, opp = gs.gd, int(gs.b), int(gs.p)
    mid = str(fixture["seat_row"]["match_id"])
    T_main = main["round_ticks"]
    res.update({"map": gs.game["map"], "bot_slot": me, "bot_towers": gs.game["bot_towers"],
                "opp_towers": gs.game["opp_towers"], "loadout_note": gs.loadout_note,
                "main": {"round_ticks": T_main, "digest": main["digest"], "wall_s": main["wall_s"],
                         "forks": main["forks"], "snaps": main["snaps"], "tier": tier}})
    lg = Path(out_dir) / f"{sf}.ladder.json"
    if lg.is_file():
        try:
            g0 = json.loads(lg.read_text(encoding="utf-8"))
            res["main"]["ladder_json_digest_equal"] = (g0.get("digest") == main["digest"]) if \
                int(g0.get("k") or 0) == j and int(g0.get("hold_rounds") or 1) == 1 else None
            res["main"]["ladder_json_bot_snap"] = ((g0.get("snaps") or {}).get(str(j)) or {}).get("bot")
            res["main"]["ladder_json_tier"] = g0.get("tier")
            if g0.get("tier") != tier:
                print(f"search {fid} r{j}: the stored ladder game was played at tier {g0.get('tier')}, this search "
                      f"replays at tier {tier}", flush=True)
        except (OSError, ValueError):
            pass
    root = main["root"]
    opp_rows = [x for x in main["pro_rows"] if int(x[2]) == opp]
    for at, rnd, _s, _q, a in opp_rows:
        if int(rnd) <= j and int(at) >= int(root.tick):
            root.submit(opp, a, at_tick=int(at))
    hold_rows = [x for x in opp_rows if int(x[1]) == j + 1]
    bot_rows = [x for x in main["bot_rows"] if int(x[1]) <= j]
    # the pro in the seat on the root
    pl = pro_line(root, gd, me, opp, j, [], gs.dataset, mid,  # the root already holds his rows
                  tuple(gs.cfg.loadouts[me].towers))
    pro_rows = [x for x in pl["rows"] if int(x[1]) <= j]
    res["pro_line_stats"] = {k: v for k, v in pl["stats"].items() if k != "react"}
    res["pro_line_dropped"] = pl["dropped"]
    res["pro_line_T"] = pl["T"]
    # context for the measure
    from ladder_lib.ref import pool_refs

    refs = pool_refs()  # the pool's records only (B6: not every file in ladder/_ref)
    ref = refs.get(mid) or load_ref(mid)
    ctx = Context(refs)
    near = ctx.near(j, params.NEAR_ROUNDS, gd)
    st = root.state
    src = AtomSource.build(st, me, gd, tuple(gs.cfg.loadouts[me].towers), j, params,
                           [x[4] for x in pro_rows if type(x[4]).__name__ == "PlaceTower"])
    res["spots"] = src.spot_table()
    res["atom_notes"] = src.notes
    powers0 = sum(int(getattr(tr, "max_uses", 0)) - int(getattr(tr, "uses", 0))
                  for tr in getattr(st.players[me], "powers", ()) or ())
    cap = float(params.SEARCH_CAP_S if cap_s is None else cap_s) - (time.perf_counter() - t0) - 90.0
    s = Search(root, gd, me, opp, j, src, params, near, {"bot": bot_rows, "pro": pro_rows}, max(60.0, cap))
    s.run()
    # finals
    game_base = {"fid": fid, "seat": fixture.get("seat") or fixture["seat_row"].get("seat"), "map": gs.game["map"],
                 "bot_slot": me, "start": gs.start, "bot_towers": gs.game["bot_towers"],
                 "opp_towers": gs.game["opp_towers"],
                 "snaps": {k: v for k, v in main["snaps"].items() if int(k) < j}}
    fin = list(s.finished.values())
    pre = []
    for n in fin:
        pre.append({"n": n, "lives": _lives(n, me), "income": float(n.obs.me.income or 0.0),
                    "farm_rate": n.farm_rate, "liquid": n.liquid, "defspend": n.defspend,
                    "powers": sum(u for _p, u in _powers_left(n.obs))})
    front = pareto(pre, PREHOLD_DIMS)
    res["finished"] = len(fin)
    res["prehold_frontier"] = len(front)
    if len(front) > int(params.FINALS):
        front = _round_robin(front, int(params.FINALS))
    tf = time.perf_counter()
    lines = []
    kw = dict(me=me, opp=opp, j=j, gd=gd, hold_rows=hold_rows, T_main=T_main, params=params, ref=ref, ctx=ctx,
              game_base=game_base, powers0=powers0, src=src)
    for x in front:
        lines.append(score_line(x["n"], name="search", **kw))
    forced_scored = {}
    nxt = (main["snaps"].get(str(j + 1)) or {}).get("bot")
    main_next = None if nxt is None else {"snap": nxt, "T": T_main.get(j + 2), "choice": "the bot's own round",
                                          "dead": False}
    for name, n in s.forced_done.items():
        forced_scored[name] = score_line(n, name=f"forced:{name}", **kw,
                                         main_next=main_next if name == "bot" else None)
        forced_scored[name]["line"] = [[int(r_[0]), _act_str(r_[4])] for r_ in (bot_rows if name == "bot" else pro_rows)
                                       if type(r_[4]).__name__ not in ("CollectAt", "HoverCollect")]
    res["finals_wall_s"] = round(time.perf_counter() - tf, 2)
    # P
    vP = None
    if lines or forced_scored:
        anyline = next(iter(forced_scored.values()), None) or lines[0]
        g = dict(game_base)
        g.update({"snaps": {**game_base["snaps"], str(j): {"bot": _snap_of(anyline)}},
                  "hold": {str(j): {"h1": anyline["hold1"]}}, "round_ticks": {str(j + 1): anyline["T"]},
                  "end": {}, "crash": None})
        vP = judge_fixture(g, ref, ctx, params, j)
    P = _p_row(vP) if vP else None
    allx = lines + list(forced_scored.values())
    dims = [("lives", 1), ("hold1_lost", -1), ("income", 1), ("farm_rate", 1), ("liquid_clock", 1)]
    if params.POWERS_IN_FRONTIER:
        dims.append(("powers_used", -1))
    for x in allx:
        if x.get("liquid_clock") is None:
            x["liquid_clock"] = x["liquid"]
    frontier = pareto(allx, dims)
    start_lives = int(gs.start["lives"][me]) if j <= 1 else int((main["snaps"].get(str(j - 1)) or {})
                                                                   .get("bot", {}).get("lives", 0))
    full = [x for x in allx if int(x["lives"]) >= start_lives]
    best_full = max(full, key=lambda x: float(x["fw_near"] or -1e18), default=None)
    best_any = max(allx, key=lambda x: float(x["fw_near"] or -1e18), default=None)
    dom_c = [x for x in allx if P and dominates(x, P, ("income", "farm_rate", "liquid_clock"))]
    dom_fw = [x for x in allx if P and dominates(x, P, ("fw_near", "fw_end"))]
    at_least_pro = [x for x in allx if P and P.get("lives") is not None and int(x["lives"]) >= int(P["lives"])
                    and P.get("hold1_lost") is not None and int(x["hold1_lost"]) <= int(P["hold1_lost"])
                    and not (x.get("verdict_failed") or [])]
    priced = None
    if params.LIFE_PRICE is not None:
        priced = max(allx, key=lambda x: float(x["fw_near"] or 0.0) - float(params.LIFE_PRICE) *
                     (start_lives - int(x["lives"]) + int(x["hold1_lost"])), default=None)
    withw = [x for x in allx if x.get("whole")]
    best_whole = max(withw, key=lambda x: float(x["whole"].get("W_near") or -1e18), default=None)
    wp = next((x["whole"] for x in withw if x["whole"].get("P_W_near") is not None), None)
    res.update({
        "whole_P": None if wp is None else {"lives": wp.get("P_lives"), "W_near": wp.get("P_W_near"),
                                            "W_end": wp.get("P_W_end"), "fw_near": wp.get("P_fw_near")},
        "best_whole": best_whole, "beats_P_whole": [_brief(x) for x in withw if x.get("beats_P_whole")],
        "passes_whole": len([x for x in withw if x["whole"].get("fail") is False]),
        "bot": forced_scored.get("bot"), "pro_forced": forced_scored.get("pro"), "P": P,
        "best_at_start_lives": best_full, "best_economy": best_any,
        "best_economy_lives_paid": None if best_any is None else start_lives - int(best_any["lives"]),
        "dominates_P_components": [_brief(x) for x in dom_c], "dominates_P_fw": [_brief(x) for x in dom_fw],
        "passes_H1_H3_vs_P": len(at_least_pro), "best_passing": max(at_least_pro, key=lambda x: float(
            x["fw_near"] or -1e18), default=None),
        "best_priced": priced, "frontier": frontier, "frontier_size": len(frontier), "finals_scored": len(lines),
        "start_lives": start_lives,
        "counts": {"children": s.children, "step_ticks": s.step_ticks, "refused": s.refused,
                   "refused_by": s.refused_by, "merged": s.merged,
                   "pruned": s.pruned, "beam_cut": s.beam_cut, "combo_cut": s.combo_cut, "capped": s.capped,
                   "slices": len(s.slices), "price_exports": src.exports},
        "exhaustive": not (s.beam_cut or s.combo_cut or s.capped),
        "ms_per_child": round(1000.0 * s.t_child / max(1, s.children), 3),
        "ms_per_child_60": round(1000.0 * s.t_child / max(1, s.step_ticks) * 60.0, 3),
        "time": {"children_s": round(s.t_child, 1), "observe_s": round(s.t_obs, 1), "atoms_s": round(s.t_atoms, 1),
                 "search_s": round(time.perf_counter() - s.t0, 1)},
        "slices": s.slices, "wall_s": round(time.perf_counter() - t0, 1)})
    sdir.mkdir(parents=True, exist_ok=True)
    from ladder_lib.game import write_json

    write_json(sdir / f"{sf}_r{j}.json", res)
    return res


def _act_str(a: Any) -> str:
    n = type(a).__name__
    if n == "PlaceTower":
        return f"place {a.tower} @{float(a.x):.0f},{float(a.y):.0f}"
    if n == "UpgradeTower":
        return f"up #{a.tower_id} path {a.path}"
    if n == "SellTower":
        return f"sell #{a.tower_id}"
    if n == "SendBloons":
        return f"send {a.bloonset}"
    if n == "ActivatePower":
        return f"power {a.power}"
    return n


def _snap_of(x: Mapping[str, Any]) -> dict[str, Any]:
    return {"tick": x["T"] + 1, "lives": x["lives"], "cash": x["cash"], "income": x["income"],
            "farm_rate": x["farm_rate"], "liquid": x["liquid"], "sell_total": x["sell_total"],
            "towers": x["towers"], "def_value": x["def_value"]}


def _brief(x: Mapping[str, Any]) -> dict[str, Any]:
    return {k: x.get(k) for k in ("name", "lives", "hold1_lost", "income", "farm_rate", "liquid", "liquid_clock",
                                  "fw_near", "fw_end", "towers", "line", "whole", "continuation")}


# ------------------------------------------------------------------------------------------------------------------
# command lines
# ------------------------------------------------------------------------------------------------------------------
def main_search_one(argv: Sequence[str] | None = None) -> int:
    """``ladder.py search-one``: one search, written to ``search/<fid>_r<j>.json``."""
    from bloonsim.league import game as G

    from bloonsim.league.bots import TIERS

    from ladder_lib.game import _fixture
    from ladder_lib.params import LadderParams, out_dir

    ap = argparse.ArgumentParser(prog="tools/ladder.py search-one", description="The per-round search, one fixture.")
    ap.add_argument("--fid", required=True)
    ap.add_argument("--version", required=True)
    ap.add_argument("--round", type=int, required=True, dest="j")
    ap.add_argument("--loadout", default="own", choices=("own", "pro"))
    ap.add_argument("--tier", default=LADDER_TIER, choices=sorted(TIERS))
    ap.add_argument("--cap-s", type=float, default=None, help="wall cap of the search (default SEARCH_CAP_S)")
    ap.add_argument("--beam", type=int, default=None, help="override BEAM for this round")
    ap.add_argument("--allow-hash-seed", action="store_true")
    a = ap.parse_args(list(argv) if argv is not None else None)
    hs = G.hash_seed_problem()
    if hs is not None and not a.allow_hash_seed:
        print(f"search-one {a.fid}: refused: {hs}", file=sys.stderr)
        return 2
    import dataclasses

    params = LadderParams()
    if a.beam is not None:
        params = dataclasses.replace(params, BEAM_EARLY=int(a.beam), BEAM_LATE=int(a.beam))
    version = G.resolve_version(a.version)
    fx = _fixture(a.fid)
    od = out_dir(str(version.get("id")), a.loadout, a.j)
    res = search_round(fx, version, a.j, a.loadout, params, od, a.tier, a.cap_s)
    print(summary(res))
    return 0


def summary(res: Mapping[str, Any]) -> str:
    def row(x: Mapping[str, Any] | None, label: str) -> str:
        if not x:
            return f"  {label}: -"
        return (f"  {label}: lives {x.get('lives')} hold1 lost {x.get('hold1_lost')} cash {x.get('cash')} income "
                f"{x.get('income')} farm_rate {x.get('farm_rate')} sell {x.get('sell_total')} liquid "
                f"{x.get('liquid')} FW near {x.get('fw_near')} end {x.get('fw_end')} towers {x.get('towers')}")

    c = res.get("counts") or {}
    return "\n".join([
        f"search {res.get('fid')} r{res.get('round')} {res.get('loadout')}: exhaustive {res.get('exhaustive')} "
        f"children {c.get('children')} finished {res.get('finished')} frontier {res.get('frontier_size')} "
        f"ms/child {res.get('ms_per_child')} wall {res.get('wall_s')} s",
        row(res.get("bot"), "bot"), row(res.get("pro_forced"), "pro forced"), row(res.get("P"), "P (ref)"),
        row(res.get("best_at_start_lives"), "best at start lives"), row(res.get("best_economy"), "best economy"),
        f"  dominates P (components): {len(res.get('dominates_P_components') or [])}; (FW): "
        f"{len(res.get('dominates_P_fw') or [])}; lines passing H1-H3 vs P: {res.get('passes_H1_H3_vs_P')}",
        f"  whole at T(j+2): P {res.get('whole_P')}; best W near "
        f"{((res.get('best_whole') or {}).get('whole') or {}).get('W_near')}; passing {res.get('passes_whole')}; "
        f"beating P {len(res.get('beats_P_whole') or [])}"])


def report_lines(res: Mapping[str, Any], frontier: bool = True) -> list[str]:
    """A readable report of a search file: the named lines with their actions, then the frontier."""
    def acts(x: Mapping[str, Any]) -> str:
        ln = x.get("line") or []
        return "; ".join(f"{a[0]} {a[1]}" + (f" ${a[2]:.0f}" if len(a) > 2 and a[2] else "") for a in ln) or "-"

    def one(label: str, x: Mapping[str, Any] | None) -> list[str]:
        if not x:
            return [f"{label}: -"]
        w = x.get("whole") or {}
        cn = x.get("continuation") or {}
        out_ = [f"{label}: lives {x.get('lives')} | cash {x.get('cash')} | income {x.get('income')} | farm_rate "
                f"{x.get('farm_rate')} | sell {x.get('sell_total')} | liquid {x.get('liquid')} (clock "
                f"{x.get('liquid_clock')}) | hold1 lost {x.get('hold1_lost')} | FW near {x.get('fw_near')} end "
                f"{x.get('fw_end')} | T {x.get('T')} | powers used {x.get('powers_used')} | split failed "
                f"{x.get('verdict_failed')} | towers {x.get('towers')}", f"    actions: {acts(x)}"]
        if w:
            out_.append(f"    whole at T(j+2): {'FAIL ' + ','.join(w.get('failed') or []) if w.get('fail') else 'pass'}"
                        f" ({w.get('cls')}); lives {w.get('lives')} vs P {w.get('P_lives')}; W near {w.get('W_near')} "
                        f"vs {w.get('P_W_near')}, end {w.get('W_end')} vs {w.get('P_W_end')}; liquid {w.get('liquid')}; "
                        f"towers {w.get('towers')}; continuation {cn.get('choice')} ${cn.get('cost')} lost "
                        f"{cn.get('lost')} (nothing would lose {cn.get('lost_nothing')}, tried {cn.get('tried')})")
        return out_

    c = res.get("counts") or {}
    out = [summary(res).splitlines()[0],
           f"counts {json.dumps(c, sort_keys=True)}; time {json.dumps(res.get('time'), sort_keys=True)}; "
           f"ms/child {res.get('ms_per_child')} (per 60 ticks {res.get('ms_per_child_60')})"]
    out += one("bot", res.get("bot")) + one("pro forced", res.get("pro_forced")) + one("P (run P)", res.get("P"))
    out += one("best at start lives", res.get("best_at_start_lives"))
    out += one(f"best economy (paid {res.get('best_economy_lives_paid')} lives)", res.get("best_economy"))
    out += one("best passing H1-H3 vs P", res.get("best_passing"))
    out.append(f"dominates P: components {len(res.get('dominates_P_components') or [])}, FW "
               f"{len(res.get('dominates_P_fw') or [])}")
    out.append(f"whole verdict at T(j+2): P {res.get('whole_P')}; lines passing {res.get('passes_whole')}; lines "
               f"beating P on W (near and end) {len(res.get('beats_P_whole') or [])}")
    out += one("best on the whole verdict (W near)", res.get("best_whole"))
    if frontier:
        for i, x in enumerate(res.get("frontier") or []):
            out += one(f"frontier {i} ({x.get('name')})", x)
    return out


def main_search_show(argv: Sequence[str] | None = None) -> int:
    """``ladder.py search-show --version V --round J --fid F [--loadout own]``: print a search file."""
    from ladder_lib.game import safe
    from ladder_lib.params import out_dir

    ap = argparse.ArgumentParser(prog="tools/ladder.py search-show", description="Print a search result.")
    ap.add_argument("--version", required=True)
    ap.add_argument("--round", type=int, required=True, dest="j")
    ap.add_argument("--fid", required=True)
    ap.add_argument("--loadout", default="own", choices=("own", "pro"))
    a = ap.parse_args(list(argv) if argv is not None else None)
    f = out_dir(a.version, a.loadout, a.j) / "search" / f"{safe(a.fid)}_r{a.j}.json"
    print("\n".join(report_lines(json.loads(f.read_text(encoding="utf-8")))))
    return 0


def main_search(argv: Sequence[str] | None = None) -> int:
    """``ladder.py search``: :func:`main_search_one` for the given fixtures in child processes
    (``version.game_cmd`` with the version's pinned worktree as the root and this ``tools/ladder.py``)."""
    from bloonsim.league import game as G
    from bloonsim.league import version as V
    from bloonsim.league.bots import TIERS
    from bloonsim.league.takeover import run_procs

    from ladder_lib.game import safe, script_path
    from ladder_lib.params import out_dir

    ap = argparse.ArgumentParser(prog="tools/ladder.py search", description="The per-round search (children).")
    ap.add_argument("--version", required=True)
    ap.add_argument("--round", type=int, required=True, dest="j")
    ap.add_argument("--fids", nargs="+", required=True)
    ap.add_argument("--loadout", default="own", choices=("own", "pro"))
    ap.add_argument("--tier", default=LADDER_TIER, choices=sorted(TIERS),
                    help="the budget tier of the replayed bot game (default the ladder's, params.LADDER_TIER)")
    ap.add_argument("--procs", type=int, default=1)
    ap.add_argument("--cap-s", type=float, default=1200.0, help="wall cap per search (the child stops itself)")
    ap.add_argument("--beam", type=int, default=None)
    # round 5 item 5: main's build by default (this checkout's root); "pinned" = the version's own worktree
    ap.add_argument("--engine", default="here", choices=("here", "pinned"))
    a = ap.parse_args(list(argv) if argv is not None else None)
    version = G.resolve_version(a.version)
    vid = str(version.get("id"))
    if a.engine == "here":
        root = Path(__file__).resolve().parents[2]
    else:
        root = Path(str(version.get("worktree"))) if a.version == "worktree" else V.pinned_path(vid)
    od = out_dir(vid, a.loadout, a.j)
    jobs = []
    for fid in a.fids:
        cmd = V.game_cmd(root, str(script_path()), "search-one", "--fid", fid, "--version", a.version, "--round",
                         str(a.j), "--loadout", a.loadout, "--tier", a.tier, "--cap-s", str(a.cap_s),
                         *(["--beam", str(a.beam)] if a.beam is not None else []))
        jobs.append((fid, cmd, od / "search" / "_proc" / f"{safe(fid)}_r{a.j}.log"))
    print(f"search {vid} r{a.j} {a.loadout} {a.tier}: {len(jobs)} fixtures, {a.procs} at a time, root {root}", flush=True)
    t0 = time.perf_counter()

    def done(fid: str, rc: Any, log: Path) -> None:
        f = od / "search" / f"{safe(fid)}_r{a.j}.json"
        try:
            print(f"{fid}: rc {rc}\n" + summary(json.loads(f.read_text(encoding="utf-8"))), flush=True)
        except (OSError, ValueError):
            print(f"{fid}: rc {rc} (no search file; log {log})", flush=True)

    run_procs(jobs, a.procs, a.cap_s + 300.0, done)
    print(f"search: wall {time.perf_counter() - t0:.0f} s -> {od / 'search'}")
    return 0


__all__ = ["Node", "Search", "main_search", "main_search_one", "pareto", "pro_line", "replay_main", "search_round",
           "signature"]
