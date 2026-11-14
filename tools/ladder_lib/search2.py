"""Search v2, the event-driven core (``docs/league/SEARCH_V2.md`` §3, §4, §6.2 D0 / D1; brief S1).

    tools/ladder.py search2 --version V --round J --fids F [F ...] [--engine pinned|here] [--v1] [--set NAME=V ...]
                            [--tag T] [--cap-s 1200]     (the parent: one child process per fixture, one at a time)
    tools/ladder.py search2-one --fid F --version V --round J [--loadout own|pro] [--cap-s N] [--set NAME=V ...]
                            [--tag T] [--v1] [--beam N]  (the child; needs PYTHONHASHSEED=0, as search-one)
    tools/ladder.py search2-show --version V --round J --fid F [--tag T] [--v1]

The root, the forced lines, the frozen hold and the measure are v1's (:mod:`ladder_lib.search`, imported). What is
new is the search between root and T(j+1):

* **Decision points** (§3.2): a node is stepped in chunks (to the next income payout, at most ``POLL_TICKS`` apart
  when a farm stands or a collectable is on the field, ``LAND_TICKS`` right after a purchase); after each chunk it
  is observed, its bananas are collected (v1's ``_collect``), and it stops at the first of (c) its awake affordable
  items hold a key not in ``seen`` (the keys still affordable after its last decision), (r) / (e) round j+1 started
  (the window is round j only in S1), or it died. Rules (s) and (w) are parameters, off (S3).
* **Sets** (§4.2): a decision is a canonical subset of the awake affordable items, within cash, compatible, at most
  ``MAX_SET`` (a bigger one that fits is counted in ``set_cut``); children in order of descending cost, the empty
  set last; depth-first.
* **Sleep** (§3.3, ``SLEEP``): an item declined while it still fitted the leftover goes to sleep at its price; a
  later purchase whose leftover is below that price wakes it; a sell wakes everything; a key that disappears is
  dropped. Kinds in ``SLEEP_EXEMPT_KINDS`` (and a kind with an ``M1_CHECK`` violation, from then on) never sleep.
* **Transposition** (§4.3, §6.2): D0 on ``Rollout.state_hash()``; with ``TT_CANONICAL`` the canonical group key
  (tick, board by spots with targeting, both queues and in-flight sends, the bloon field hash, collectables, powers
  left) and D1 inside a group (an arrival is dropped when a stored node has lives, cash and income no lower). The
  sleep set is respected: an arrival is dropped only against a stored node whose sleep set is a subset of its own
  (doubt 10 of the document: the exact form; no intersection, no re-expansion).
* **Checks** (§11): ``M1_CHECK`` (a sampled sleep: the item bought at the decline tick vs at the next income
  payout, both then run to the window end with no further purchase, compared on (lives, FW near, FW end) with the
  liquid moved to the main run's T(j+1) by income); ``TT_CHECK`` (a sampled merge, exact or canonical: both nodes
  run to the window end with no further purchase; (lives, cash) must be equal). A canonical violation switches
  ``TT_CANONICAL`` off for the rest of the search; an M1 violation exempts the item's kind from sleep.

Output: ``<ladder>/<version>/<loadout>/r<j>/search2/<fid>_r<j>[.<tag>].json`` (schema ``ladder-search/2-s1``), with
v1's named lines (``bot``, ``pro_forced``, ``P``, ``best_at_start_lives``, ``best_economy``, ``frontier``) and
``counts``, ``checks``, ``approximations``, ``exhaustive`` = no ``set_cut``, no wall cap, no node cap.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
import zlib
from pathlib import Path
from typing import Any, Mapping, Sequence

from ladder_lib.params import LADDER_TIER

SCHEMA = "ladder-search/2-s1"
PREHOLD_DIMS = (("lives", 1), ("income", 1), ("farm_rate", 1), ("liquid", 1), ("defspend", 1), ("powers", 1))


# ------------------------------------------------------------------------------------------------------------------
# nodes
# ------------------------------------------------------------------------------------------------------------------
class Node:
    """A decision-point node (brief S1 item 2). ``forced`` is None for a searched line (v1's ``score_line`` reads
    ``r obs line forced T dead defspend spend``)."""

    __slots__ = ("r", "obs", "line", "seen", "sleep", "spend", "defspend", "done", "dead", "T", "forced", "name",
                 "offer", "n_dp", "pending", "liquid", "farm_rate", "fw", "hist", "eco", "merged_leaf",
                 "powers_used", "liquid_c", "tgt", "tgt_done", "at_wave", "waves", "busy", "path_ub", "eco_seen",
                 "fsig", "at_field", "life_drops", "rv", "tr")

    def __init__(self, r: Any, line: list, seen: frozenset = frozenset(), sleep: dict | None = None,
                 spend: float = 0.0, defspend: float = 0.0, n_dp: int = 0, hist: dict | None = None,
                 eco: Any = None) -> None:
        self.r, self.line, self.seen = r, line, seen
        self.sleep: dict[str, float] = dict(sleep or {})
        #: A1: per spot (type, spot id), the purchases that landed there as (decision tick, what) in order
        self.hist: dict[tuple, tuple] = dict(hist or {})
        #: S3: the eco mode (None: off)
        self.eco = eco
        self.merged_leaf = False
        self.powers_used = 0
        self.liquid_c = 0.0
        #: S3: the targeting chosen at placement per spot, the spots it was set on, wave ticks still ahead
        self.tgt: dict[tuple, str] = {}
        self.tgt_done: frozenset = frozenset()
        self.at_wave = False
        self.waves: list[int] = []
        self.busy = False
        #: S4: the bounds of the decision points on the line (BOUND_CHECK)
        self.path_ub: list = []
        #: S3: the eco mode keys offered on the line so far (an eco item is a decision only when new here)
        self.eco_seen: frozenset = frozenset()
        #: the field points: the bloon classes on our field at the last poll, whether this poll is one
        self.fsig: frozenset = frozenset()
        self.at_field = False
        self.life_drops: list = []
        #: round 6: the vector over the seeds (None: not evaluated)
        self.rv: Any = None
        #: round 7 item 1: the number of the traced line's purchases this node's line has made (None: off the line)
        self.tr: int | None = None
        self.spend, self.defspend, self.n_dp = spend, defspend, n_dp
        self.obs: Any = None
        self.done = self.dead = False
        self.T: int | None = None
        self.forced: Any = None
        self.name: str | None = None
        self.offer: list = []
        self.pending: set[int] = set()
        self.liquid = self.farm_rate = self.fw = 0.0


class _Frame:
    __slots__ = ("node", "subsets", "i")

    def __init__(self, node: Node, subsets: list) -> None:
        self.node, self.subsets, self.i = node, subsets, 0


def _sample(share: float, *parts: Any) -> bool:
    """A deterministic sample of ``share`` (crc32 of the parts; independent of the hash seed)."""
    if share <= 0.0:
        return False
    if share >= 1.0:
        return True
    h = zlib.crc32("|".join(str(p) for p in parts).encode("utf-8")) & 0xFFFFFFFF
    return (h % 100000) < int(round(share * 100000))


def _powers_left(obs: Any) -> tuple:
    return tuple(sorted((str(p.power), int(p.uses_left)) for p in (getattr(obs.me, "powers", None) or ())))


def _towers(obs: Any) -> list[Any]:
    return [t for t in (getattr(obs.my_board, "towers", None) or ()) if str(getattr(t, "kind", "tower")) == "tower"]


#: covers: moves with no item class by decision (the coordinator, 2026-11-13 round 4), listed as exclusions, not holes:
#: Heli manual control (the bot uses no manual aim); the lottery tower is dropped with the loadout (``pro_line``)
KNOWN_EXCLUSIONS = ("TowerCommand:",)


def _field_sig(obs: Any) -> frozenset:
    """The bloon classes on our field: (type, camo, regrow)."""
    return frozenset((str(b.type_name), bool(b.camo), bool(b.regrow))
                     for b in (getattr(obs.my_board, "bloons", None) or ()))


class _Pt:
    def __init__(self, t: str, x: float, y: float) -> None:
        self.type_name, self.x, self.y = t, x, y


def _act_s(a: Any) -> str:
    n = type(a).__name__
    if n == "PlaceTower":
        return f"place {a.tower} @{float(a.x):.0f},{float(a.y):.0f}"
    if n == "UpgradeTower":
        return f"up #{a.tower_id} path {a.path}"
    if n in ("SellTower", "WithdrawBank"):
        return f"{n} #{a.tower_id}"
    if n == "SetTargeting":
        return f"target #{a.tower_id} {a.mode}"
    if n == "UseAbility":
        return f"ability #{a.tower_id} slot {a.slot}"
    if n == "SendBloons":
        return f"send {a.bloonset}" + (" camo" if a.camo else "") + (" regrow" if a.regrow else "")
    if n == "ActivatePower":
        return f"power {a.power}" + (f" @{float(a.x):.0f},{float(a.y):.0f}" if a.x is not None else "")
    if n == "TowerCommand":
        return f"command #{a.tower_id} {a.command} {tuple(a.args)}"[:60]
    return n


# ------------------------------------------------------------------------------------------------------------------
# the search
# ------------------------------------------------------------------------------------------------------------------
class Search2:
    def __init__(self, root: Any, gd: Any, me: int, opp: int, j: int, isrc: Any, p2: Any, lp: Any,
                 near: tuple[float, float], ctx: Any, T_main: Mapping[int, int], cap_s: float) -> None:
        from bloonsim.fast.rollout import StopWhen
        from bloonsim.league.takeover import payout_ticks

        self.root, self.gd, self.me, self.opp, self.j = root, gd, int(me), int(opp), int(j)
        self.isrc, self.p, self.lp, self.near, self.ctx = isrc, p2, lp, near, ctx
        self.T_main = {int(k): int(v) for k, v in T_main.items()}
        self.cap_s = float(cap_s)
        self.payout = float(payout_ticks(gd))
        #: the common tick every end vector is moved to (A2)
        self.Tc = int(self.T_main.get(self.j + 1, 0)) + 2 * int(round(self.payout))
        self.exempt_keys: set[str] = set()
        self.leaf_seen: dict[tuple, int] = {}
        lb: list[int | None] = [None, None]
        lb[self.me] = 1
        self.stop = StopWhen(lives_below=(lb[0], lb[1]), round_reached=self.j + 1)
        self.exempt: set[str] = set(str(k) for k in (p2.SLEEP_EXEMPT_KINDS or ()))
        self.canon_on = bool(p2.TT_CANONICAL)
        # counts
        self.c: dict[str, Any] = {k: 0 for k in (
            "nodes", "clones", "step_ticks", "decisions", "offers_sum", "offers_max", "subsets_sum", "asleep_cut",
            "woken", "merged_exact", "merged_canonical", "pruned_d1", "set_cut", "refused", "finished",
            "finished_dead", "final_merged", "final_dominated", "polls", "dp_sum", "dp_max", "check_ticks",
            "forced_ticks", "leaves", "leaf_merged", "pruned_bound", "pruned_superset", "wave_decisions",
            "clear_decisions", "seed_ticks")}
        self._last_items: list = []
        self._last_base: list = []
        #: S3 policies, S4 bound (``bound.Bound``), S5 frontier: set by :func:`search2_round`
        self.policy: Any = None
        self.bound: Any = None
        self.frontier_first: set[str] = set()
        #: F: the Pareto set of finished lines on (lives, FW near, FW end[, -powers used]); seeds included
        self.F: list[dict[str, Any]] = []
        self.d2: dict[int, list] = {}
        self.dom_on = bool(p2.DOM_SUPERSET)
        self.bound_error: dict[str, Any] | None = None
        self.refused_by: dict[str, int] = {}
        self._last_refused: list[str] = []
        self.t: dict[str, float] = {k: 0.0 for k in ("step", "observe", "items", "tt", "checks", "subsets")}
        self.capped = False
        self.node_capped = False
        self.open_nodes = 0
        self.tt_exact: dict[int, list] = {}
        self.tt_group: dict[tuple, list] = {}
        self.checks: dict[str, dict[str, Any]] = {
            "M1": {"tried": 0, "violated": 0, "worst": None, "skipped": 0, "violations": []},
            "TT_exact": {"tried": 0, "violated": 0, "worst": None, "violations": []},
            "TT_canonical": {"tried": 0, "violated": 0, "worst": None, "violations": []},
            "DOM": {"tried": 0, "violated": 0, "worst": None, "violations": []},
            "BOUND": {"tried": 0, "violated": 0, "worst": None, "violations": []}}
        self.finished: list[dict[str, Any]] = []
        self.forced_done: dict[str, Node] = {}
        self.t0 = time.perf_counter()
        #: the window (item 2, 2026-11-13): the stages run so far, each {round, roots, F, nodes, status}
        self.stages: list[dict[str, Any]] = []
        self.open_ubs: list = []
        self.root_ub = None
        #: item 6: whether defence items sleep in the current pass (the incumbent pass may let them)
        self.sleep_defence = bool(p2.SLEEP_DEFENCE)
        #: round 7 item 4: whether farm (eco place / up) items sleep in the current pass: the incumbent pass yes, a
        #: pass that claims exactness only with SLEEP_ECO_EXACT (A-M1 failed for farms: two BananaFarm violations)
        self.sleep_eco = True
        #: round 7 item 1: whether eco send modes sleep in the current pass (SLEEP_SENDS_EXACT for an exact pass): the
        #: bot's own eco set was asleep at its purchase in the trace walk (DUAATBU r2, tick 1440)
        self.sleep_sends = True
        #: round 6 decision 2: the seed-dependent tower types of the loadout (set by search2_round; empty: off)
        self.seed_types: set[str] = set()
        #: round 7 item 1: the traced line's purchases [(tick, frozenset of item keys)] and the node count at which
        #: the search first made a node d purchases along it
        self.trace_steps: list[tuple[int, frozenset]] | None = None
        self.trace_hits: dict[int, int] = {}
        self.seed_stats: dict[str, Any] = {"robust_evals": 0, "replays": 0, "replay_ticks": 0, "lives_spread_max": 0,
                                           "near_spread_max": 0.0, "lost_F": 0, "unmapped_ids": 0}

    # ---- round 7 item 1: a traced line (the bot's own) through the search's enumeration ----
    def _trace_step(self, n: Node, tick: int, keys: Any) -> int | None:
        """The child's place on the traced line: the parent's count + 1 when its set is the line's next purchase at
        that tick, the parent's count when it buys nothing and the line buys nothing at this tick, else None."""
        st = self.trace_steps
        if not st or n.tr is None:
            return None
        d = int(n.tr)
        nxt = st[d] if d < len(st) else None
        if keys:  # at the first decision at or after the purchase's tick (the walk's shift rule)
            return d + 1 if nxt is not None and int(nxt[0]) <= int(tick) and frozenset(keys) == nxt[1] else None
        return d if nxt is None or int(nxt[0]) > int(tick) else None

    def _trace_of_line(self, line: Sequence[Any]) -> int | None:
        st = self.trace_steps
        if not st:
            return None
        steps = [(int(x[0]), frozenset(x[1])) for x in line or ()]
        if len(steps) > len(st) or any(steps[k][1] != st[k][1] or steps[k][0] < st[k][0] for k in range(len(steps))):
            return None
        return len(steps)

    def trace_static(self, F_vecs: Sequence[Sequence[float]]) -> dict[str, Any]:
        """Walk the traced line (``trace_steps``) from the search root through the search's own decision points (its
        advance, offer, sleep, subsets and order): per decision, the purchase due, whether its items are offered /
        asleep, its set's rank among the ordered subsets, and whether the node's bound is dominated by ``F_vecs``;
        the first cut (an item not offered, the set not enumerated, a refusal) ends the walk."""
        from ladder_lib.bound import dominated

        c_save, hits_save, ck_save = dict(self.c), dict(self.trace_hits), json.dumps(self.checks, default=str)
        ex_save = set(self.exempt_keys)
        sl_save = (self.sleep_defence, self.sleep_eco, self.sleep_sends)
        # the walk follows the exact pass's sleep rules (defence, farms and sends awake unless switched on)
        self.sleep_defence, self.sleep_eco, self.sleep_sends = \
            False, bool(self.p.SLEEP_ECO_EXACT), bool(self.p.SLEEP_SENDS_EXACT)
        try:
            return self._trace_static(F_vecs, dominated)
        finally:  # the walk leaves the search's counts, checks, fallbacks and hits as they were
            self.c, self.trace_hits, self.checks = c_save, hits_save, json.loads(ck_save)
            self.exempt_keys = ex_save
            self.sleep_defence, self.sleep_eco, self.sleep_sends = sl_save

    def _trace_static(self, F_vecs: Sequence[Sequence[float]], dominated: Any) -> dict[str, Any]:
        st = list(self.trace_steps or [])
        n = Node(self.root.clone(), [])
        n.tr = 0
        self._observe(n)
        if self.policy is not None:
            n.waves = self.policy.wave_ticks(self, n)
        n.offer = self._offer(n)
        rows: list[dict[str, Any]] = []
        d = 0
        cut = None
        depth = 0
        shifts: list[list[int]] = []
        while True:
            tick = int(n.r.tick)
            # round 7: a purchase whose tick is not a decision point is matched at the first decision at or after it
            # (the shift is reported); two purchases between two decision points cut the walk
            due = st[d] if d < len(st) and int(st[d][0]) <= tick else None
            if due is not None and d + 1 < len(st) and int(st[d + 1][0]) < tick:
                cut = {"why": "two purchases fall between two decision points of the search", "step": d,
                       "tick": int(st[d][0]), "at": tick}
                break
            if due is not None and int(due[0]) < tick:
                shifts.append([d, int(due[0]), tick])
            want = due[1] if due else frozenset()
            cash = float(n.obs.me.cash or 0.0)
            subs = self.subsets(n.offer, cash)
            # round 8: the bound order of every subset is costly with discrete sends (15-21k subsets a decision, a
            # covers run over its cap): ordered only up to TRACE_ORDER_MAX subsets (else the rank is unordered)
            ordered = self._order(n, subs) if (self.bound is not None and self.p.BOUND and 2 < len(subs)
                                               <= int(self.p.TRACE_ORDER_MAX)) else subs
            rank = next((k for k, C in enumerate(ordered) if frozenset(i.key for i in C) == want), None)
            ub = self.bound.node(n) if self.bound is not None else None
            pruned = bool(ub and F_vecs and dominated(ub, [list(v) for v in F_vecs]))
            if due is not None or pruned or rank is None:
                offered = {x.key for x in n.offer}
                costs = {i.key: round(float(i.cost), 1) for i in (getattr(self, "_last_items", None) or ())
                         if i.key in want}
                rows.append({"cash": round(cash, 1), "want_cost": costs,
                             "depth": depth, "tick": tick, "step": d if due else None, "want": sorted(want),
                             "not_offered": sorted(k for k in want if k not in offered and k not in n.sleep),
                             "asleep": sorted(k for k in want if k in n.sleep), "rank": rank,
                             "subsets": len(ordered), "bound_dominated": pruned,
                             "ub_near": None if not ub else round(max(float(t[1]) for t in ub), 1)})
            waited = False
            if rank is None and due is not None and not any(k in n.sleep for k in want) and \
                    sum(float(c_) for c_ in costs.values()) > cash + 1e-6:
                # round 8: the purchase is over this decision's cash (a payout lands just after it, the line bought
                # at its own poll): the empty set here, the purchase due again at the next decision (a shift)
                rank = next((k for k, C in enumerate(ordered) if not C), None)
                waited = rank is not None
            if rank is None:
                cut = {"why": "the set is not enumerated at this decision (not offered, asleep, over cash, "
                              "incompatible or over MAX_SET)", "step": d, "tick": tick}
                break
            ch = self._child(n, ordered[rank], reuse=False)
            if due is not None and not waited:
                d += 1
            if ch is None:
                cut = {"why": "refused (a purchase of the set refused by the engine)", "step": d - 1, "tick": tick}
                break
            depth += 1
            if ch.done:
                n = ch
                break
            n = ch
        end = None
        if n.done:
            self._observe(n)
            end = list(self.vec_of(n))
        return {"steps": len(st), "followed": d, "decisions": depth, "rows": rows, "cut": cut, "end": end,
                "shifts": shifts,
                "end_dominated_by_F": None if end is None else any(
                    all(float(f[i]) >= float(end[i]) - 1e-9 for i in range(3)) and any(
                        float(f[i]) > float(end[i]) + 1e-9 for i in range(3)) for f in F_vecs)}

    # ---- round 6 decision 2: tower seeds ----
    def _seed_act(self, act: Any, k: int = 0) -> Any:
        """A placement of a seed-dependent type with the fixed seed ``SEED_LIST[k]`` (any recorded seed replaced)."""
        if self.seed_types and type(act).__name__ == "PlaceTower" and str(act.tower) in self.seed_types:
            import dataclasses as _dc

            from ladder_lib.seeds import SEED_LIST

            return _dc.replace(act, rng_state=int(SEED_LIST[int(k) % len(SEED_LIST)]))
        return act

    def _line_acts(self, n: Node) -> tuple[list[tuple[int, Any]], dict[int, tuple], bool]:
        """(the line's own accepted inputs since the search root, collects left out; original tower id ->
        (type, x, y) of its placement; whether a seed-dependent type was placed)."""
        t_root = int(self.root.tick)
        acts, keys, dep = [], {}, False
        for r_ in n.r.state.action_results:
            if int(r_.player) != self.me or not r_.accepted or int(r_.tick) < t_root:
                continue
            a = r_.action
            nm = type(a).__name__
            if nm in ("CollectAt", "CollectIds", "HoverCollect"):
                continue
            if nm == "PlaceTower":
                tid = (r_.info or {}).get("tower_id")
                if tid is not None:
                    keys[int(tid)] = (str(a.tower), round(float(a.x)), round(float(a.y)))
                if str(a.tower) in self.seed_types:
                    from ladder_lib.seeds import SEED_LIST

                    dep = True
                    if getattr(a, "rng_state", None) != int(SEED_LIST[0]):
                        self._unseeded = True
            acts.append((int(r_.tick), a))
        acts.sort(key=lambda x: x[0])
        return acts, keys, dep

    def _replay_seeded(self, acts: Sequence[tuple[int, Any]], keys: Mapping[int, tuple], k: int) -> Node:
        """The line's inputs replayed on a clone of the search root with seed ``k`` for its seed-dependent
        placements, bananas collected at every poll as in the search, tower ids re-mapped by placement."""
        import dataclasses as _dc

        s0 = self.c["step_ticks"]
        x = Node(self.root.clone(), [])
        self._observe(x)
        i = 0
        while True:
            while i < len(acts) and acts[i][0] <= int(x.r.tick):
                _t, a = acts[i]
                i += 1
                a2 = self._seed_act(a, k)
                tid = getattr(a2, "tower_id", None)
                if tid is not None and int(tid) in keys:
                    ty, rx, ry = keys[int(tid)]
                    cur = next((int(tv.id) for tv in _towers(x.obs) if str(tv.type_name) == ty and
                                round(float(tv.x)) == rx and round(float(tv.y)) == ry), None)
                    if cur is None:
                        self.seed_stats["unmapped_ids"] += 1
                        continue
                    a2 = _dc.replace(a2, tower_id=cur)
                x.r.submit(self.me, a2, at_tick=int(x.r.tick))
            ch = self._chunk(x)
            if i < len(acts):
                ch = min(ch, max(1, acts[i][0] - int(x.r.tick)))
            ran = self._step(x, ch)
            ended = self._ended(x)
            self._observe(x)
            if ended or ran <= 0:
                if not x.done:
                    x.done, x.T = True, int(x.r.tick)
                break
            self._collect(x)
        self.seed_stats["replays"] += 1
        self.seed_stats["replay_ticks"] += self.c["step_ticks"] - s0
        self._move_ticks(s0, "seed_ticks")
        return x

    def robust_vec(self, n: Node, v0: tuple) -> tuple[tuple, list | None]:
        """(the line's vector over SEED_SAMPLES seeds (worst lives, mean wealth), the per-seed vectors) when it
        placed a seed-dependent type; else (``v0``, None)."""
        if not self.seed_types or int(self.p.SEED_SAMPLES) <= 1:
            return v0, None
        self._unseeded = False
        try:
            acts, keys, dep = self._line_acts(n)
        except Exception:  # noqa: BLE001
            return v0, None
        if not dep:
            return v0, None
        from ladder_lib.seeds import robust

        # the line's own run counts as seed 0 when its placements carried SEED_LIST[0]; else (a covers' item line,
        # a recorded seed) every sample is replayed
        vs = [] if self._unseeded else [tuple(v0)]
        for k in range(0 if self._unseeded else 1, int(self.p.SEED_SAMPLES)):
            x = self._replay_seeded(acts, keys, k)
            x.powers_used = n.powers_used
            vs.append(tuple(self.vec_of(x)))
        self.seed_stats["robust_evals"] += 1
        ls = [int(v[0]) for v in vs]
        ns = [float(v[1]) for v in vs]
        es = [float(v[2]) for v in vs]
        self.seed_stats["lives_spread_max"] = max(self.seed_stats["lives_spread_max"], max(ls) - min(ls))
        self.seed_stats["near_spread_max"] = round(max(self.seed_stats["near_spread_max"], max(ns) - min(ns)), 2)
        self.seed_stats["end_spread_max"] = round(max(self.seed_stats.get("end_spread_max", 0.0), max(es) - min(es)), 2)
        return tuple(robust(vs)), [list(v) for v in vs]

    def set_stage(self, j: int) -> None:
        """Make round ``j`` the window's current stage: stop at its end, the common tick and the horizons of the
        measure moved to it, F and the per-stage tables cleared (the counts and checks accumulate)."""
        from bloonsim.fast.rollout import StopWhen

        self.j = int(j)
        self.Tc = int(self.T_main.get(self.j + 1, 0)) + 2 * int(round(self.payout))
        lb: list[int | None] = [None, None]
        lb[self.me] = 1
        self.stop = StopWhen(lives_below=(lb[0], lb[1]), round_reached=self.j + 1)
        self.near = self.ctx.near(self.j, self.lp.NEAR_ROUNDS, self.gd)
        self.F = []
        self.band_pool = []
        self.d2 = {}
        self.tt_exact = {}
        self.tt_group = {}
        self.leaf_seen = {}
        self.forced_done = {}
        self.capped = False
        if self.bound is not None:
            self.bound.on_stage()

    # ---- engine helpers ----
    def _observe(self, n: Node) -> None:
        t = time.perf_counter()
        n.obs = n.r.observe(self.me, since_tick=int(n.r.tick))
        self.t["observe"] += time.perf_counter() - t

    def _collect(self, n: Node) -> None:
        """v1's ``Search._collect``: a click on every pickup of the field (40 px apart)."""
        from bloonsim.match.actions import CollectAt

        cols = getattr(n.obs.my_board, "collectables", None) or ()
        clicks: list[tuple[float, float]] = []
        for c in cols:
            if any((c.x - x) ** 2 + (c.y - y) ** 2 <= 40.0 ** 2 for x, y in clicks):
                continue
            clicks.append((float(c.x), float(c.y)))
        for x, y in clicks:
            n.r.submit(self.me, CollectAt(x, y), at_tick=int(n.r.tick))

    def _step(self, n: Node, ticks: int) -> int:
        t = time.perf_counter()
        ran = int(n.r.step(max(1, int(ticks)), stop=self.stop))
        self.t["step"] += time.perf_counter() - t
        self.c["step_ticks"] += ran
        return ran

    def _ended(self, n: Node) -> bool:
        r = n.r
        if r.stopped == "round" or int(r.round) >= self.j + 1:
            n.done = True
            n.T = int(r.tick) - 1
            return True
        if (r.stopped and str(r.stopped).startswith("lives")) or r.lives(self.me) <= 0 or r.over:
            n.done = n.dead = True
            n.T = int(r.tick)
            return True
        return False

    def _chunk(self, n: Node) -> int:
        """Ticks to the next poll (§3.2): the next income payout, at most ``POLL_TICKS`` when a farm stands or a
        collectable is on the field, at most ``INCOME_POLL_CAP``."""
        o = n.obs
        nxt = float(getattr(o, "next_income_in", 0.0) or 0.0)
        ticks = max(1, int(math.ceil(nxt * 60.0 - 1e-6)))
        ticks = min(ticks, int(self.p.INCOME_POLL_CAP))
        busy = bool(getattr(o.my_board, "collectables", None)) or n.eco is not None or any(
            str(t.type_name) in self.isrc.eco for t in _towers(o))
        if self.p.SELLS and int(n.r.round) >= int(self.p.SELL_FROM_ROUND):
            busy = True  # rule (s) needs the field
        if self.p.FIELD_POINTS or self.p.TARGET_CHANGES:
            busy = True  # the field points need the field watched (bloons arrive between payouts)
        if busy:
            ticks = min(ticks, int(self.p.POLL_TICKS))
        if (self.p.FIELD_POINTS or self.p.TARGET_CHANGES) and getattr(o.my_board, "bloons", None):
            ticks = min(ticks, int(self.p.FIELD_POLL_TICKS))
        if n.waves:
            ticks = min(ticks, max(1, int(n.waves[0]) - int(n.r.tick)))
        return ticks

    def _poll_refused(self, n: Node) -> bool:
        """True when one of the node's pending purchase seqs was refused (the result poll of its rollout)."""
        bad = False
        self._last_refused = []
        for seq, acc, why in n.r.poll_results():
            if int(seq) in n.pending:
                n.pending.discard(int(seq))
                if not acc:
                    bad = True
                    self.refused_by[str(why)] = self.refused_by.get(str(why), 0) + 1
                    self._last_refused.append(str(why))
        return bad

    # ---- items ----
    def _items(self, n: Node) -> list:
        t = time.perf_counter()
        its = self.isrc.items_for(n.obs, n.r, int(n.r.round))
        self._last_base = its
        if self.policy is not None:
            extra = self.policy.items(n, n.obs)
            if extra:
                its = sorted(its + extra, key=lambda i: i.index)
        self.t["items"] += time.perf_counter() - t
        return its

    def _fsig(self, obs: Any) -> frozenset:
        """The field signature (the field points' trigger): the bloon classes on our field and, with TARGET_CHANGES,
        the classes in range of each standing non-eco tower (a targeting change matters when the set of bloons in a
        tower's range changes class: at the moment a class enters the field it is in no tower's range yet; t7d,
        2026-11-13: 1647 field points, every tower out of range at each)."""
        fs = _field_sig(obs)
        if not self.p.TARGET_CHANGES or self.policy is None:
            return fs
        bl = getattr(obs.my_board, "bloons", None) or ()
        if not bl:
            return fs
        extra = set()
        for tv in (getattr(obs.my_board, "towers", None) or ()):
            t = str(tv.type_name)
            if str(getattr(tv, "kind", "tower")) != "tower" or t in self.isrc.eco or tv.targeting is None:
                continue
            # round 4 item 2: a (tower, class) pair counts only at a poll where the choice of mode changes which
            # bloon the tower shoots next
            if not self.policy.choice_matters(tv, bl):
                continue
            rng = self.policy._range(t)
            r2 = rng * rng
            camo = self.policy._sees_camo(tv)
            for b in bl:
                if (b.x - tv.x) ** 2 + (b.y - tv.y) ** 2 <= r2 and (camo or not bool(b.camo)):
                    extra.add(("rng", int(tv.id), str(b.type_name), bool(b.camo), bool(b.regrow)))
        return fs | frozenset(extra) if extra else fs

    @staticmethod
    def _fsig_keep(old: frozenset, fs: frozenset) -> frozenset:
        """The signature kept on the line: the field classes of this poll, the (tower, class) range pairs ever seen on
        the line (a pair triggers once per line, not at every gap between the bloons of a wave)."""
        rng_old = frozenset(e for e in old if e and e[0] == "rng")
        return fs | rng_old if rng_old else fs

    def _offer(self, n: Node) -> list:
        """The awake affordable items of ``n`` (sleeping keys that disappeared are dropped)."""
        its = self._items(n)
        self._last_items = its
        if n.sleep:
            keys = {i.key for i in its}
            gone = [k for k in n.sleep if k not in keys]
            for k in gone:
                del n.sleep[k]
        cash = float(n.obs.me.cash or 0.0)
        return [i for i in its if i.cost <= cash + 1e-6 and i.key not in n.sleep]

    # ---- advance (§3.2) ----
    def advance(self, n: Node, just_bought: bool) -> bool:
        """Step ``n`` to its next decision point or the window end. False when a purchase it carries was refused
        (the node is dropped)."""
        first = int(self.p.LAND_TICKS) if just_bought else None
        while True:
            ticks = first if first is not None else self._chunk(n)
            first = None
            ran = self._step(n, ticks)
            self.c["polls"] += 1
            if n.pending and self._poll_refused(n):
                return False
            ended = self._ended(n)
            self._observe(n)
            if ended:
                return True
            if ran <= 0:  # nothing ran and no stop: should not happen; end the line where it is
                n.done = True
                n.T = int(n.r.tick)
                return True
            self._collect(n)
            self._policy(n)
            # (w) a wave tick reached; (s) the field just became clear
            tick = int(n.r.tick)
            wave = False
            while n.waves and int(n.waves[0]) <= tick:
                n.waves.pop(0)
                wave = True
            n.at_wave = wave
            clear = False
            if self.p.SELLS and int(n.r.round) >= int(self.p.SELL_FROM_ROUND):
                bl = bool(getattr(n.obs.my_board, "bloons", None))
                clear = n.busy and not bl
                n.busy = bl
            off = self._offer(n)
            if wave and off and (self.p.WAVE_POINTS or any(i.kind == "power" for i in off)):
                self.c["wave_decisions"] += 1
                n.offer = off
                return True
            if clear and off:
                self.c["clear_decisions"] += 1
                n.offer = off
                return True
            n.at_wave = False
            # field points (2026-11-13): a bloon class appears on our field that was not there at the last poll; a
            # defence purchase later than its cash crossing can leak fewer lives (A-M1 is false for defence), so the
            # defence items are offered again then (they leave the seen set)
            if self.p.FIELD_POINTS or self.p.TARGET_CHANGES:
                fs = self._fsig(n.obs)
                new = fs - n.fsig
                new_cls = bool(new)
                new_rng = any(e[0] == "rng" for e in new)
                n.fsig = self._fsig_keep(n.fsig, fs)
                if new_cls:
                    self.c["field_points"] = self.c.get("field_points", 0) + 1
                    n.at_field = True
                    if self.p.FIELD_POINTS:
                        n.seen = frozenset(k_ for k_ in n.seen if not self._is_defence_key(k_)
                                           or not k_.startswith(("place:", "up:")))
                    if self.p.TARGET_CHANGES:
                        if new_rng:  # a class entered a tower's range: its targeting changes are offered again
                            self.c["range_points"] = self.c.get("range_points", 0) + 1
                            n.seen = frozenset(k_ for k_ in n.seen if not k_.startswith("tgt:"))
                        off = self._offer(n)
                    if any(i.key not in n.seen for i in off if i.kind != "eco"):
                        n.offer = off
                        return True
                n.at_field = False
            # an eco mode item is a new decision only the first time its key is offered on the line (the send
            # unlocked, or a new protected item): else setting a mode and its "off" would each wake the other at the
            # next landing (the flapping found on round 3, 2026-11-13: 722 decisions on one line)
            if any(i.key not in n.seen and (i.kind != "eco" or i.key not in n.eco_seen) for i in off):
                n.offer = off
                return True
            if self.p.LEAF_MERGE and self._is_leaf(n):
                return self._leaf(n)

    # ---- leaves (A4) ----
    def _is_leaf(self, n: Node) -> bool:
        """No awake item can become affordable before the window ends: cash now plus every payout to the main
        run's T(j+1) + ``LEAF_PAD_TICKS`` plus a round of bananas and the pickups on the field is below the
        cheapest awake item. Off with the switches that add items at wave ticks (S3)."""
        p = self.p
        if p.WAVE_POINTS or p.POWER_BRANCH or p.ABILITY_BRANCH or p.SELLS or p.TARGET_CHANGES:
            return False
        if p.FIELD_POINTS and any(i.cost <= float(n.obs.me.cash or 0.0) + 1e-6 and i.defence
                                  for i in self._last_items):
            return False  # an affordable defence item can be offered again at a field point
        its = self._last_items
        awake = [i.cost for i in its if i.key not in n.sleep and i.cost > 0]
        if any(i.cost <= 0 for i in its if i.key not in n.sleep and i.kind != "sell"):
            return False
        if not awake:
            return True
        o = n.obs
        Tb = int(self.T_main.get(self.j + 1, int(n.r.tick))) + int(p.LEAF_PAD_TICKS)
        x = Node(n.r, [])
        x.obs = o
        pays = max(0, self._payouts_to(x, Tb))
        cols = sum(float(c.value) for c in (getattr(o.my_board, "collectables", None) or ()))
        bound = float(o.me.cash or 0.0) + float(o.me.income or 0.0) * pays + cols + \
            self.isrc.src.farm_rate(o) * float(p.LEAF_FARM_ROUNDS)
        return min(awake) > bound + 1e-6

    def _leaf(self, n: Node) -> bool:
        """A leaf: merged with an earlier leaf of the same canonical key and vector (not stepped again), else
        stepped once to the window end (polls for bananas and the eco policy only)."""
        key = (self._group_key(n), self._vec(n))
        hit = self.leaf_seen.get(key, False)
        if hit is not False:
            self.c["leaf_merged"] += 1
            n.merged_leaf = True
            n.done = True
            if hit is not None and self.canon_on:
                self._tt_check("TT_canonical", hit, [], n)
            return True
        self.leaf_seen[key] = n.r.clone() if _sample(self.p.TT_CHECK, "leaf", repr(key)) else None
        self.c["leaves"] += 1
        while True:
            ran = self._step(n, self._chunk(n))
            ended = self._ended(n)
            self._observe(n)
            if ended or ran <= 0:
                if not n.done:
                    n.done, n.T = True, int(n.r.tick)
                return True
            self._collect(n)
            self._policy(n)

    def _policy(self, n: Node) -> None:
        """The free-move policies applied at every poll (S3: eco stream sends, abilities by rule)."""
        pol = getattr(self, "policy", None)
        if pol is not None:
            pol.on_poll(self, n)

    def _sells_fund(self, cand: Sequence[Any], cash: float) -> bool:
        """SELL_TO_FUND (round 4): a set with sells only when each of its sells is needed to pay for its purchases
        (dropping the smallest refund leaves them unaffordable). A sale that funds nothing now can be made at the
        later decision that spends it: the tower defends meanwhile and its sell value does not grow by selling
        early (the assumption, A-S1; the switch turns it off)."""
        if not self.p.SELL_TO_FUND:
            return True
        refunds = [-float(i.cost) for i in cand if i.kind == "sell"]
        if not refunds:
            return True
        buy = sum(float(i.cost) for i in cand if i.kind != "sell")
        return buy > float(cash) + sum(refunds) - min(refunds) + 1e-6

    # ---- subsets (§4.2) ----
    def subsets(self, offer: Sequence[Any], cash: float) -> list[tuple]:
        """Every canonical subset of ``offer`` within ``cash``, compatible, at most ``MAX_SET``; descending cost,
        the empty set last. A compatible fitting set one item bigger than the cap is counted in ``set_cut``."""
        t = time.perf_counter()
        items = list(offer)
        k = int(self.p.MAX_SET)
        has_sell = any(i.kind == "sell" for i in items)
        out: list[tuple] = []
        cut = [False]

        def rec(start: int, chosen: list, cost: float) -> None:
            for idx in range(start, len(items)):
                it = items[idx]
                nc = cost + it.cost
                if not has_sell and nc > cash + 1e-6:
                    continue
                cand = chosen + [it]
                if not self.isrc.compatible(cand):
                    continue
                # round 7 item 3: one power a set (a second power in the same tick is refused by the engine's global
                # power lock: r7pw, SaltedWounds + EcoChoke 538 refusals each)
                if it.kind == "power" and any(c.kind == "power" for c in chosen):
                    continue
                if len(cand) > k:
                    if nc <= cash + 1e-6:
                        cut[0] = True
                    continue
                if nc <= cash + 1e-6 and self._sells_fund(cand, cash):
                    out.append(tuple(cand))
                rec(idx + 1, cand, nc)

        rec(0, [], 0.0)
        if cut[0]:
            self.c["set_cut"] += 1
        out.sort(key=lambda s: -sum(i.cost for i in s))
        out.append(())
        self.t["subsets"] += time.perf_counter() - t
        return out

    # ---- transposition (§4.3, §6.2) ----
    def _bloon_hash(self, obs: Any) -> int:
        rows = sorted((str(b.type_name), bool(b.camo), bool(b.regrow), int(b.route), round(float(b.distance), 1),
                       None if b.health is None else round(float(b.health), 2))
                      for b in (getattr(obs.my_board, "bloons", None) or ()))
        return zlib.crc32(repr(rows).encode("utf-8"))

    def _group_key(self, n: Node) -> tuple:
        r, o = n.r, n.obs
        cols = getattr(o.my_board, "collectables", None) or ()
        hist = tuple(sorted(n.hist.items())) if self.p.TT_HISTORY else None
        return (int(r.tick), self.isrc.board_key(o), hist, r.queue_len(self.me), r.queue_len(self.opp),
                r.inflight_sends(self.me), r.inflight_sends(self.opp), self._bloon_hash(o), len(cols),
                round(sum(float(c.value) for c in cols), 1), _powers_left(o), n.eco)

    def _vec(self, n: Node) -> tuple[int, int, float]:
        o = n.obs
        return (max(0, int(n.r.lives(self.me))), int(round(100.0 * float(o.me.cash or 0.0))),
                round(float(o.me.income or 0.0), 2))

    def _tt(self, n: Node) -> bool:
        """True when ``n`` is dropped by D0 / canonical / D1 (module docstring)."""
        t = time.perf_counter()
        try:
            sl = frozenset(n.sleep)
            h = int(n.r.state_hash())
            pend = tuple(sorted((k, v) for k, v in n.tgt.items() if k not in n.tgt_done))
            if n.eco is not None or pend or n.waves:  # policy state the engine's hash lacks: the eco mode, the
                # targeting still owed, the wave ticks ahead
                import hashlib

                h = int.from_bytes(hashlib.blake2b(repr((h, n.eco, pend, tuple(n.waves))).encode("utf-8"),
                                                   digest_size=8).digest(), "little")
            lst = self.tt_exact.get(h)
            if lst is not None:
                for e in lst:
                    if e[0] <= sl:
                        self.c["merged_exact"] += 1
                        if e[1] is not None:
                            self._tt_check("TT_exact", e[1], e[2], n)
                        return True
            keep = n.r.clone() if _sample(self.p.TT_CHECK, "x", h, len(n.line)) else None
            self.tt_exact.setdefault(h, []).append((sl, keep, n.line))
            if not self.canon_on:
                return False
            gk = self._group_key(n)
            v = self._vec(n)
            ents = self.tt_group.get(gk)
            if ents is not None:
                for ev, es, eclone, eline in ents:
                    if ev[0] >= v[0] and ev[1] >= v[1] and ev[2] >= v[2] - 1e-9 and es <= sl:
                        if ev == v:
                            self.c["merged_canonical"] += 1
                            if eclone is not None and self.canon_on:
                                self._tt_check("TT_canonical", eclone, eline, n)
                        else:
                            self.c["pruned_d1"] += 1
                        return True
            keepc = n.r.clone() if _sample(self.p.TT_CHECK, "c", repr(gk), v) else None
            self.tt_group.setdefault(gk, []).append((v, sl, keepc, n.line))
            return False
        finally:
            self.t["tt"] += time.perf_counter() - t

    # ---- run-outs for the checks ----
    def _run_out(self, r: Any) -> Node:
        """A rollout stepped to the window end with no further purchase (bananas collected): the end node."""
        x = Node(r, [])
        self._observe(x)
        while True:
            ran = self._step(x, self._chunk(x))
            ended = self._ended(x)
            self._observe(x)
            if ended or ran <= 0:
                if not x.done:
                    x.done, x.T = True, int(x.r.tick)
                return x
            self._collect(x)

    def _payouts_to(self, x: Node, Tc: int) -> int:
        """The income payouts between the end node's tick and ``Tc`` (negative when ``Tc`` is earlier), from its own
        payout timer (``next_income_in``): the discrete clock correction of A2."""
        t = int(x.r.tick)
        first = t + max(0, int(math.ceil(float(x.obs.next_income_in or 0.0) * 60.0 - 1e-6)))
        per = int(round(self.payout))
        if Tc >= t:
            return 0 if first > Tc else 1 + (int(Tc) - first) // per
        last = first - per  # the last payout at or before t
        return 0 if last <= Tc else -(1 + (last - int(Tc) - 1) // per)

    def liquid_at(self, x: Node, Tc: int) -> float:
        """Cash + sell value of an end node moved to tick ``Tc`` by its own payouts (discrete, A2)."""
        o = x.obs
        cash = float(o.me.cash or 0.0)
        sell = sum(float(t.sell_value or 0.0) for t in _towers(o))
        return cash + sell + float(o.me.income or 0.0) * self._payouts_to(x, Tc)

    def _fw_vec(self, x: Node, Tc: int | None = None) -> tuple[int, float, float]:
        """(lives, FW near, FW end) of an end node, its liquid moved to the common tick ``Tc`` by its own income
        payouts (A2: discrete, so a line that ended its round later and caught one more payout is not paid it
        twice; default ``Tc``: the main run's T(j+1) plus two payouts, later than every line's end)."""
        o = x.obs
        inc = float(o.me.income or 0.0)
        if Tc is None:
            Tc = self.Tc
        liq = self.liquid_at(x, int(Tc))
        fr = self.isrc.src.farm_rate(o)
        pay, rounds = self.near
        fwn = liq + inc * pay + fr * rounds * float(self.lp.FARM_COLLECT)
        pe, re_ = self.ctx.end(self.j, int(Tc), self.gd)
        fwe = liq + inc * pe + fr * re_ * float(self.lp.FARM_COLLECT)
        return (0 if x.dead else max(0, int(x.r.lives(self.me))), round(fwn, 2), round(fwe, 2))

    def _move_ticks(self, s0: int, to: str) -> None:
        """The ticks stepped since ``step_ticks`` was ``s0`` are counted in ``to`` instead (checks, forced lines)."""
        d = int(self.c["step_ticks"]) - int(s0)
        self.c["step_ticks"] -= d
        self.c[to] += d

    def _tt_check(self, name: str, stored: Any, stored_line: list, n: Node) -> None:
        s0 = self.c["step_ticks"]
        try:
            self._tt_check_body(name, stored, stored_line, n)
        finally:
            self._move_ticks(s0, "check_ticks")

    def _tt_check_body(self, name: str, stored: Any, stored_line: list, n: Node) -> None:
        t = time.perf_counter()
        ck = self.checks[name]
        ck["tried"] += 1
        a = self._run_out(stored.clone())
        b = self._run_out(n.r.clone())
        la, lb_ = max(0, int(a.r.lives(self.me))), max(0, int(b.r.lives(self.me)))
        ca, cb = float(a.obs.me.cash or 0.0), float(b.obs.me.cash or 0.0)
        diff = abs(ca - cb) + 1000.0 * abs(la - lb_)
        ck["worst"] = max(float(ck["worst"] or 0.0), diff)
        if la != lb_ or abs(ca - cb) > float(self.p.CHECK_TOL_CASH):
            ck["violated"] += 1
            if len(ck["violations"]) < 20:
                ck["violations"].append({"stored_line": stored_line, "line": n.line, "tick": int(n.r.tick),
                                         "stored": [la, round(ca, 2)], "arrival": [lb_, round(cb, 2)]})
            if name == "TT_canonical" and self.canon_on:
                self.canon_on = False  # the fallback of §11: canonical merges off for the rest of the search
                ck["fallback"] = f"TT_CANONICAL off from node {self.c['nodes']}"
        self.t["checks"] += time.perf_counter() - t

    def _m1_check(self, n: Node, C: tuple, x: Any) -> None:
        """A-M1 on one sleep: ``C + x`` bought now vs ``C`` now and ``x`` at the next income payout."""
        from ladder_lib.items import submit_order

        t = time.perf_counter()
        s0 = self.c["step_ticks"]
        ck = self.checks["M1"]
        try:
            if not self.isrc.compatible(list(C) + [x]):
                ck["skipped"] += 1
                return
            tick = int(n.r.tick)
            ra = n.r.clone()
            for it in submit_order(list(C) + [x]):
                for act in it.actions():
                    ra.submit(self.me, self._seed_act(act), at_tick=tick)
            a = self._run_out(ra)
            rb = n.r.clone()
            for it in submit_order(list(C)):
                for act in it.actions():
                    rb.submit(self.me, self._seed_act(act), at_tick=tick)
            b = Node(rb, [])
            b.obs = n.obs
            late = max(1, int(math.ceil(float(n.obs.next_income_in or 0.0) * 60.0 - 1e-6))) + 1
            while late > 0:
                step = min(late, int(self.p.POLL_TICKS))
                ran = self._step(b, step)
                late -= max(1, ran)
                if self._ended(b):
                    break
                self._observe(b)
                self._collect(b)
            if b.done:
                ck["skipped"] += 1
                return
            self._observe(b)
            if float(b.obs.me.cash or 0.0) + 1e-6 < float(x.cost):
                ck["skipped"] += 1
                return
            late_tick = int(b.r.tick)
            for act in x.actions():
                b.r.submit(self.me, self._seed_act(act), at_tick=late_tick)
            b = self._run_out(b.r)
            ck["tried"] += 1
            va, vb = self._fw_vec(a), self._fw_vec(b)
            tol = float(self.p.CHECK_TOL_CASH)
            worse = vb[0] > va[0] or (vb[0] == va[0] and (vb[1] > va[1] + tol or vb[2] > va[2] + tol))
            gap = max(1000.0 * (vb[0] - va[0]), vb[1] - va[1], vb[2] - va[2])
            ck["worst"] = gap if ck["worst"] is None else max(float(ck["worst"]), gap)
            if worse:
                ck["violated"] += 1
                if len(ck["violations"]) < 20:
                    ck["violations"].append({"line": n.line, "tick": tick, "set": [i.key for i in C], "item": x.key,
                                             "late_tick": late_tick, "now": list(va), "late": list(vb)})
                # A2 fallback: the item (not its whole kind) never sleeps from now on
                if x.key not in self.exempt_keys:
                    self.exempt_keys.add(x.key)
                    ck.setdefault("fallback", []).append(f"item {x.key} exempt from sleep from node "
                                                         f"{self.c['nodes']}")
        finally:
            self._move_ticks(s0, "check_ticks")
            self.t["checks"] += time.perf_counter() - t

    # ---- children ----
    def _child(self, n: Node, C: tuple, reuse: bool) -> Node | None:
        from ladder_lib.items import submit_order

        cash = float(n.obs.me.cash or 0.0)
        cost = sum(i.cost for i in C)
        left = cash - cost
        if reuse:
            r = n.r
        else:
            r = n.r.clone()
            self.c["clones"] += 1
        tick = int(r.tick)
        seqs: set[int] = set()
        for it in submit_order(C):
            for act in it.actions():
                seqs.add(int(r.submit(self.me, self._seed_act(act), at_tick=tick).seq))
        # sleep (§3.3)
        if C:
            if any(i.kind == "sell" for i in C):
                self.c["woken"] += len(n.sleep)
                sleep = {}
            else:
                sleep = {k: v for k, v in n.sleep.items() if v <= left + 1e-6}
                self.c["woken"] += len(n.sleep) - len(sleep)
        else:
            sleep = dict(n.sleep)
        inC = {i.key for i in C}
        seen = set()
        for x in n.offer:
            if x.key in inC or x.cost > left + 1e-6:
                continue
            seen.add(x.key)
            if self.p.SLEEP and not self.p.WAVE_POINTS and x.kind != "sell" and x.kind not in self.exempt \
                    and x.key not in self.exempt_keys and not x.nosleep and (self.sleep_defence or not x.defence) \
                    and (self.sleep_eco or x.defence or x.kind not in ("place", "up")) \
                    and (self.sleep_sends or x.kind != "eco"):
                sleep[x.key] = float(x.cost)
                self.c["asleep_cut"] += 1
                if _sample(self.p.M1_CHECK, "m1", tick, x.key, repr(n.line), repr(sorted(inC))):
                    self._m1_check(n, C, x)
        line = n.line + [[tick, sorted(inC), round(cost, 1)]] if C else n.line
        tr_ = self._trace_step(n, tick, inC)
        hist = n.hist
        eco = n.eco
        if C:
            from ladder_lib.items import spot_id

            hist = dict(n.hist)
            for it in C:
                if it.kind in ("place", "up", "sell"):
                    k = (it.spot[0], spot_id(it.spot[1], it.spot[2]))
                    if it.kind == "place":
                        hist[k] = ((tick, "place" if not it.tgt else f"place/{it.tgt}"),)
                    elif it.kind == "up":
                        hist[k] = hist.get(k, ()) + ((tick, it.key.rpartition("->")[2]),)
                    else:
                        hist.pop(k, None)
                if it.mode is not None:
                    eco = None if it.mode == "off" else self._eco_mode(n, it.mode, left)
        spent = sum(i.cost for i in C if i.mode is None)  # an eco mode spends through its sends (policy)
        ch = Node(r, line, frozenset(seen), sleep, n.spend + spent,
                  n.defspend + sum(i.cost for i in C if i.defence), n.n_dp + 1, hist, eco)
        ch.powers_used = n.powers_used + sum(1 for i in C if i.power)
        ch.tr = tr_
        if tr_ is not None and tr_ not in self.trace_hits:
            self.trace_hits[tr_] = int(self.c["nodes"]) + 1
        ch.tgt = n.tgt
        ch.tgt_done = n.tgt_done
        ch.busy = n.busy
        ch.fsig = n.fsig
        ch.path_ub = n.path_ub
        eks = frozenset(i.key for i in n.offer if i.kind == "eco")
        ch.eco_seen = n.eco_seen | eks if eks else n.eco_seen
        tg = [it for it in C if it.kind == "place" and it.tgt]
        if tg:
            from ladder_lib.items import spot_id

            ch.tgt = dict(n.tgt)
            for it in tg:
                ch.tgt[(it.spot[0], spot_id(it.spot[1], it.spot[2]))] = it.tgt
        ch.pending = seqs
        ch.obs = n.obs
        if self.policy is not None:
            ch.waves = [w for w in n.waves if w > tick] if not C else self.policy.wave_ticks(self, ch)
        self.c["nodes"] += 1
        self._last_refused = []
        if not self.advance(ch, bool(C)):
            self.c["refused"] += 1
            # round 7 item 3: a power item is counted refused only when the engine refused a power (its reason
            # power_*), not when a co-item of its set was refused (insufficient_cash, ...)
            if any(i.kind == "power" for i in C) and self.policy is not None and \
                    any(str(w).lower().startswith("power") for w in (self._last_refused or ())):
                for i in C:
                    if i.kind == "power" and i.power:
                        self.policy.refused_power[i.key] = self.policy.refused_power.get(i.key, 0) + 1
            return None
        return ch

    def _eco_mode(self, n: Node, mode: tuple, left: float) -> tuple:
        """The eco mode set at a decision (§4.4): (bloonset, protect key, protect price, crossing tick); the
        protected item's crossing tick is the payout at which the cash left reaches its price without sends."""
        b, ykey, yprice = mode[0], mode[1], float(mode[2])
        if ykey is None:
            return (b, None, 0.0, None)
        inc = float(n.obs.me.income or 0.0)
        need = max(0.0, yprice - left)
        k = int(math.ceil(need / inc - 1e-9)) if inc > 0 else 10 ** 6
        t = int(n.r.tick)
        first = t + max(0, int(math.ceil(float(n.obs.next_income_in or 0.0) * 60.0 - 1e-6)))
        cross = first + max(0, k - 1) * int(round(self.payout)) if k > 0 else t
        return (b, ykey, yprice, int(cross))

    def payouts_between(self, n: Node, t: int, T: int) -> int:
        """Payouts of ``n`` in (now, T] (``t`` is the node's tick)."""
        return self._payouts_to(n, int(T))

    def _enter(self, n: Node, stack: list) -> None:
        if self._tt(n):
            return
        if self.dom_on and self._d2(n):
            return
        if self.bound is not None:
            tb = time.perf_counter()
            ub = self.bound.node(n)
            ub = [tuple(tr) + ((-int(n.powers_used),) if self.p.POWER_BRANCH else ()) for tr in ub]
            n.path_ub = n.path_ub + [ub]
            self.t["bound"] = self.t.get("bound", 0.0) + time.perf_counter() - tb
            if self.p.BOUND and self.F:
                from ladder_lib.bound import dominated

                if dominated(ub, [f["v"] for f in self.F]):
                    self.c["pruned_bound"] += 1
                    return
        cash = float(n.obs.me.cash or 0.0)
        subs = self.subsets(n.offer, cash)
        if self.bound is not None and self.p.BOUND and len(subs) > 2:
            subs = self._order(n, subs)
        self.c["decisions"] += 1
        self.c["offers_sum"] += len(n.offer)
        self.c["offers_max"] = max(self.c["offers_max"], len(n.offer))
        self.c["subsets_sum"] += len(subs)
        stack.append(_Frame(n, subs))

    def _order(self, n: Node, subs: list[tuple]) -> list[tuple]:
        """§6.4: the subsets by descending estimated ``UB_FW_near`` of the child (the parent's bound with the set's
        cash, sell value and farm rate applied), ties broken by the items of the cheapest zero-leak frontier set."""
        o = n.obs
        cash = float(o.me.cash or 0.0)
        inc = float(o.me.income or 0.0)
        sell = sum(float(t.sell_value or 0.0) for t in _towers(o))
        fr = self.isrc.src.farm_rate(o)
        tick = int(n.r.tick)
        nxt = tick + max(0, int(math.ceil(float(o.next_income_in or 0.0) * 60.0 - 1e-6)))
        sends, _ = self.bound.send_options(o)
        try:
            queued = int(n.r.queued_against(self.me))
        except Exception:  # noqa: BLE001
            queued = 0
        lives = max(0, int(n.r.lives(self.me)))

        def est(C: tuple) -> float:
            cost = sum(i.cost for i in C)
            s2 = sell + self.bound.sf * sum(i.cost for i in C if i.kind in ("place", "up"))
            f2 = fr + sum(self.bound.farm_gain(i) for i in C if i.spot[0] in self.isrc.eco)
            tr = self.bound.triples(lives, cash - cost, inc, f2, s2, tick, nxt, sends,
                                    n.defspend + sum(i.cost for i in C if i.defence), (), queued)
            return max(t[1] for t in tr)

        # item 5 (2026-11-13): best estimated bound first, the frontier's zero-leak set only breaks ties, so a capped
        # run holds its best lines early; the empty set takes its place by its estimate too
        keyed = sorted(subs, key=lambda C: (-round(est(C), 3), -sum(1 for i in C if i.key in self.frontier_first),
                                            len(C) == 0))
        return keyed

    def _flat(self, n: Node) -> dict:
        out = {}
        for sp, seq in n.hist.items():
            for tk, what in seq:
                out[(sp, what)] = int(tk)
        return out

    def _d2(self, n: Node) -> bool:
        """D2 (§6.2): a stored node of the same decision tick holding every purchase of ``n`` landed no later and
        more, with no less cash, lives, income and powers, the same eco mode and a sleep set within ``n``'s,
        dominates it (A-D2). ``DOM_CHECK`` of the prunes against a stored clone run both to the window end."""
        t0 = time.perf_counter()
        tick = int(n.r.tick)
        o = n.obs
        fl = self._flat(n)
        cash = float(o.me.cash or 0.0)
        lives = max(0, int(n.r.lives(self.me)))
        inc = float(o.me.income or 0.0)
        pw = sum(u for _p, u in _powers_left(o))
        sl = frozenset(n.sleep)
        ents = self.d2.setdefault(tick, [])
        try:
            for a in ents:
                afl, acash, alives, ainc, apw, asl, aeco, aclone, aline = a
                if aeco != n.eco or acash < cash - 1e-6 or alives < lives or ainc < inc - 1e-9 or apw < pw \
                        or not asl <= sl or len(afl) <= len(fl):
                    continue
                if all(k in afl and afl[k] <= tb for k, tb in fl.items()):
                    self.c["pruned_superset"] += 1
                    if aclone is not None and self.dom_on:
                        self._dom_check(aclone, aline, n)
                    return True
            keep = n.r.clone() if _sample(self.p.DOM_CHECK, "d2", tick, repr(sorted(fl.items()))) else None
            ents.append((fl, cash, lives, inc, pw, sl, n.eco, keep, n.line))
            return False
        finally:
            self.t["d2"] = self.t.get("d2", 0.0) + time.perf_counter() - t0

    def _dom_check(self, a_clone: Any, a_line: list, n: Node) -> None:
        s0 = self.c["step_ticks"]
        ck = self.checks["DOM"]
        try:
            ck["tried"] += 1
            a = self._run_out(a_clone.clone())
            b = self._run_out(n.r.clone())
            va, vb = self._fw_vec(a), self._fw_vec(b)
            tol = float(self.p.CHECK_TOL_CASH)
            gap = max(1000.0 * (vb[0] - va[0]), vb[1] - va[1], vb[2] - va[2])
            ck["worst"] = gap if ck["worst"] is None else max(float(ck["worst"]), gap)
            if vb[0] > va[0] or vb[1] > va[1] + tol or vb[2] > va[2] + tol:
                ck["violated"] += 1
                if len(ck["violations"]) < 20:
                    ck["violations"].append({"dominator": a_line, "pruned": n.line, "tick": int(n.r.tick),
                                             "dominator_end": list(va), "pruned_end": list(vb)})
                self.dom_on = False  # §11: superset pruning off for the rest of the search
                ck["fallback"] = f"DOM_SUPERSET off from node {self.c['nodes']}"
        finally:
            self._move_ticks(s0, "check_ticks")

    def terms_of(self, x: Node) -> dict[str, Any]:
        """Round 5 item 2: the terms of an end node's vector (``_fw_vec``): lives, cash, sell value, liquid at Tc,
        income and its near / end terms, farm rate and its terms, the pickups on the field."""
        o = x.obs
        inc = float(o.me.income or 0.0)
        fr = self.isrc.src.farm_rate(o)
        pay, rounds = self.near
        pe, re_ = self.ctx.end(self.j, int(self.Tc), self.gd)
        coll = float(self.lp.FARM_COLLECT)
        return {"lives": 0 if x.dead else max(0, int(x.r.lives(self.me))), "tick": int(x.r.tick),
                "cash": round(float(o.me.cash or 0.0), 2),
                "sell": round(sum(float(t.sell_value or 0.0) for t in _towers(o)), 2),
                "liquid_at_Tc": round(float(self.liquid_at(x, int(self.Tc))), 2), "income": round(inc, 2),
                "income_near": round(inc * pay, 2), "income_end": round(inc * pe, 2), "farm_rate": round(fr, 2),
                "farm_near": round(fr * rounds * coll, 2), "farm_end": round(fr * re_ * coll, 2),
                "pickups_on_field": round(sum(float(c.value) for c in (getattr(o.my_board, "collectables", None)
                                                                         or ())), 2),
                "towers": [[str(t.type_name), int(t.p1), int(t.p2)] for t in _towers(o)]}

    def vec_of(self, n: Node) -> tuple:
        v = self._fw_vec(n)
        return tuple(v) + ((-int(n.powers_used),) if self.p.POWER_BRANCH else ())

    def final_vec(self, n: Node) -> tuple:
        """The vector a line is judged on: over the seeds (decision 2) when it placed a seed-dependent type."""
        if n.rv is None:
            v, vs = self.robust_vec(n, self.vec_of(n))
            n.rv = (tuple(v), vs)
        return tuple(n.rv[0])

    def spread(self) -> tuple[float, float]:
        """The seed spread of FW near and FW end: the largest measured over this search's seed evaluations, at least
        SEED_SPREAD_NEAR / SEED_SPREAD_END (round 7 item 6)."""
        # round 8 item 2: the measured spread once a seed evaluation has run (the floors only before)
        if int(self.seed_stats.get("robust_evals", 0) or 0) > 0:
            return (float(self.seed_stats.get("near_spread_max", 0.0) or 0.0),
                    float(self.seed_stats.get("end_spread_max", 0.0) or 0.0))
        return (float(self.p.SEED_SPREAD_NEAR), float(self.p.SEED_SPREAD_END))

    def _may_rise(self, v: Sequence[float]) -> bool:
        """False when an F member dominates ``v`` even with its wealth raised by the seed spread: over the seeds the
        line cannot enter F then (worst lives <= seed 0's, mean wealth <= seed 0's + the spread)."""
        sn, se = self.spread()
        # the robust wealth is the mean of SEED_SAMPLES runs, seed 0's among them: at most seed 0's + (S-1)/S x spread
        k = max(0.0, (float(self.p.SEED_SAMPLES) - 1.0) / max(1.0, float(self.p.SEED_SAMPLES)))
        # round 8 item 2: re-evaluated only when, for every member dominating it, the line is not behind on lives (its
        # worst lives over the seeds cannot rise) and is within the spread on each wealth measure where it is behind
        # (r7b: 19,798 re-evaluations, 19.4M replay ticks against 11.3M of search, no line gained F)
        for x in self.F:
            xv = x["v"]
            if not all(float(a) >= float(b) - 1e-9 for a, b in zip(xv, v)):
                continue
            if float(xv[0]) > float(v[0]) + 1e-9:
                return False
            for i, sp in ((1, sn), (2, se)):
                if float(xv[i]) - float(v[i]) > k * sp + 1e-9:
                    return False
        return True

    def add_F(self, n: Node, seed: str | None = None, found_by: str | None = None) -> bool:
        """Insert an end node into F (False: dominated or equalled by a member). Round 6 decision 2: a line that
        placed a seed-dependent type and whose seed-0 vector is not dominated is judged over the seeds
        (:meth:`robust_vec`). Round 7 item 6: a line whose seed-0 vector is dominated is re-evaluated when it is within
        the seed spread of every member dominating it (the robust vector's lives are at most seed 0's, its mean wealth
        at most seed 0's plus the spread: :meth:`_may_rise`)."""
        v = self.vec_of(n)
        vs = None
        if n.rv is not None:
            v, vs = tuple(n.rv[0]), n.rv[1]
        elif self.seed_types:
            if self._may_rise(v):
                dom0 = any(all(a >= b - 1e-9 for a, b in zip(x["v"], v)) for x in self.F)
                self.seed_stats["reeval_spread"] = self.seed_stats.get("reeval_spread", 0) + int(dom0)
                v0 = v
                v, vs = self.robust_vec(n, v0)
                n.rv = (tuple(v), vs)
                if dom0 and vs is not None and not any(all(a >= b - 1e-9 for a, b in zip(x["v"], v)) for x in self.F):
                    self.seed_stats["gained_F"] = self.seed_stats.get("gained_F", 0) + 1  # in over the seeds only
                if not dom0 and vs is not None and any(all(a >= b - 1e-9 for a, b in zip(x["v"], v)) for x in self.F):
                    self.seed_stats["lost_F"] += 1  # it entered on seed 0 and not over the seeds
        keep = []
        for x in self.F:
            xv = x["v"]
            if all(a >= b - 1e-9 for a, b in zip(xv, v)):
                if all(abs(a - b) <= 1e-9 for a, b in zip(xv, v)):
                    self.c["final_merged"] += 1
                    if seed is None and x.get("seed") is not None and not str(found_by or "").startswith("nbr:"):
                        # the search found the seed's end: kept as found (a neighbourhood replay equal to its seed
                        # is the seed, not a find)
                        x["found_seed"] = x["seed"]
                        x["n"], x["seed"], x["found_by"] = n, None, found_by
                        return True
                else:
                    self.c["final_dominated"] += 1
                    self._pool(n, v)
                return False
            if not all(b >= a - 1e-9 for a, b in zip(xv, v)):
                keep.append(x)
            else:
                self.c["final_dominated"] += 1
                self._pool(x["n"], x["v"])
        keep.append({"n": n, "v": v, "seed": seed, "lives": v[0], "v_seeds": vs, "found_by": found_by})
        self.F = keep
        return True

    def _pool(self, n: Node, v: Sequence[float]) -> None:
        """A dominated end line kept for the carry band (round 4 item 3): the CARRY_POOL best by (lives, FW near +
        FW end), distinct vectors."""
        if not self.p.CARRY_BAND or getattr(n, "dead", False):
            return
        pool = getattr(self, "band_pool", None)
        if pool is None:
            pool = self.band_pool = []
        vv = tuple(round(float(x), 6) for x in v)
        if any(tuple(round(float(x), 6) for x in p_["v"]) == vv for p_ in pool):
            return
        pool.append({"n": n, "v": list(v)})
        if len(pool) > int(self.p.CARRY_POOL) * 2:
            pool.sort(key=lambda p_: (-float(p_["v"][0]), -(float(p_["v"][1]) + float(p_["v"][2]))))
            del pool[int(self.p.CARRY_POOL):]

    def band(self) -> dict[str, Any]:
        """The carry band of the stage (round 4 item 3): the pool's lines within the stage's root bound gap of some
        F member (FW near and FW end; lives within CARRY_BAND_LIVES), least normalised shortfall first, at most
        CARRY_BAND_MAX. Returns the gap, the lines (F-like dicts) and their vectors."""
        out: dict[str, Any] = {"gap": None, "lines": [], "vectors": [], "pool": len(getattr(self, "band_pool", []))}
        if not self.p.CARRY_BAND or not self.F or not self.root_ub:
            return out
        ub_n = max(float(t[1]) for t in self.root_ub)
        ub_e = max(float(t[2]) for t in self.root_ub)
        gn = max(0.0, ub_n - max(float(x["v"][1]) for x in self.F))
        ge = max(0.0, ub_e - max(float(x["v"][2]) for x in self.F))
        out["gap"] = {"near": round(gn, 1), "end": round(ge, 1)}
        def _score(v: Sequence[float]) -> float | None:
            best = None
            for f in self.F:
                fv = f["v"]
                if float(fv[0]) - float(v[0]) > int(self.p.CARRY_BAND_LIVES):
                    continue
                dn, de = float(fv[1]) - float(v[1]), float(fv[2]) - float(v[2])
                if dn > gn + 1e-9 or de > ge + 1e-9:
                    continue
                sc = max(dn / gn if gn > 0 else (0.0 if dn <= 0 else 1e9), de / ge if ge > 0 else (0.0 if de <= 0 else 1e9))
                best = sc if best is None else min(best, sc)
            return best

        cand = []
        for p_ in self.band_pool:
            best = _score(p_["v"])
            if best is not None:
                cand.append((best, p_))
        # the band among itself: a line another band line dominates is not carried (w3b stage r1 carried 137..141
        # lives at one FW)
        def _dom(a: Sequence[float], b: Sequence[float]) -> bool:
            return all(float(x) >= float(y) - 1e-9 for x, y in zip(a[:3], b[:3])) and \
                any(float(x) > float(y) + 1e-9 for x, y in zip(a[:3], b[:3]))

        cand = [t for t in cand if not any(_dom(u[1]["v"], t[1]["v"]) for u in cand if u is not t)]
        cand.sort(key=lambda t: t[0])
        # round 7 item 6: a carried start is judged over the seeds; a band line whose seed-judged vector leaves the
        # band (or that another carried line dominates then) is not carried, the next candidate is tried
        kept: list[dict] = []
        for _sc, p_ in cand:
            if len(kept) >= int(self.p.CARRY_BAND_MAX):
                break
            v = p_["v"]
            if self.seed_types:
                rv = tuple(self.final_vec(p_["n"]))
                if tuple(round(float(x), 6) for x in rv) != tuple(round(float(x), 6) for x in v):
                    self.seed_stats["band_rejudged"] = self.seed_stats.get("band_rejudged", 0) + 1
                    if _score(rv) is None:
                        self.seed_stats["band_dropped_over_seeds"] = \
                            self.seed_stats.get("band_dropped_over_seeds", 0) + 1
                        continue
                    v = rv
            if any(_dom(k["v"], v) for k in kept):
                continue
            kept.append({"n": p_["n"], "v": list(v), "seed": None, "lives": v[0], "band": True})
        for k in kept:
            out["lines"].append(k)
            out["vectors"].append(list(k["v"]))
        return out

    # ---- finished lines ----
    def _finish(self, n: Node) -> None:
        o = n.obs
        cash = float(o.me.cash or 0.0)
        sell = sum(float(t.sell_value or 0.0) for t in _towers(o))
        n.liquid = cash + sell
        n.farm_rate = self.isrc.src.farm_rate(o)
        pay, rounds = self.near
        n.fw = n.liquid + float(o.me.income or 0.0) * pay + n.farm_rate * rounds * float(self.lp.FARM_COLLECT)
        self.c["finished"] += 1
        if n.dead:
            self.c["finished_dead"] += 1
        self.c["dp_sum"] += n.n_dp
        self.c["dp_max"] = max(self.c["dp_max"], n.n_dp)
        n.liquid_c = self.liquid_at(n, self.Tc)
        v = self.vec_of(n)
        if self.bound is not None and self.p.BOUND_CHECK and n.path_ub:  # A-B1: no bound on the path is beaten
            ck = self.checks["BOUND"]
            ck["tried"] += 1
            tol = float(self.p.CHECK_TOL_CASH)
            for k, ub in enumerate(n.path_ub):
                if not any(all(float(tr[i]) >= float(v[i]) - (tol if i in (1, 2) else 1e-9) for i in range(len(v)))
                           for tr in ub):
                    ck["violated"] += 1
                    worst = max(float(v[1]) - max(float(tr[1]) for tr in ub), float(v[2]) - max(float(tr[2]) for tr in ub))
                    ck["worst"] = worst if ck["worst"] is None else max(float(ck["worst"]), worst)
                    if len(ck["violations"]) < 20:
                        ck["violations"].append({"line": n.line, "decision": k, "end": list(v),
                                                 "bound": [list(tr) for tr in ub]})
                    if self.bound_error is None:
                        self.bound_error = {"line": n.line, "decision": k, "end": list(v),
                                            "bound": [list(tr) for tr in ub]}
                    break
        self.add_F(n)

    # ---- the loop ----
    def start_node(self, src: Node | None = None) -> Node:
        """A stage's start node: a clone of the search root (``src`` None), or of an end node of the previous stage
        with its line and policy state carried (its sleep set and seen items are not: a new round)."""
        if src is None:
            n0 = Node(self.root.clone(), [])
            n0.tr = 0 if self.trace_steps else None
            return n0
        n = Node(src.r.clone(), list(src.line), frozenset(), None, src.spend, src.defspend, src.n_dp, src.hist,
                 src.eco)
        n.powers_used, n.tgt, n.tgt_done, n.eco_seen = src.powers_used, src.tgt, src.tgt_done, src.eco_seen
        n.name = src.name
        # round 7 item 1: a start whose line is a prefix of the traced line stays on it (a forced line has no item
        # line: off)
        n.tr = self._trace_of_line(src.line) if src.forced is None else None
        return n

    def run_stage(self, srcs: Sequence[Node] | None, cap_s: float) -> dict[str, Any]:
        """One stage of the window (item 6): with ``SLEEP_DEFENCE`` off and ``INCUMBENT_PASS`` on, a first pass with
        defence sleep on (``INCUMBENT_SHARE`` of the wall) fills F with real lines; the per-pass tables are cleared
        (a capped or differently-slept entry is no proof of its subtree) and the exact pass runs against that F.
        Returns the stage's facts; ``claim`` is ``proved_exact`` (exact pass ended uncapped with defence sleep off),
        ``proved_sleep`` (ended uncapped with defence sleep on) or ``bound_gap``."""
        t0 = time.perf_counter()
        info: dict[str, Any] = {"round": self.j, "starts": len(srcs or ()) or 1, "passes": []}
        if self.p.SEED_NBR and getattr(self, "seed_plans", None):  # round 6 item 2: the seeds' neighbourhoods first
            info["seed_nbr"] = self.seed_neighbourhood(float(cap_s) * 0.2)
        passes = []
        if not self.p.SLEEP_DEFENCE and self.p.INCUMBENT_PASS:
            passes.append(("incumbent", True, float(cap_s) * float(self.p.INCUMBENT_SHARE)))
        passes.append(("exact" if not self.p.SLEEP_DEFENCE else "sleep", bool(self.p.SLEEP_DEFENCE), None))
        claim = "bound_gap"
        for name, sleep_def, share in passes:
            self.sleep_defence = sleep_def
            self.rotate = bool(self.p.INCUMBENT_ROTATE) and name == "incumbent"
            self.sleep_eco = name == "incumbent" or bool(self.p.SLEEP_ECO_EXACT)
            self.sleep_sends = name == "incumbent" or bool(self.p.SLEEP_SENDS_EXACT)
            self.d2, self.tt_exact, self.tt_group, self.leaf_seen = {}, {}, {}, {}
            self.capped = False
            n0, cut0 = self.c["nodes"], self.c["set_cut"]
            left = float(cap_s) - (time.perf_counter() - t0)
            self.run(srcs, left if share is None else min(left, share))
            ok = not (self.capped or self.node_capped or self.bound_error is not None or self.c["set_cut"] > cut0)
            info["passes"].append({"pass": name, "defence_sleeps": sleep_def, "nodes": self.c["nodes"] - n0,
                                   "capped": self.capped, "set_cut": self.c["set_cut"] - cut0, "ended": ok,
                                   "F": len(self.F), "wall_s": round(time.perf_counter() - t0, 1)})
            if name != "incumbent":
                claim = ("proved_exact" if not sleep_def else "proved_sleep") if ok else "bound_gap"
        eco_m1 = [v for v in self.checks["M1"]["violations"] if str(v.get("item", "")).startswith(("place:", "up:"))
                  and not self._is_defence_key(str(v.get("item", "")))]
        if claim == "proved_exact" and eco_m1:
            claim = "proved_with_eco_sleep_violation"
        info["claim"] = claim
        info["F"] = [list(x["v"]) for x in self.F]
        info["F_found_by"] = [x.get("found_by") or (f"seed:{x['seed']}" if x.get("seed") else "search") for x in self.F]
        self.sleep_defence = bool(self.p.SLEEP_DEFENCE)
        self.rotate = False
        self.sleep_eco = True
        self.sleep_sends = True
        return info

    def _is_defence_key(self, key: str) -> bool:
        t = key.split(":", 1)[-1].split("@", 1)[0]
        return t not in self.isrc.eco

    def run(self, srcs: Sequence[Node] | None = None, cap_s: float | None = None) -> None:
        """The DFS of the current stage from each start in turn (``srcs``: end nodes of the previous stage, each
        cloned by :meth:`start_node`; default the search root), each given an equal share of the wall left
        (``cap_s``, default the search's cap from ``t0``); F is shared."""
        starts = [self.start_node(x) for x in srcs] if srcs else [self.start_node()]
        t_begin = time.perf_counter()
        total = (float(self.cap_s) - (t_begin - self.t0)) if cap_s is None else float(cap_s)
        self.open_nodes = 0
        self.open_ubs = []
        self.root_ub = None
        for k, root in enumerate(starts):
            share = max(1.0, (total - (time.perf_counter() - t_begin)) / max(1, len(starts) - k))
            self._run_one(root, time.perf_counter() + share, k == 0)
            if self.bound_error is not None or self.node_capped:
                break

    def _run_one(self, root: Node, deadline: float, first: bool) -> None:
        self._observe(root)
        if self.bound is not None:
            self.bound.L0 = max(0, int(root.r.lives(self.me)))
        if self.policy is not None:
            root.waves = self.policy.wave_ticks(self, root)
            if root.waves and int(root.waves[0]) <= int(root.r.tick):
                root.waves.pop(0)
                root.at_wave = True
        root.offer = self._offer(root)
        # round 6 item 2: the incumbent pass keeps one DFS stack per lives band (lives lost in the stage: 0, 1-5,
        # 6-20, more) and takes one child from each non-empty band in turn, so a line that keeps its lives gets
        # depth beside one that sells its defence; the other passes: one stack (plain DFS)
        rot = bool(getattr(self, "rotate", False))
        L0 = max(0, int(root.r.lives(self.me)))
        buckets: dict[int, list[_Frame]] = {}

        def band_of(nd: Node) -> list[_Frame]:
            lost = L0 - max(0, int(nd.r.lives(self.me)))
            b = 0 if lost <= 0 else 1 if lost <= 5 else 2 if lost <= 20 else 3
            return buckets.setdefault(b, [])

        stack: list[_Frame] = []
        self._enter(root, band_of(root) if rot else stack)
        turn = 0
        while True:
            if rot:
                live = sorted(k for k, v in buckets.items() if v)
                if not live:
                    break
                stack = buckets[live[turn % len(live)]]
                turn += 1
            elif not stack:
                break
            if time.perf_counter() > deadline:
                self.capped = True
                break
            if self.bound_error is not None:  # A-B1: a bound bug is a defect, the search stops
                break
            if self.c["nodes"] >= int(self.p.MAX_NODES):
                self.node_capped = True
                break
            fr = stack[-1]
            if fr.i >= len(fr.subsets):
                stack.pop()
                continue
            C = fr.subsets[fr.i]
            fr.i += 1
            last = fr.i >= len(fr.subsets)
            ch = self._child(fr.node, C, reuse=(last and not C))
            if last:
                stack.pop()  # the parent's rollout is the last child's (or no longer needed)
            if ch is None:
                continue
            if ch.merged_leaf:
                continue
            if ch.done:
                self._finish(ch)
                continue
            self._enter(ch, band_of(ch) if rot else stack)
            if self.c["nodes"] % 2000 == 0:
                print(f"nodes {self.c['nodes']} stack {len(stack)} finished {self.c['finished']} frontier "
                      f"{len(self.F)} ticks {self.c['step_ticks']} tt {len(self.tt_exact)} "
                      f"wall {time.perf_counter() - self.t0:.0f} s", flush=True)
        left_frames = [f for b in buckets.values() for f in b] if rot else stack
        if rot:
            self.c["rotate_turns"] = self.c.get("rotate_turns", 0) + turn
            self.c["rotate_bands_open"] = {str(k): len(v) for k, v in buckets.items()}
        self.open_nodes += sum(len(f.subsets) - f.i for f in left_frames)
        self.open_ubs += [f.node.path_ub[-1] for f in left_frames if f.i < len(f.subsets) and f.node.path_ub]
        if root.path_ub:
            ub = root.path_ub[0]
            self.root_ub = ub if self.root_ub is None else list(self.root_ub) + list(ub)

    # ---- forced lines (brief S1 item 8: replayed with all their own actions, prefixes not expanded) ----
    def forced(self, name: str, rows: Sequence[tuple]) -> Node:
        c = self.root.clone()
        for at, rnd, _s, _q, a in rows:
            if int(rnd) <= self.j:
                c.submit(self.me, self._seed_act(a), at_tick=max(int(at), int(c.tick)))
        n = Node(c, [])
        n.forced, n.name = list(rows), name
        s0 = self.c["step_ticks"]
        self._step(n, 40000)
        self._move_ticks(s0, "forced_ticks")
        if not self._ended(n):
            n.done, n.T = True, int(c.tick)
        self._observe(n)
        self.forced_done[name] = n
        return n

    # ---- item 1 (2026-11-13): is a recorded line inside the search space? ----
    def record_replay(self, rows: Sequence[tuple]) -> tuple[Node, dict[int, tuple[str, float, float]]]:
        """The rows replayed on a clone of the root at their own ticks, stepping row to row, and the map of the
        replay's tower ids to the (type, x, y) placed (the rows' UpgradeTower / SellTower / SetTargeting ids are this
        replay's ids: the same actions at the same ticks on the same root)."""
        c = self.root.clone()
        n = Node(c, [])
        ids: dict[int, tuple[str, float, float]] = {}
        pend: list[tuple[str, float, float]] = []
        s0 = self.c["step_ticks"]
        todo = sorted((x for x in rows if int(x[1]) <= self.j), key=lambda x: (int(x[0]), int(x[3])))
        k = 0
        drops: list[list[int]] = []  # round 4 item 5: (tick, lives) at each poll where our lives fell
        lv = max(0, int(c.lives(self.me)))
        while True:
            tick = int(c.tick)
            while k < len(todo) and int(todo[k][0]) <= tick:
                a = todo[k][4]
                c.submit(self.me, a, at_tick=tick)
                if type(a).__name__ == "PlaceTower":
                    pend.append((str(a.tower), float(a.x), float(a.y)))
                k += 1
            nxt = int(todo[k][0]) if k < len(todo) else tick + 40000
            ran = self._step(n, max(1, min(nxt - tick, 60)))
            self._observe(n)
            lv2 = max(0, int(c.lives(self.me)))
            if lv2 < lv:
                drops.append([int(c.tick), lv2, int(c.round)])
            lv = lv2
            for tv in _towers(n.obs):
                if int(tv.id) not in ids:
                    best = min(pend, key=lambda p: (p[0] != str(tv.type_name),
                                                    (p[1] - float(tv.x)) ** 2 + (p[2] - float(tv.y)) ** 2),
                               default=None)
                    if best is not None and best[0] == str(tv.type_name):
                        ids[int(tv.id)] = best
                        pend.remove(best)
            if self._ended(n) or ran <= 0:
                if not n.done:
                    n.done, n.T = True, int(c.tick)
                break
        self._observe(n)
        self._move_ticks(s0, "forced_ticks")
        n.life_drops = drops
        return n, ids

    def _next_decision(self, n: Node, off: Sequence[Any]) -> int:
        """The tick of the next decision point of ``n`` if nothing is bought now (a probe on a clone): the first
        poll with an affordable item not affordable now, or a field point; the window's end else."""
        x = Node(n.r.clone(), [])
        x.obs = n.obs
        x.fsig = n.fsig
        seen = frozenset(i.key for i in off)
        s0 = self.c["step_ticks"]
        try:
            while True:
                ran = self._step(x, self._chunk(x))
                if self._ended(x) or ran <= 0:
                    return int(x.r.tick) + 1
                self._observe(x)
                fs = self._fsig(x.obs)
                fp = bool(fs - x.fsig) and bool(self.p.FIELD_POINTS or self.p.TARGET_CHANGES)
                x.fsig = self._fsig_keep(x.fsig, fs)
                if fp:
                    return int(x.r.tick)
                cash = float(x.obs.me.cash or 0.0)
                its = self.isrc.items_for(x.obs, x.r, int(x.r.round))
                if any(i.cost <= cash + 1e-6 and i.key not in seen and i.kind != "eco" for i in its):
                    return int(x.r.tick)
        finally:
            self._move_ticks(s0, "forced_ticks")

    def covers(self, rows: Sequence[tuple], ids: Mapping[int, tuple[str, float, float]],
               mode: str = "poll") -> dict[str, Any]:
        """The rows translated into the search's own items and replayed through the search's submit path from the
        root: ``mode`` "poll" submits each row at the first poll (``_chunk``) at or after its tick, "exact" at its
        tick. Per row: the item it maps to (``exact``: the item at the pro's own spot; ``class``: the spot class
        holding the pro's spot; ``stream``: an eco mode of the send's set; ``policy``: a free move the policy makes)
        or the hole (no item), and the action submitted (the item's, else the raw action so the line goes on).
        Returns the moves, the holes by class, the end node and its vector."""
        import dataclasses

        from ladder_lib.items import spot_id

        c = self.root.clone()
        n = Node(c, [])
        self._observe(n)
        src = self.isrc.src
        groups = getattr(src, "spot_classes", None) or {}
        # pickups are the policy's (every pickup collected at every poll): not moves of the line
        todo = sorted((x for x in rows if int(x[1]) <= self.j
                       and type(x[4]).__name__ not in ("CollectAt", "HoverCollect", "CollectIds")),
                      key=lambda x: (int(x[0]), int(x[3])))
        my_of: dict[int, tuple[str, float, float]] = {}  # the pro's tower id -> our (type, x, y) placed for it
        placed_at: dict[int, int] = {}  # the pro's tower id -> the tick we placed it
        moves: list[dict[str, Any]] = []
        holes: dict[str, int] = {}
        excluded: dict[str, int] = {}
        line: list = []
        s0 = self.c["step_ticks"]
        k = 0

        def our_tower(ptid: int) -> Any:
            sp = my_of.get(int(ptid))
            if sp is None:
                return None
            for tv in _towers(n.obs):
                t, x, y = self.isrc.spot_of(tv)
                if t == sp[0] and abs(x - sp[1]) <= 1.0 and abs(y - sp[2]) <= 1.0:
                    return tv
            return None

        carry: list = []
        first = True
        landing = False
        done_now: list = []
        while True:
            tick = int(c.tick)
            due = carry
            carry = []
            while k < len(todo) and int(todo[k][0]) <= tick:
                due.append(todo[k])
                k += 1
            dec_off = None
            if mode == "search":
                # the search's own decision points: the root, a new affordable item (not in the seen set of the
                # last decision), a field point (a new bloon class on our field), the landing of a purchase
                fs = self._fsig(n.obs)
                new = fs - n.fsig
                fp = bool(new) and bool(self.p.FIELD_POINTS or self.p.TARGET_CHANGES)
                n.fsig = self._fsig_keep(n.fsig, fs)
                n.at_field = fp  # the targeting change items exist at field points only (as in advance)
                if fp:
                    n.seen = frozenset(k_ for k_ in n.seen if not self._is_defence_key(k_)
                                       or not k_.startswith(("place:", "up:")))
                    if self.p.TARGET_CHANGES and any(e[0] == "rng" for e in new):
                        n.seen = frozenset(k_ for k_ in n.seen if not k_.startswith("tgt:"))
                dec_off = self._offer(n)
                newi = any(i.key not in n.seen and (i.kind != "eco" or i.key not in n.eco_seen) for i in dec_off)
                if not (first or fp or newi):
                    carry = due
                    due = []
                    dec_off = None
                else:
                    self.c["covers_decisions"] = self.c.get("covers_decisions", 0) + 1
                    # the latest decision point at or before each pro move: the rows due before the next decision
                    # point the line would reach without buying are taken here (earlier than the pro)
                    t_next = self._next_decision(n, dec_off)
                    while k < len(todo) and int(todo[k][0]) < t_next:
                        due.append(todo[k])
                        k += 1
            first = False
            landing = False
            if due:
                its = self._items(n)
                byk = {i.key: i for i in its}
                done_now = []
                cash_avail = float(n.obs.me.cash or 0.0)
                acted: set[int] = set()  # round 8: the towers with an action in this step (one action a tower a set)
                for row in due:
                    at, rnd, _sl, _q, a = row
                    nm = type(a).__name__
                    if nm != "PlaceTower" and getattr(a, "tower_id", None) is not None and \
                            int(a.tower_id) in my_of and our_tower(int(a.tower_id)) is None and \
                            placed_at.get(int(a.tower_id), -1) >= tick - int(self.p.LAND_TICKS):
                        carry.append(row)  # the tower placed for it is landing: at the next step
                        continue
                    if nm in ("UpgradeTower", "SellTower", "SetTargeting") and int(a.tower_id) in acted:
                        # round 8: a second action on one tower in one step is not a set of the search (one action a
                        # tower; two tiers at once were both read as the first tier): at the next step (its landing)
                        carry.append(row)
                        continue
                    if nm == "SetTargeting":
                        # round 8: a later targeting row of the tower supersedes a deferred earlier one (the deferred
                        # one changed no target while it stood; taking it later reversed the rows' order: DUAATBU r2,
                        # Strong at 1258 then First at 1407 became First at 620 then Strong at 1772, 14 lives)
                        sup = [r_ for r_ in carry if type(r_[4]).__name__ == "SetTargeting"
                               and int(r_[4].tower_id) == int(a.tower_id) and int(r_[0]) <= int(at)]
                        if sup:
                            carry[:] = [r_ for r_ in carry if not any(r_ is s_ for s_ in sup)]
                            self.c["covers_tgt_superseded"] = self.c.get("covers_tgt_superseded", 0) + len(sup)
                    if nm == "SetTargeting" and mode == "search" and self.p.TARGET_CHANGES and \
                            self.policy is not None and int(a.tower_id) in my_of:
                        tv0 = our_tower(int(a.tower_id))
                        pt0 = placed_at.get(int(a.tower_id), -10 ** 9)
                        late = tick - pt0 > int(self.p.POLL_TICKS) + int(self.p.LAND_TICKS)
                        if tv0 is not None and late and str(tv0.targeting) != str(a.mode):
                            pk = self.policy.picks(tv0, getattr(n.obs.my_board, "bloons", None) or ())
                            if not pk or pk.get(str(a.mode)) == pk.get(str(tv0.targeting)):
                                # the change shoots the same bloon now (or none is in range): equal to making it at
                                # the first point the choice matters, where the search offers it (round 4 item 2)
                                carry.append(row)
                                self.c["covers_tgt_deferred"] = self.c.get("covers_tgt_deferred", 0) + 1
                                continue
                    done_now.append(row)
                    mv: dict[str, Any] = {"tick": int(at), "at": tick, "round": int(rnd), "act": _act_s(a),
                                          "how": None, "item": None, "hole": None}
                    acts: tuple = (a,)
                    map_ptid = None
                    if nm == "PlaceTower":
                        t, x, y = str(a.tower), float(a.x), float(a.y)
                        ex = byk.get(f"place:{t}@{spot_id(x, y)}")
                        if t not in src.place_types:
                            mv["hole"] = "tower type not in the loadout"
                        elif ex is not None:
                            mv["how"], mv["item"], acts = "exact", ex.key, ex.actions()
                        else:
                            cls = None
                            for g in groups.get(t, ()):
                                if any(abs(mx - x) <= 6.0 and abs(my - y) <= 6.0 for mx, my in g):
                                    cls = g
                                    break
                            it = None
                            if cls is not None:
                                for mx, my in cls:
                                    it = byk.get(f"place:{t}@{spot_id(mx, my)}")
                                    if it is not None:
                                        break
                            if it is not None:
                                mv["how"], mv["item"], acts = "class", it.key, it.actions()
                            else:
                                mv["hole"] = "placement spot in no kept class" if cls is None else \
                                    "class has no free member (blocked or unaffordable)"
                        sp = None
                        if mv["item"] is not None:
                            pa = acts[0]
                            sp = (t, float(pa.x), float(pa.y))
                        else:
                            sp = (t, x, y)
                        # the pro's id of this tower: the record replay's tower placed at the pro's spot
                        for ptid, (pt, px, py) in ids.items():
                            if pt == t and abs(px - x) <= 0.5 and abs(py - y) <= 0.5 and ptid not in my_of:
                                map_ptid = (ptid, self.isrc.spot_of(_Pt(*sp)))
                                break
                    elif nm in ("UpgradeTower", "SellTower", "SetTargeting", "UseAbility", "SetAimPoint",
                                "WithdrawBank", "TowerCommand"):
                        tv = our_tower(int(a.tower_id))
                        if tv is None:
                            mv["hole"] = "the tower is not standing on the translated line"
                            mv["why"] = {"pro_tid": int(a.tower_id), "mapped": my_of.get(int(a.tower_id)),
                                         "in_record": ids.get(int(a.tower_id)),
                                         "placed_at": placed_at.get(int(a.tower_id))}
                            acts = ()
                        elif nm in ("SetAimPoint", "WithdrawBank", "TowerCommand"):
                            mv["hole"] = f"{nm}: no item class"
                            acts = (dataclasses.replace(a, tower_id=int(tv.id)),)
                        else:
                            sp = self.isrc.spot_of(tv)
                            sid = spot_id(sp[1], sp[2])
                            if nm == "UpgradeTower":
                                tiers = [int(tv.p1), int(tv.p2)]
                                tiers[int(a.path)] += 1
                                key = f"up:{tv.type_name}@{sid}->{tiers[0]}{tiers[1]}"
                                it = byk.get(key)
                                if it is not None:
                                    mv["how"], mv["item"], acts = "exact", key, it.actions()
                                else:
                                    mv["hole"] = "upgrade not offered (price / legality)"
                                    acts = (dataclasses.replace(a, tower_id=int(tv.id)),)
                            elif nm == "SellTower":
                                key = f"sell:{tv.type_name}@{sid}"
                                it = byk.get(key)
                                if it is not None:
                                    mv["how"], mv["item"], acts = "exact", key, it.actions()
                                else:
                                    mv["hole"] = ("sell before SELL_FROM_ROUND" if int(n.r.round) <
                                                  int(self.p.SELL_FROM_ROUND) else "sell not offered")
                                    acts = (dataclasses.replace(a, tower_id=int(tv.id)),)
                            elif nm == "SetTargeting":
                                pt = placed_at.get(int(a.tower_id), -10 ** 9)
                                br = set(str(x_) for x_ in (self.p.TARGET_BRANCH or ()))
                                at_place = tick - pt <= int(self.p.POLL_TICKS) + int(self.p.LAND_TICKS)
                                if at_place and ("all" in br or str(tv.type_name) in br):
                                    mv["how"] = "place variant (TARGET_BRANCH)"
                                elif not at_place and self.p.TARGET_CHANGES:
                                    key = f"tgt:{tv.type_name}@{sid}/{a.mode}"
                                    if key in byk or str(tv.targeting) == str(a.mode):
                                        mv["how"], mv["item"] = "targeting change item (TARGET_CHANGES)", \
                                            (key if key in byk else None)
                                    else:
                                        mv["hole"] = ("targeting change: no item at this point (not a field point, "
                                                      "or no bloon in the tower's range)")
                                else:
                                    mv["hole"] = ("targeting at placement: TARGET_BRANCH off for the type" if at_place
                                                  else "targeting change after placement")
                                acts = (dataclasses.replace(a, tower_id=int(tv.id)),)
                            else:
                                mv["how"] = "policy (ABILITY_RULE)" if not self.p.ABILITY_BRANCH else \
                                    "ability item (ABILITY_BRANCH, wave ticks)"
                                acts = (dataclasses.replace(a, tower_id=int(tv.id)),)
                    elif nm == "SendBloons":
                        st = [i for i in its if i.kind == "eco" and str(i.key).startswith(f"eco:{a.bloonset}/")]
                        cnt = [i for i in its if i.kind == "eco" and str(i.key) == f"send:{a.bloonset}x1"]
                        if cnt:
                            # round 8: the sends of one set taken at one decision form one count item (the line
                            # below joins them: send:<set>x<n>)
                            mv["how"], mv["item"] = "count item (ECO_COUNTS)", cnt[0].key
                        elif st:
                            mv["how"], mv["item"] = "stream (eco mode of the set; count not exact)", st[0].key
                        else:
                            so = next((x_ for x_ in (n.obs.send_menu or ()) if str(x_.bloonset) == str(a.bloonset)),
                                      None)
                            mv["hole"] = ("send set not an eco item (income change <= 0: a rush)"
                                          if so is not None and float(so.income_change) <= 0.0 else
                                          "send not unlocked in the observation at that poll"
                                          if so is not None and not so.unlocked else
                                          "send set not among the ECO_SETS offered")
                    elif nm == "ActivatePower" and f"power:{str(a.power).split('_', 1)[-1]}" in byk:
                        # round 8: the loadout's economy / sabotage powers are items (ECO_POWER_ITEMS)
                        mv["how"], mv["item"] = "power item (ECO_POWER_ITEMS)", f"power:{str(a.power).split('_', 1)[-1]}"
                    elif nm == "ActivatePower":
                        mv["how" if self.p.POWER_BRANCH else "hole"] = \
                            "power item (POWER_BRANCH, wave ticks only)" if self.p.POWER_BRANCH else \
                            ("power: not usable at this decision (global lock, his Power Lock, no use left) or not an "
                             "economy / sabotage power, POWER_BRANCH off")
                    else:
                        mv["hole"] = f"{nm}: no item class"
                    it_ = byk.get(mv["item"]) if mv["item"] else None
                    if mode == "search" and int(at) > tick and \
                            ((it_ is not None and it_.cost > cash_avail + 1e-6) or (it_ is None and mv["hole"])):
                        carry.append(row)  # taken early only when affordable now; else at its own time
                        done_now.pop()
                        continue
                    if it_ is not None:
                        cash_avail -= max(0.0, float(it_.cost))
                    if map_ptid is not None:  # the pro's id of this tower: the one we place now for it
                        my_of[map_ptid[0]] = map_ptid[1]
                        placed_at[map_ptid[0]] = tick
                    if mv["hole"] and str(mv["hole"]).startswith(KNOWN_EXCLUSIONS):
                        # round 4: a known exclusion (Heli manual control: the bot uses no manual aim), not a hole
                        mv["excluded"], mv["hole"] = mv["hole"], None
                        excluded[mv["excluded"]] = excluded.get(mv["excluded"], 0) + 1
                    if mv["hole"]:
                        holes[mv["hole"]] = holes.get(mv["hole"], 0) + 1
                    for act in acts:
                        c.submit(self.me, act, at_tick=tick)
                    moves.append(mv)
                    if nm in ("UpgradeTower", "SellTower", "SetTargeting") and mv["item"]:
                        acted.add(int(a.tower_id))
                if done_now:
                    keys_ = [m["item"] or ("HOLE " + str(m["act"])) for m in moves[-len(done_now):]]
                    sends_: dict[str, int] = {}
                    for k_ in keys_:
                        if str(k_).startswith("send:") and str(k_).endswith("x1"):
                            sends_[k_[:-2]] = sends_.get(k_[:-2], 0) + 1
                    keys_ = [k_ for k_ in keys_ if not (str(k_).startswith("send:") and str(k_).endswith("x1"))] + \
                        [f"{b_}x{c_}" for b_, c_ in sends_.items()]
                    line.append([tick, keys_, 0.0])
                    landing = True
            if dec_off is not None:  # the seen set of this decision (as the search's child would carry it)
                taken = {m["item"] for m in moves[-len(done_now):]} if due and done_now else set()
                cash_left = float(n.obs.me.cash or 0.0) - sum(i.cost for i in dec_off if i.key in taken)
                n.seen = frozenset(i.key for i in dec_off if i.key not in taken and i.cost <= cash_left + 1e-6)
                n.eco_seen = n.eco_seen | frozenset(i.key for i in dec_off if i.kind == "eco")
            if mode == "exact":
                nxt = int(todo[k][0]) if k < len(todo) else tick + 40000
                step = max(1, min(nxt - tick, self._chunk(n)))
            else:
                step = self._chunk(n)
            if (carry and mode != "search") or landing:
                step = int(self.p.LAND_TICKS)
            ran = self._step(n, step)
            ended = self._ended(n)
            self._observe(n)
            if ended or ran <= 0:
                if not n.done:
                    n.done, n.T = True, int(c.tick)
                break
            self._collect(n)
            self._policy(n)
        n.line = line
        self._move_ticks(s0, "forced_ticks")
        left_rows = list(carry) + list(todo[k:])
        if left_rows:
            for at, rnd, _sl, _q, a in left_rows:
                if type(a).__name__ == "TowerCommand":  # a known exclusion wherever it falls
                    ek = "TowerCommand: no item class"
                    excluded[ek] = excluded.get(ek, 0) + 1
                    moves.append({"tick": int(at), "at": None, "round": int(rnd), "act": _act_s(a), "how": None,
                                  "item": None, "hole": None, "excluded": ek})
                    continue
                hk = ("targeting change carried to the window end: no decision point where it changes the tower's "
                      "next target" if type(a).__name__ == "SetTargeting" else
                      "no decision point of the search at or after the move before the window end")
                holes[hk] = holes.get(hk, 0) + 1
                moves.append({"tick": int(at), "at": None, "round": int(rnd), "act": _act_s(a), "how": None,
                              "item": None, "hole": hk})
        delays = [int(m["at"]) - int(m["tick"]) for m in moves if m["at"] is not None]
        return {"mode": mode, "moves": moves, "holes": holes, "excluded": excluded, "n_moves": len(moves),
                "delay_max": max(delays, default=0), "delay_mean": round(sum(delays) / max(1, len(delays)), 1),
                "n_holes": sum(holes.values()), "node": n, "vector": list(self.vec_of(n)),
                "lives": max(0, int(n.r.lives(self.me)))}

    # ---- the greedy seed lines (§6.4) ----
    def seed_neighbourhood(self, cap_s: float) -> dict[str, Any]:
        """Round 6 item 2: before the open list, each seed plan of the stage (``self.seed_plans``: the greedy
        lines' plans, the item lines of P and the other recordings) is replayed with one step moved (not before its
        bought tick + ``SEED_NBR_SHIFT``; a poll seed's steps keep their own ticks, shifted both ways) or one step
        replaced by another item of its kind offered when it was bought (same tower type first, at most
        ``SEED_NBR_SUBS``); each a finished line of the search (``found_by`` ``nbr:<seed>``)."""
        t0 = time.perf_counter()
        out: dict[str, Any] = {"plans": {}, "lines": 0, "kept": 0, "capped": False}
        done = 0
        for name, (plan, tm0) in list(getattr(self, "seed_plans", {}).items()):
            if not plan:
                continue
            alts: dict[int, list[str]] = {}
            bought: dict[int, int] = {}
            self.greedy(plan, tm0, alts, bought)  # the seed again, with its alternatives and bought ticks
            variants: list[tuple[str, list, list]] = []
            for i in range(len(plan)):
                base_t = (tm0[i] if tm0 is not None else None)
                for sh in tuple(self.p.SEED_NBR_SHIFT):
                    ref = base_t if base_t is not None else bought.get(i)
                    if ref is None or (base_t is None and int(sh) <= 0):
                        continue
                    tm = list(tm0) if tm0 is not None else [None] * len(plan)
                    tm[i] = max(0, int(ref) + int(sh))
                    variants.append((f"t{i}{int(sh):+d}", list(plan), tm))
                a_ = list(alts.get(i, []))
                ty = None
                if not isinstance(plan[i], str):
                    ty = str(plan[i][1].tower)
                elif str(plan[i]).startswith("place:"):
                    ty = str(plan[i]).split(":", 1)[1].split("@", 1)[0]
                a_.sort(key=lambda k: 0 if ty and str(k).startswith(f"place:{ty}@") else 1)
                for alt in a_[:int(self.p.SEED_NBR_SUBS)]:
                    pl2 = list(plan)
                    pl2[i] = alt
                    variants.append((f"s{i}:{alt}", pl2, list(tm0) if tm0 is not None else None))
            kept = 0
            for vname, pl2, tm in variants:
                if done >= int(self.p.SEED_NBR_MAX) or time.perf_counter() - t0 > float(cap_s):
                    out["capped"] = True
                    break
                gn = self.greedy(pl2, tm)
                done += 1
                if self.add_F(gn, seed=None, found_by=f"nbr:{name}:{vname}"):
                    kept += 1
            out["plans"][name] = {"steps": len(plan), "variants": len(variants), "kept": kept}
            out["kept"] += kept
            if out["capped"]:
                break
        out["lines"] = done
        out["wall_s"] = round(time.perf_counter() - t0, 1)
        return out

    def greedy(self, plan: Sequence[Any], t_min: Sequence[int | None] | None = None,
               alts: dict[int, list[str]] | None = None, bought: dict[int, int] | None = None) -> Node:
        """The plan's items (item keys, in order) each bought as soon as it is offered and affordable, then the eco
        stream on (the best offered eco set, no protected item) for the rest of the window; bananas collected and
        the policies applied at every poll. An item of the plan never offered (its spot taken) is dropped and
        listed in ``self.greedy_dropped``."""
        from ladder_lib.items import submit_order

        s0 = self.c["step_ticks"]
        n = Node(self.root.clone(), [])
        self._observe(n)
        todo = list(plan)
        idx = list(range(len(todo)))  # round 6 item 2: each todo entry's index in the plan
        tmin = list(t_min) if t_min is not None else [None] * len(todo)
        bought_last = False
        drop = getattr(self, "greedy_dropped", None)
        if drop is None:
            drop = self.greedy_dropped = []

        def _kind(k: Any) -> str:
            return "place" if not isinstance(k, str) else str(k).split(":", 1)[0]

        while True:
            its = self.isrc.items_for(n.obs, n.r, int(n.r.round))
            byk = {i.key: i for i in its}
            cash = float(n.obs.me.cash or 0.0)
            C: list[Any] = []
            while todo:
                if tmin[idx[0]] is not None and int(n.r.tick) < int(tmin[idx[0]]):
                    break  # a timing variant: not before its tick
                if alts is not None:  # the offered items of the step's kind when it is bought (substitutions)
                    alts.setdefault(idx[0], [i.key for i in its if i.key.split(":", 1)[0] == _kind(todo[0])
                                             and i.key != todo[0] and not i.key.startswith("act:")])
                if not isinstance(todo[0], str):  # ("act", action, price): the pro's placement (no frontier)
                    _k, act, price = todo[0]
                    if price > cash - sum(c.cost for c in C) + 1e-6:
                        break
                    from ladder_lib.items import Item

                    C.append(Item(f"act:{act}", "place", float(price), (act,), True, (0, f"act:{act}"),
                                  (str(act.tower), float(act.x), float(act.y))))
                    if bought is not None:
                        bought[idx[0]] = int(n.r.tick)
                    todo.pop(0)
                    idx.pop(0)
                    continue
                it = byk.get(todo[0])
                if it is None:
                    if bought_last:
                        break  # an up of a tower that is landing: offered at the next poll
                    drop.append(todo.pop(0))
                    idx.pop(0)
                    continue
                if it.cost > cash - sum(c.cost for c in C) + 1e-6 or not self.isrc.compatible(C + [it]):
                    break
                C.append(it)
                if bought is not None:
                    bought[idx[0]] = int(n.r.tick)
                todo.pop(0)
                idx.pop(0)
            if not todo and n.eco is None and self.policy is not None:
                offered = self.policy._eco_sets(n.obs)
                if offered:
                    n.eco = (str(offered[0].bloonset), None, 0.0, None)
            tick = int(n.r.tick)
            if C:
                for it in submit_order(C):
                    for act in it.actions():
                        n.r.submit(self.me, self._seed_act(act), at_tick=tick)
                n.line = n.line + [[tick, sorted(i.key for i in C), round(sum(i.cost for i in C), 1)]]
                n.spend += sum(i.cost for i in C)
                n.defspend += sum(i.cost for i in C if i.defence)
            bought_last = bool(C)
            ran = self._step(n, int(self.p.LAND_TICKS) if C else self._chunk(n))
            ended = self._ended(n)
            self._observe(n)
            if ended or ran <= 0:
                if not n.done:
                    n.done, n.T = True, int(n.r.tick)
                break
            self._collect(n)
            self._policy(n)
        n.name = "greedy"
        self._move_ticks(s0, "seed_ticks")
        return n


def _line_plan(line: Sequence[Any]) -> tuple[list[str], list[int | None]]:
    """A line's steps as a greedy plan (round 6 item 2): its item keys in order, each not before its own tick."""
    plan: list[str] = []
    tm: list[int | None] = []
    for st_ in line or ():
        t_, keys = int(st_[0]), st_[1]
        for k in keys:
            plan.append(str(k))
            tm.append(t_)
    return plan, tm


def _plan_keys(keys: Sequence[str]) -> list[str]:
    """The frontier's keys (``place:T@sid``, ``up:T@sid/p<path>t<tier>``, places first, tiers in order) as item
    keys (``up:T@sid-><p1><p2>``, the tiers after each upgrade in that order)."""
    tiers: dict[str, list[int]] = {}
    out: list[str] = []
    for k in keys:
        if k.startswith("place:"):
            out.append(k)
            tiers.setdefault(k[len("place:"):], [0, 0])
        elif k.startswith("up:"):
            ts, _, pt = k[len("up:"):].rpartition("/")
            path = int(pt[1])
            a = tiers.setdefault(ts, [0, 0])
            a[path] += 1
            out.append(f"up:{ts}->{a[0]}{a[1]}")
    return out


# ------------------------------------------------------------------------------------------------------------------
# one search
# ------------------------------------------------------------------------------------------------------------------
def search2_round(fixture: Mapping[str, Any], version: Mapping[str, Any], j: int, loadout: str, p2: Any,
                  out_dir: Path, tier: str = LADDER_TIER, cap_s: float | None = None, tag: str = "",
                  engine: str | None = None, drill_from: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The whole S1 search of one fixture and round (module docstring); the result dict is also written.

    Round 8 item 3: ``drill_from`` (a stored result's ``best_line``: its accepted inputs and placement keys) builds the
    search's own root (the record clock, his rows), replays the line to T(j+1) and returns the drill's start
    (``drill_root`` and what the drills need) instead of searching."""
    import dataclasses

    from ladder_lib.atoms import AtomSource
    from ladder_lib.game import safe, write_json
    from ladder_lib.items import ItemSource
    from ladder_lib.params import LadderParams, ref_dir
    from ladder_lib.params2 import BUILT_S1, BUILT_S2
    from ladder_lib.ref import load_ref
    from ladder_lib.search import _act_str, _p_row, _round_robin, _snap_of, dominates, pareto, pro_line, \
        replay_main, score_line
    from ladder_lib.table import Context, judge_fixture

    t0 = time.perf_counter()
    j = int(j)
    lp = dataclasses.replace(LadderParams(), TARGETING_ATOMS=False, ABILITY_ATOMS=False, POWER_ATOMS=False,
                             SELL_FROM_ROUND=int(p2.SELL_FROM_ROUND))
    fid = str(fixture["fid"])
    sf = safe(fid)
    sdir = Path(out_dir) / "search2"
    suffix = f".{tag}" if tag else ""
    res: dict[str, Any] = {"schema": SCHEMA, "fid": fid, "version": version.get("id"), "round": j,
                           "loadout": loadout, "tier": tier, "tag": tag, "engine": engine, "params": p2.to_dict(),
                           "ladder_params": lp.to_dict()}
    # item 2 (2026-11-13): the window is rounds rr..j; rr = 1 (WINDOW_FROM_ROUND1, the ladder's question: the best
    # line from the start of round 1 through round j with the same sends received), else rr = j (the bot's own
    # position at T(j), as s4r3b: a start worse than P's cannot reach P)
    rr = 1 if (p2.WINDOW_FROM_ROUND1 and j > 1) else j
    res["window"] = {"from_round": rr, "to_round": j,
                     "start": "the round-1 start (start_players)" if rr == 1 else
                     f"the bot's own position at T({rr}) in its ladder game"}
    # S6: the longer play needs the main run (its round ticks, the opponent's rows) two rounds further
    main = replay_main(fixture, version, tier, loadout, j + (2 if p2.LONGER else 0),
                       sdir / f"{sf}_r{j}{suffix}_main.jsonl.gz", root_round=rr)
    gs = main["gs"]
    gd, me, opp = gs.gd, int(gs.b), int(gs.p)
    mid = str(fixture["seat_row"]["match_id"])
    # round 5 item 4: a P-only seat (P plays a manual-aim tower): his simulated line is untrusted, never seeded as a
    # line nor compared; only the record's P judges
    p_only = bool((fixture.get("seat_row") or {}).get("p_only"))
    res["p_only"] = p_only
    T_main = main["round_ticks"]
    res.update({"map": gs.game["map"], "bot_slot": me, "bot_towers": gs.game["bot_towers"],
                "opp_towers": gs.game["opp_towers"], "loadout_note": gs.loadout_note,
                "main": {"round_ticks": T_main, "digest": main["digest"], "wall_s": main["wall_s"],
                         "forks": main["forks"], "snaps": main["snaps"], "tier": tier}})
    res["fixture_source"] = fixture.get("fixture_source")
    lg = Path(out_dir) / f"{sf}.ladder.json"
    if lg.is_file():  # v1's check: the in-process main run is the stored ladder game
        try:
            g0 = json.loads(lg.read_text(encoding="utf-8"))
            res["main"]["ladder_json_digest_equal"] = (g0.get("digest") == main["digest"]) if \
                int(g0.get("k") or 0) == j and int(g0.get("hold_rounds") or 1) == 1 else None
            res["main"]["ladder_json_bot_snap"] = ((g0.get("snaps") or {}).get(str(j)) or {}).get("bot")
            res["main"]["ladder_json_tier"] = g0.get("tier")
            if g0.get("tier") != tier:
                print(f"search2 {fid} r{j}: the stored ladder game was played at tier {g0.get('tier')}, this search "
                      f"replays at tier {tier}", flush=True)
        except (OSError, ValueError):
            pass
    root = main["root"]
    opp_rows = [x for x in main["pro_rows"] if int(x[2]) == opp]
    # round 5 item 1: the record's round clock (ladder_lib.clock): the root on the record's round starts and round
    # seeds, the recorded opponent played on it (his inputs at the ticks they reached the pro); only from the round-1
    # start (a later own position is on the ladder game's clock already)
    res["round_clock"] = {"mode": "own", "why": None}
    if str(p2.ROUND_CLOCK) == "record":
        if rr != 1:
            res["round_clock"]["why"] = "record clock needs the window from round 1; the bot's own position is on the " \
                                        "ladder game's clock"
        else:
            from bloonsim.league import paths as LP
            from bloonsim.league.pool import record_towers
            from bloonsim.players.pro import load_records

            from ladder_lib.clock import clocked, record_clock

            rec_ = load_records(str(LP.records_dataset(gs.dataset, mid)))[mid]
            starts, seeds = record_clock(rec_)
            root = clocked(root, starts, seeds)
            if p2.RECORDED_TOWER_SEEDS:
                # a recorded placement takes its recorded RNG seed (MatchConfig.recorded_seeds, as a base game): the
                # pro's and the opponent's rows replay their towers' randomness; a searched placement has none (its
                # own seed, as the bot's)
                import dataclasses as _dc

                ms_ = root.state
                ms_.config = _dc.replace(ms_.config, recorded_seeds=True)
                root.invalidate()
            plo = pro_line(root, gd, opp, me, j + (3 if p2.LONGER else 1), [], gs.dataset, mid,
                           tuple(record_towers(rec_, opp)))
            opp_rows = [x for x in plo["rows"]]
            T_main = {int(r_): int(t_) for r_, t_ in sorted(starts.items())}
            res["round_clock"] = {"mode": "record", "starts": {str(k): v for k, v in T_main.items()},
                                  "seeds": {str(k): v for k, v in seeds.items()}, "opp_rows": len(opp_rows),
                                  "opp_dropped": plo.get("dropped"), "ladder_round_ticks": main["round_ticks"],
                                  "forbids": "a round never starts before the record's tick (clearing faster does not "
                                             "bring the next round or its payouts earlier) nor after it (a slower clear "
                                             "does not hold the next round back)"}
            res["main"]["round_ticks_record"] = T_main
    if p2.SEED_ROBUST and not bool(getattr(root.config, "recorded_seeds", False)):
        # round 6 decision 2: the search gives its placements fixed seeds (honoured with MatchConfig.recorded_seeds)
        import dataclasses as _dc

        ms_ = root.state
        ms_.config = _dc.replace(ms_.config, recorded_seeds=True)
        root.invalidate()
    # S7: the cache (ROUND_LADDER §2.3's key: the root's state hash, the opponent's rows, the loadout, the
    # parameters; plus the round, the engine and a hash of the search's own sources, so a code change misses)
    ckey = cache_key(root, opp_rows, gs.cfg.loadouts[me].towers, p2, j, engine, cap_s)
    res["cache_key"] = ckey
    if p2.CACHE and not (p2.COVERS_ONLY or p2.FRONTIER_ONLY) and drill_from is None:
        hit = cache_get(sdir, ckey)
        if hit is not None:
            hit = dict(hit)
            hit.update({"cache_hit": hit.get("tag"), "tag": tag})
            write_json(sdir / f"{sf}_r{j}{suffix}.json", hit)
            print(f"cache hit: {ckey} (tag {hit['cache_hit']})", flush=True)
            return hit
    for at, rnd, _s, _q, a in opp_rows:
        if int(rnd) <= j and int(at) >= int(root.tick):
            root.submit(opp, a, at_tick=int(at))
    hold_rows = [x for x in opp_rows if int(x[1]) == j + 1]
    bot_rows = [x for x in main["bot_rows"] if int(x[1]) <= j]
    bot_rows_raw = None
    if (res.get("round_clock") or {}).get("mode") == "record" and str(p2.BOT_ROWS_CLOCK) == "round_offset":
        # round 7 items 1-2: the bot's rows were chosen on the ladder game's clock; on the record clock each keeps its
        # round and its ticks into the round (clamped inside the round), so its line is a line of this clock (its
        # purchases at this clock's decision points) and not a cross-clock replay
        bot_rows_raw = bot_rows
        bot_rows = _rows_to_clock(bot_rows, main["round_ticks"], T_main)
        res["round_clock"]["bot_rows"] = {"mode": "round_offset", "moved": sum(
            1 for a_, b_ in zip(bot_rows_raw, bot_rows) if int(a_[0]) != int(b_[0])), "rows": len(bot_rows)}
    pl = pro_line(root, gd, me, opp, j, [], gs.dataset, mid, tuple(gs.cfg.loadouts[me].towers))
    pro_rows = [x for x in pl["rows"] if int(x[1]) <= j]
    res["pro_line_stats"] = {k: v for k, v in pl["stats"].items() if k != "react"}
    res["pro_line_dropped"] = pl["dropped"]
    res["pro_line_T"] = pl["T"]
    # item 3: the other recordings' lines on this map and seat side (their pro reacting from our start)
    other_rows: dict[str, list] = {}
    res["seed_records"] = {}
    if p2.SEED_RECORDS:
        try:
            from bloonsim.league import pool as PO

            seats = PO.ladder_seats(PO.load_pool() or {})  # round 5 item 4: the league and the P-only seats
            mine = next((x for x in seats if str(x.get("match_id")) == mid and int(x.get("slot", -1)) == me), None)
            for x in seats:
                if mine is None or len(other_rows) >= int(p2.SEED_RECORDS_MAX):
                    break
                if str(x.get("match_id")) == mid or x.get("map") != mine.get("map") or \
                        x.get("side") != mine.get("side") or int(x.get("slot", -1)) != me:
                    continue
                try:
                    plx = pro_line(root, gd, me, opp, j, [], gs.dataset, str(x["match_id"]),
                                   tuple(gs.cfg.loadouts[me].towers))
                    other_rows[str(x["seat"])] = [y for y in plx["rows"] if int(y[1]) <= j]
                    res["seed_records"][str(x["seat"])] = {"won": x.get("won"), "dropped": plx["dropped"],
                                                           "T": plx["T"]}
                except Exception as e:  # noqa: BLE001
                    res["seed_records"][str(x["seat"])] = {"error": f"{type(e).__name__}: {e}"}
        except Exception as e:  # noqa: BLE001
            res["seed_records"]["_error"] = f"{type(e).__name__}: {e}"
    from ladder_lib.ref import pool_refs

    refs = pool_refs()  # the pool's records only (B6: not every file in ladder/_ref)
    ref = refs.get(mid) or load_ref(mid)
    ctx = Context(refs)
    near = ctx.near(j, lp.NEAR_ROUNDS, gd)
    st = root.state
    asrc = AtomSource.build(st, me, gd, tuple(gs.cfg.loadouts[me].towers), rr, lp,
                            [x[4] for x in pro_rows if type(x[4]).__name__ == "PlaceTower"])
    spot_classes = None
    if p2.SPOTS_V2:
        from ladder_lib.spots2 import apply_spots

        # the pro in the seat's spots and the other recordings' (their lines seed F: item 3) are items
        rec_places = [x[4] for rows_ in [pro_rows] + list(other_rows.values()) for x in rows_
                      if type(x[4]).__name__ == "PlaceTower"]
        spot_classes = apply_spots(asrc, st, me, gd, p2, rec_places)
    isrc = ItemSource(asrc, p2)
    res["spots"] = isrc.spot_table()
    res["spot_classes"] = spot_classes
    res["atom_notes"] = asrc.notes
    powers0 = sum(int(getattr(tr, "max_uses", 0)) - int(getattr(tr, "uses", 0))
                  for tr in getattr(st.players[me], "powers", ()) or ())
    cap = float(p2.SEARCH_CAP_S if cap_s is None else cap_s) - (time.perf_counter() - t0) - 240.0
    s = Search2(root, gd, me, opp, j, isrc, p2, lp, near, ctx, T_main, max(60.0, cap))
    loadout_towers = tuple(gs.cfg.loadouts[me].towers)
    if p2.SEED_ROBUST:  # round 6 decision 2
        from ladder_lib.seeds import SEED_LIST, seed_dependent_types

        sdt = seed_dependent_types(gd, loadout_towers)
        s.seed_types = set(sdt)
        res["seed_dependent"] = {"types": sdt, "samples": [int(x) for x in SEED_LIST[:int(p2.SEED_SAMPLES)]]}
    # S3: the policies (always on: the defaults are the policies of §7; the switches make them branches)
    from ladder_lib.policy import Policy

    s.policy = Policy(s, gd, p2, [int(x[0]) for x in opp_rows
                                  if int(x[1]) <= j and type(x[4]).__name__ == "SendBloons"])
    for rows_ in (pro_rows, bot_rows):  # the bot's spot wins (written last)
        for x in rows_:
            if type(x[4]).__name__ == "ActivatePower" and getattr(x[4], "x", None) is not None:
                s.policy.known_power[str(x[4].power)] = x[4]
    res["known_power"] = {k: [getattr(v, "x", None), getattr(v, "y", None)] for k, v in s.policy.known_power.items()}
    # round 7 item 3: his Power Lock uses lock our powers (the engine refuses them: power_locked)
    s.policy.power_lock_windows = [(int(x[0]), int(x[0]) + int(round(s.policy.POWER_LOCK_S * 60.0))) for x in opp_rows
                                   if type(x[4]).__name__ == "ActivatePower"
                                   and str(getattr(x[4], "power", "")) == "SabotagePower_PowerLock"]
    res["his_power_locks"] = s.policy.power_lock_windows
    # S4: the bound; S5: the defence frontier
    if p2.BOUND or p2.FRONTIER:
        from ladder_lib.bound import Bound

        s.bound = Bound(s, st, me, gd, loadout_towers, p2, lp)
        s.bound.L0 = max(0, int(root.lives(me)))
        # round 7 item 5: Rubber to Gold's pop bound counts his recorded sends and needs his loadout's powers
        s.bound.his_sends = [(int(x[0]), str(x[4].bloonset), bool(getattr(x[4], "regrow", False))) for x in opp_rows
                             if type(x[4]).__name__ == "SendBloons"]
        try:
            from bloonsim.match.powers import effective_powers

            s.bound.his_powers = tuple(str(p_) for p_ in effective_powers(gd, gs.cfg.loadouts[opp]))
        except Exception:  # noqa: BLE001
            s.bound.his_powers = None
    if drill_from is not None:
        # round 8 item 3: the stored line's inputs replayed on this root (bananas collected at every poll, tower ids
        # re-mapped by placement) to the start of round j+1: the drill's start on the record clock
        from bloonsim.lab.answers import action_from_dict

        acts_ = [(int(t_), action_from_dict(d_)) for t_, d_ in drill_from.get("acts") or ()]
        keys_ = {int(k_): tuple(v_) for k_, v_ in (drill_from.get("keys") or {}).items()}
        xd = s._replay_seeded(acts_, keys_, 0)
        return {"drill_root": xd.r, "gd": gd, "me": me, "opp": opp, "gs": gs, "mid": mid, "pro_rows": opp_rows,
                "tick": int(xd.r.tick), "vector": list(s.vec_of(xd)), "dead": bool(xd.dead),
                "round_clock": (res.get("round_clock") or {}).get("mode"), "asrc": asrc, "isrc": isrc}

    def covers_of(rows: Sequence[tuple]) -> dict[str, Any]:
        """Item 1 at the current stage: the record replay, the translated line (poll and exact ticks)."""
        rec, ids = s.record_replay(rows)
        cs = s.covers(rows, ids, "search")
        cp = s.covers(rows, ids, "poll")
        ce = s.covers(rows, ids, "exact")
        out = {"record_vector": list(s.vec_of(rec)), "record_lives": max(0, int(rec.r.lives(me))),
               "record_life_drops": list(getattr(rec, "life_drops", []) or []), "record_end_tick": int(rec.r.tick),
               "record_terms": s.terms_of(rec),
               "search": {k: v for k, v in cs.items() if k != "node"},
               "poll": {k: v for k, v in cp.items() if k not in ("node", "moves")},
               "exact": {k: v for k, v in ce.items() if k not in ("node", "moves")}}
        return {"report": out, "record": rec, "poll": cs["node"]}

    plan: list[str] = []
    seeds_info: dict[str, Any] = {}
    res["covers"] = {}
    stage_cap_total = max(60.0, cap)
    s.t0 = time.perf_counter()
    prev_F: list[dict[str, Any]] | None = None
    for r_ in range(rr, j + 1):
        s.set_stage(r_)
        s.seed_plans = {}  # round 6 item 2: the seed plans whose neighbourhoods run first
        ts = time.perf_counter()
        srcs = [x["n"] for x in prev_F if not x["n"].dead] if prev_F else None
        # the defence frontier: at a stage with one start (the tightening is a fact of that start's state)
        if s.bound is not None:
            s.bound.staircase = []
        if p2.FRONTIER and not srcs:
            from ladder_lib.mono import defence_frontier

            tfr = time.perf_counter()
            o0 = root.observe(me, since_tick=int(root.tick))
            x0 = Node(root, [])
            x0.obs = o0
            budget = float(o0.me.cash or 0.0) + float(o0.me.income or 0.0) * max(0, s._payouts_to(x0, s.Tc))
            sc, ltest, fitems = defence_frontier(s, root, isrc, gd, me, r_, p2, budget,
                                                 cap_s=min(300.0, stage_cap_total / 6))
            res["defence_frontier"] = sc.to_dict()
            res["defence_frontier"]["budget"] = round(budget, 1)
            res["defence_frontier"]["round"] = r_
            res["defence_frontier"]["wall_s"] = round(time.perf_counter() - tfr, 1)
            res["needed_defence"] = res["defence_frontier"]["needed_defence"]
            # the tightening holds only when the frontier's moves hold the search's defence moves: no powers, no
            # targeting branches (the frontier's towers keep the default targeting)
            tight_ok = p2.BOUND_TIGHT and not p2.POWER_BRANCH and \
                (bool(p2.TIGHT_ASSUME_T1) or (not p2.TARGET_BRANCH and not p2.TARGET_CHANGES)) \
                and not sc.mono_check.get("violated")
            res["defence_frontier"]["tightens_bound"] = bool(tight_ok)
            if tight_ok:
                s.bound.staircase = sc.dmin()
            zero = [x for x in sc.staircase if x[1] <= 1e-9]
            if zero:
                plan = _plan_keys(zero[0][2])
                s.frontier_first = set(plan)
            s.c["frontier_ticks"] = ltest.ticks
        # seeds of F (§6.4, item 3): the forced lines, P translated into items, the other recordings, greedy lines
        for name, rows in (("bot", bot_rows),) + ((("bot_raw", bot_rows_raw),) if bot_rows_raw is not None else ()) + \
                ((("pro", pro_rows),) if not p_only else ()):
            fn = s.forced(name, rows)
            if p2.SEEDS:
                s.add_F(fn, seed=name)
        # round 7 item 1: the bot's own line as items (a seed with its neighbourhood, like P's) and the traced line
        if p2.SEEDS and p2.TRACE_BOT:
            try:
                cvb = covers_of(bot_rows)
                bn_ = cvb["poll"]
                bn_.name = "bot_items"
                k_ = s.add_F(bn_, seed="bot_items")
                s.seed_plans["bot_items"] = _line_plan(bn_.line)
                seeds_info[f"r{r_}:bot_items"] = {"vector": list(s.final_vec(bn_)), "kept": k_,
                                                  "holes": cvb["report"]["search"].get("holes")}
                # an eco mode key equal to the mode already set on the line is not a purchase (the search does not
                # offer the standing mode again: r7c's walk cut at DUAATBU r2 tick 1800)
                steps_, mode_ = [], None
                for x in bn_.line:
                    ks = set()
                    for k in x[1]:
                        k = str(k)
                        if k.startswith("HOLE"):
                            continue
                        if k.startswith("eco:"):
                            if k == mode_:
                                continue
                            mode_ = k
                        ks.add(k)
                    if ks:
                        steps_.append((int(x[0]), frozenset(ks)))
                s.trace_steps = steps_
                s.trace_hits = {}
                res.setdefault("trace", {})[str(r_)] = {
                    "line": [[int(x[0]), sorted(x[1])] for x in s.trace_steps],
                    "vector": list(s.final_vec(bn_)), "holes": cvb["report"]["search"].get("holes"),
                    "record_vector": cvb["report"].get("record_vector"),
                    "vector_seed0": list(s.vec_of(bn_)),
                    "moves": [[m.get("tick"), m.get("at"), m.get("act"), m.get("item"), m.get("how"), m.get("hole")]
                              for m in (cvb["report"]["search"].get("moves") or [])],
                    "before": s.trace_static([x["v"] for x in s.F if x.get("seed") != "bot_items"])}
            except Exception as e:  # noqa: BLE001
                import traceback

                res.setdefault("trace", {})[str(r_)] = {"error": f"{type(e).__name__}: {e}",
                                                        "trace": traceback.format_exc()[-1500:]}
                s.trace_steps = None
        cv = covers_of(pro_rows)
        if pl["dropped"]:  # the pro's lottery tower (not available to the bot, round 4): a known exclusion; his other
            # towers outside the bot's loadout (round 5 item 6): holes of this loadout
            lot_ = lottery_towers(mid, me)
            for md in ("search", "poll"):
                dx = cv["report"][md].setdefault("excluded", {})
                dh = cv["report"][md]["holes"]
                for t_, n_ in pl["dropped"].items():
                    if t_ in lot_:
                        dx[f"lottery tower, not available to the bot ({t_}, dropped with its upgrades)"] = int(n_)
                    else:
                        dh[f"tower type not in the loadout ({t_}, dropped with its upgrades)"] = int(n_)
                cv["report"][md]["n_holes"] = sum(dh.values())
        res["covers"][str(r_)] = cv["report"]
        if p2.SEEDS and p_only:
            seeds_info[f"r{r_}:pro_items"] = {"skipped": "P-only seat: P_sim untrusted, not seeded"}
        if p2.SEEDS and not p_only:
            cv["poll"].name = "pro_items"
            k_ = s.add_F(cv["poll"], seed="pro_items")
            s.seed_plans["pro_items"] = _line_plan(cv["poll"].line)
            seeds_info[f"r{r_}:pro_items"] = {"vector": list(s.final_vec(cv["poll"])), "kept": k_,
                                              "vector_seed0": list(s.vec_of(cv["poll"]))}
            for seat, rows in other_rows.items():
                cx = covers_of(rows)
                res["seed_records"].setdefault(seat, {})[f"covers_r{r_}"] = {
                    "record_vector": cx["report"]["record_vector"], "holes": cx["report"]["search"]["holes"],
                    "search_vector": cx["report"]["search"]["vector"]}
                cx["poll"].name = f"rec:{seat}"
                k_ = s.add_F(cx["poll"], seed=f"rec:{seat}")
                s.seed_plans[f"rec:{seat}"] = _line_plan(cx["poll"].line)
                seeds_info[f"r{r_}:rec:{seat}"] = {"vector": list(s.final_vec(cx["poll"])), "kept": k_}
            gplan: list[Any] = list(plan) if not srcs else []
            if not gplan:  # §14 S4: no frontier: the forced pro line's placements, each as soon as affordable
                from bloonsim.lab.answers import price_actions

                for x in pro_rows:
                    a = x[4]
                    if type(a).__name__ == "PlaceTower" and int(x[1]) <= r_:
                        c_ = price_actions(st, me, gd, (a,))
                        if c_ is not None:
                            gplan.append(("act", a, float(c_)))
            for name, pl_ in (("greedy_defence", gplan), ("greedy_eco", [])):
                if name == "greedy_defence" and not pl_:
                    continue
                gn = s.greedy(pl_)
                k_ = s.add_F(gn, seed=name)
                if pl_:
                    s.seed_plans[name] = (list(pl_), None)
                seeds_info[f"r{r_}:{name}"] = {
                    "plan": [p_ if isinstance(p_, str) else f"pro {p_[1]} ${p_[2]:.0f}" for p_ in pl_],
                    "line": gn.line, "vector": list(s.final_vec(gn)), "vector_seed0": list(s.vec_of(gn)),
                    "kept": k_}
        if p2.FRONTIER_ONLY or p2.COVERS_ONLY:
            continue
        left = stage_cap_total - (time.perf_counter() - s.t0)
        later = sum(range(r_, j + 1))
        info = s.run_stage(srcs, max(10.0, left * r_ / max(1, later)))
        tr_res = (res.get("trace") or {}).get(str(r_))
        if s.trace_steps and isinstance(tr_res, dict) and "error" not in tr_res:
            # round 7 item 1: where the search's own enumeration reached along the bot's line, and the walk again
            # against the stage's final F (the bound / A-W1 cuts)
            tr_res["hits"] = {str(k): v for k, v in sorted(s.trace_hits.items())}
            tr_res["deepest"] = max(s.trace_hits) if s.trace_hits else None
            try:
                tr_res["after"] = s.trace_static([x["v"] for x in s.F if x.get("seed") != "bot_items"])
            except Exception as e:  # noqa: BLE001
                tr_res["after"] = {"error": f"{type(e).__name__}: {e}"}
            info["trace"] = {"steps": len(s.trace_steps), "deepest": tr_res["deepest"],
                             "cut_before": (tr_res.get("before") or {}).get("cut"),
                             "cut_after": (tr_res.get("after") or {}).get("cut")}
        info["seeds"] = sorted({str(x.get("seed")) for x in s.F if x.get("seed") is not None})
        bd = s.band()
        info["band"] = {"gap": bd["gap"], "pool": bd["pool"], "carried": bd["vectors"]}
        info["wall_s"] = round(time.perf_counter() - ts, 1)
        s.stages.append(info)
        print(f"stage r{r_}: {json.dumps({k: v for k, v in info.items() if k != 'F'})}", flush=True)
        prev_F = list(s.F) + list(bd["lines"])
    if s.bound is not None and s.F and not (p2.FRONTIER_ONLY or p2.COVERS_ONLY):
        # round 4 item 4: the bound's components at the last stage's (first) start beside the best line's
        try:
            st0 = s.start_node(srcs[0]) if srcs else s.start_node()
            s._observe(st0)
            ex = {"root": s.bound.explain(st0, "near"), "root_end": s.bound.explain(st0, "end")}
            lmax = max(int(x["v"][0]) for x in s.F)
            bx = max((x for x in s.F if int(x["v"][0]) == lmax), key=lambda x: float(x["v"][1]))
            bn, bo = bx["n"], bx["n"].obs
            pay, rounds = s.near
            coll = float(s.lp.FARM_COLLECT)
            fr_b = s.isrc.src.farm_rate(bo)
            inc_b = float(bo.me.income or 0.0)
            liq_b = s.liquid_at(bn, int(s.Tc))
            ex["best"] = {"v": list(bx["v"]), "tick": int(bn.r.tick), "cash": float(bo.me.cash or 0.0),
                          "sell": sum(float(t.sell_value or 0.0) for t in _towers(bo)), "liquid_at_Tc": liq_b,
                          "income": inc_b, "farm_rate": fr_b, "term_income": inc_b * float(pay),
                          "term_farm": fr_b * float(rounds) * coll, "line": bn.line}
            res["bound_explain"] = ex
        except Exception as e:  # noqa: BLE001
            res["bound_explain"] = {"error": f"{type(e).__name__}: {e}"}
    res["seeds"] = seeds_info
    res["greedy_dropped"] = list(getattr(s, "greedy_dropped", []) or [])
    res["frontier_plan"] = plan
    res["stages"] = s.stages
    if p2.FRONTIER_ONLY or p2.COVERS_ONLY:  # the S5 / item-1 checks: the frontier, the seeds, covers; no search
        res["forced_vectors"] = {k: list(s.final_vec(v)) for k, v in s.forced_done.items()}
        res["seed_stats"] = dict(s.seed_stats)
        res["counts"] = dict(s.c)
        res["wall_s"] = round(time.perf_counter() - t0, 1)
        res["status"] = "frontier_only" if p2.FRONTIER_ONLY else "covers_only"
        try:  # round 5 item 2: the record's P beside the covers (on the search's measure)
            res["P_sim_vector"] = None if p_only else \
                (res.get("covers", {}).get(str(j)) or {}).get("search", {}).get("vector")
            res["summary"] = ladder_summary(s, res, ctx, lp, gd, mid, me, j, loadout, pl.get("dropped") or {})
        except Exception as e:  # noqa: BLE001
            res["summary"] = {"error": f"{type(e).__name__}: {e}"}
        write_json(sdir / f"{sf}_r{j}{suffix}.json", res)
        return res
    # finals (v1's columns)
    game_base = {"fid": fid, "seat": fixture.get("seat") or fixture["seat_row"].get("seat"), "map": gs.game["map"],
                 "bot_slot": me, "start": gs.start, "bot_towers": gs.game["bot_towers"],
                 "opp_towers": gs.game["opp_towers"],
                 "snaps": {k: v for k, v in main["snaps"].items() if int(k) < j}}
    front = [x for x in s.F if x.get("seed") is None]
    res["F_size"] = len(front)
    res["prehold_frontier"] = len(front)
    if len(front) > int(p2.FINALS):
        front = _round_robin(front, int(p2.FINALS))
    tf = time.perf_counter()
    # round 5 item 3: the whole verdict (judge_whole, P from the record) on every scored line: a searched line is
    # continued through round j+1 by the greedy continuation (src); round 7 item 2: the forced bot line too (its own
    # main run's T(j+1) snapshot was on the ladder game's clock)
    kw = dict(me=me, opp=opp, j=j, gd=gd, hold_rows=hold_rows, T_main=T_main, params=lp, ref=ref, ctx=ctx,
              game_base=game_base, powers0=powers0, src=asrc)
    lines = []
    for x in front:
        ln = score_line(x["n"], name="search2", **kw)
        ln["v"] = list(x["v"])
        ln["powers_used"] = int(x["n"].powers_used)
        ln["v_seeds"] = x.get("v_seeds")
        ln["found_by"] = x.get("found_by") or "search"
        lines.append(ln)
    # the seeds kept in F (greedy lines, P's items, other recordings; the forced lines are scored below): their
    # whole verdict too, so the summary's best line has one when it is a seed
    seeds_scored = []
    for x in s.F:
        if x.get("seed") is None or x["seed"] in s.forced_done:
            continue
        try:
            ln = score_line(x["n"], name=f"seed:{x['seed']}", **kw)
            seeds_scored.append({"seed": x["seed"], "v": list(x["v"]), "whole": ln.get("whole"),
                                 "beats_P_whole": ln.get("beats_P_whole"), "lives": ln.get("lives"),
                                 "fw_near": ln.get("fw_near"), "fw_end": ln.get("fw_end")})
        except Exception as e:  # noqa: BLE001
            seeds_scored.append({"seed": x["seed"], "v": list(x["v"]), "error": f"{type(e).__name__}: {e}"})
    res["F_seeds"] = seeds_scored
    forced_scored = {}
    for name, n in s.forced_done.items():
        # round 7 item 2: one rule for every line: the greedy continuation of round j+1 played on the clocked root
        # (the ladder game's own T(j+1) snapshot, main_next, is on its own clock: no longer used)
        forced_scored[name] = score_line(n, name=f"forced:{name}", **kw, main_next=None)
        forced_scored[name]["v"] = list(s.final_vec(n))
        if (res.get("round_clock") or {}).get("mode") == "record":  # round 6 item 4
            forced_scored[name]["clock"] = {
                "line": ("its rows moved onto the record clock by (round, ticks into the round)"
                         if name == "bot" and bot_rows_raw is not None else
                         "its rows replayed at their own ticks on the record clock (cross-clock: the ladder game's)"
                         if name in ("bot", "bot_raw") else "its rows replayed at their ticks on the record clock"),
                "whole_continuation": "the greedy continuation on the record clock (one rule for every line)"}
        forced_scored[name]["v_seeds"] = None if n.rv is None else n.rv[1]
        forced_scored[name]["line"] = [[int(r_[0]), _act_str(r_[4])] for r_ in
                                       {"bot": bot_rows, "bot_raw": bot_rows_raw or []}.get(name, pro_rows)
                                       if type(r_[4]).__name__ not in ("CollectAt", "HoverCollect")]
    res["finals_wall_s"] = round(time.perf_counter() - tf, 2)
    vP = None
    if lines or forced_scored:
        anyline = next(iter(forced_scored.values()), None) or lines[0]
        g = dict(game_base)
        g.update({"snaps": {**game_base["snaps"], str(j): {"bot": _snap_of(anyline)}},
                  "hold": {str(j): {"h1": anyline["hold1"]}}, "round_ticks": {str(j + 1): anyline["T"]},
                  "end": {}, "crash": None})
        vP = judge_fixture(g, ref, ctx, lp, j)
    P = _p_row(vP) if vP else None
    allx = lines + list(forced_scored.values())
    dims = [("lives", 1), ("hold1_lost", -1), ("income", 1), ("farm_rate", 1), ("liquid_clock", 1)]
    if lp.POWERS_IN_FRONTIER:
        dims.append(("powers_used", -1))
    for x in allx:
        if x.get("liquid_clock") is None:
            x["liquid_clock"] = x["liquid"]
    frontier = pareto(allx, dims)
    start_lives = int(gs.start["lives"][me]) if (j <= 1 or rr == 1) else \
        int((main["snaps"].get(str(j - 1)) or {}).get("bot", {}).get("lives", 0))
    def fwn(x: Mapping[str, Any]) -> float:
        return float(x["fw_near"] if x.get("fw_near") is not None else -1e18)

    # v1's semantics (the forced lines count) and the searched lines alone
    best_full = max([x for x in allx if int(x["lives"]) >= start_lives], key=fwn, default=None)
    best_any = max(allx, key=fwn, default=None)
    best_full_s = max([x for x in lines if int(x["lives"]) >= start_lives], key=fwn, default=None)
    best_any_s = max(lines, key=fwn, default=None)
    dom_fw = [x for x in allx if P and dominates(x, P, ("fw_near", "fw_end"))]
    dp_n = max(1, s.c["finished"])
    from ladder_lib.params2 import BUILT_S3, BUILT_S4, BUILT_S5

    pol = s.policy
    approx = {"built": list(BUILT_S1) + (list(BUILT_S2) if p2.SPOTS_V2 else []) + list(BUILT_S3) +
              (list(BUILT_S4) if s.bound is not None else []) + (list(BUILT_S5) if p2.FRONTIER else []),
              "window_rounds": list(range(rr, j + 1)),
              "look": "the window's rounds, stage by stage (LOOK_ROUNDS / LOOK_MODE are S6)",
              "sleep_defence": p2.SLEEP_DEFENCE, "incumbent_pass": p2.INCUMBENT_PASS,
              "targeting": ("TARGET_DEFAULT at placement " + repr(dict(p2.TARGET_DEFAULT)) + " else the engine's "
                            "First; never changed") + (f"; TARGET_BRANCH {list(p2.TARGET_BRANCH)}"
                                                       if p2.TARGET_BRANCH else ""),
              "abilities": "branched at wave ticks" if p2.ABILITY_BRANCH else f"rule {p2.ABILITY_RULE}",
              "powers": "branched at wave ticks (powers used is a dimension of F)" if p2.POWER_BRANCH
              else "never used (A-F3)",
              "eco": f"stream modes (ECO_SETS {p2.ECO_SETS}, ECO_PROTECT {p2.ECO_PROTECT}"
                     f"{', ECO_COUNTS' if p2.ECO_COUNTS else ''}); an eco send unlocked on some node: "
                     f"{pol.eco_unlocked_seen}", "bananas": "collected at every poll",
              "sells": f"items from round {p2.SELL_FROM_ROUND}; rule (s) {'on' if p2.SELLS else 'off'}",
              "wave_points": p2.WAVE_POINTS, "submit_order": "canonical index (place, up, eco, sell, power)",
              "spots": "S2 coverage classes (farthest point)" if p2.SPOTS_V2 else "v1's spot lists (AtomSource)",
              "POLL_TICKS": p2.POLL_TICKS, "MAX_SET": p2.MAX_SET, "SLEEP": p2.SLEEP and not p2.WAVE_POINTS,
              "SLEEP_EXEMPT_KINDS_end": sorted(s.exempt), "sleep_exempt_items_end": sorted(s.exempt_keys),
              "TT_CANONICAL": p2.TT_CANONICAL, "TT_HISTORY": p2.TT_HISTORY, "TT_CANONICAL_end": s.canon_on,
              "D1": "sleep-subset form (no intersection)", "DOM_SUPERSET_end": s.dom_on,
              "bound": ("tightened by the defence frontier" if s.bound is not None and s.bound.staircase else
                        "untightened") if p2.BOUND else "off",
              "end_vector": f"(lives, FW near, FW end) with the liquid moved to tick {s.Tc} by each line's own "
                            "payouts (A2, discrete)",
              "forced_lines": "replayed whole; prefixes not expanded; seeds of F" if p2.SEEDS else
              "replayed whole; prefixes not expanded"}
    # S4: status, gap, proof against P
    claims = [str(x.get("claim")) for x in s.stages]
    status = "proved"
    if s.bound_error is not None:
        status = "bound_error"
    elif not claims or not all(c_.startswith("proved") for c_ in claims) or s.node_capped:
        status = "bound_gap"
    # item 6: the claim the file makes. proved_exact: every stage's exact pass ended (defence sleep off, no cap);
    # proved_sleep: ended with defence sleep on (A-M1 is false for defence: not exact). A window of several stages
    # carries each stage's F (a dominated end state is not continued: approximation A-W1)
    if status == "proved":
        claim = "proved_exact" if all(c_ == "proved_exact" for c_ in claims) else "proved_sleep"
    else:
        claim = status
    res["claim"] = claim
    res["claim_note"] = ("per stage; the stages are chained by F (A-W1: an end state dominated on (lives, FW near, "
                         "FW end) at a stage's end is not continued)") if len(s.stages) > 1 else "one stage"
    cvj = (res.get("covers") or {}).get(str(j)) or {}
    Ps = None if p_only else cvj.get("record_vector")
    res["P_sim_vector"] = Ps
    if p_only:
        res["P_sim_note"] = "P-only seat: P_sim untrusted (P plays a manual-aim tower); only P_record judges"
    res["P_sim_in_F"] = None if Ps is None else any(all(float(f["v"][i]) >= float(Ps[i]) - 1e-6 for i in range(3))
                                                    for f in s.F)
    res["P_sim_proved_unbeatable"] = None if (Ps is None or not s.root_ub) else \
        all(float(Ps[0]) >= tr[0] and float(Ps[1]) >= tr[1] and float(Ps[2]) >= tr[2] for tr in s.root_ub)
    gap = {"near": None, "end": None}
    if status == "bound_gap" and s.open_ubs:
        for h, idx in (("near", 1), ("end", 2)):
            g = None
            for ub in s.open_ubs:
                for tr in ub:
                    best = max((float(f["v"][idx]) for f in s.F if f["v"][0] >= tr[0]), default=0.0)
                    g = max(g if g is not None else -1e18, float(tr[idx]) - best)
            gap[h] = None if g is None else round(g, 1)
    Pv = None
    if P and P.get("lives") is not None and P.get("fw_near") is not None and P.get("fw_end") is not None:
        Pv = (int(P["lives"]), float(P["fw_near"]), float(P["fw_end"]))
    proves_P = None
    if Pv is not None and s.root_ub:
        proves_P = all(Pv[0] >= tr[0] and Pv[1] >= tr[1] and Pv[2] >= tr[2] for tr in s.root_ub)
    Fv = [ln["v"] for ln in lines]
    forced_beats = [name for name, x in forced_scored.items()
                    if not any(all(a >= b - 1e-6 for a, b in zip(f, x["v"])) for f in Fv)]
    res.update({"status": status, "gap": gap, "open_nodes": s.open_nodes, "proves_P_unbeatable": proves_P,
                "P_vector": Pv, "root_bound": s.root_ub, "bound_error": s.bound_error,
                "forced_beats_F": forced_beats, "F": [{"v": ln["v"], "line": ln["line"], "lives": ln["lives"],
                                                        "fw_near": ln["fw_near"], "fw_end": ln["fw_end"],
                                                        "towers": ln["towers"], "powers_used": ln["powers_used"],
                                                        "v_seeds": ln.get("v_seeds"), "found_by": ln.get("found_by"),
                                                        "whole": ln.get("whole"), "beats_P_whole": ln.get("beats_P_whole")}
                                                       for ln in lines],
                "best_line": _best_line(s),
                "seed_stats": dict(s.seed_stats),
                "policy_counts": pol.counts, "power_refused": dict(pol.refused_power),
                "price_cache": {"hits": isrc.price_hits, "misses": isrc.price_misses},
                "bound_calls": s.bound.calls if s.bound is not None else 0})
    if p2.LONGER:  # S6 (§9.3): the recording's longer play, X = F's best line at P's lives
        from ladder_lib.longer import classify

        try:
            later_opp = [x for x in opp_rows if j < int(x[1]) <= j + 2]
            plx = pro_line(root, gd, me, opp, j + 2, later_opp, gs.dataset, mid, tuple(gs.cfg.loadouts[me].towers))
            prow2 = [x for x in plx["rows"] if int(x[1]) <= j + 2]
            pk = list(Ps) if Ps else None
            cand = [f for f in s.F if pk is None or int(f["v"][0]) >= int(pk[0])] or list(s.F)
            xb = max(cand, key=lambda f: float(f["v"][1]))
            res["longer"] = classify(s, j, prow2, later_opp, xb["n"], xb["v"])
            res["longer"]["X_line"] = xb["n"].line
            res["longer"]["X_seed"] = xb.get("seed")
        except Exception as e:  # noqa: BLE001
            import traceback

            res["longer"] = {"error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-1500:]}
    res.update({
        "bot": forced_scored.get("bot"), "pro_forced": forced_scored.get("pro"), "P": P,
        "best_at_start_lives": best_full, "best_economy": best_any,
        "best_economy_lives_paid": None if best_any is None else start_lives - int(best_any["lives"]),
        "best_at_start_lives_searched": best_full_s, "best_economy_searched": best_any_s,
        "dominates_P_fw": [{k: x.get(k) for k in ("name", "lives", "hold1_lost", "fw_near", "fw_end", "line")}
                           for x in dom_fw],
        "frontier": frontier, "frontier_size": len(frontier), "finals_scored": len(lines),
        "start_lives": start_lives,
        "counts": {**s.c, "dp_mean": round(s.c["dp_sum"] / dp_n, 2),
                   "offers_mean": round(s.c["offers_sum"] / max(1, s.c["decisions"]), 2),
                   "refused_by": s.refused_by, "tt_exact_size": len(s.tt_exact), "tt_groups": len(s.tt_group),
                   "capped": s.capped, "node_capped": s.node_capped, "open_nodes": s.open_nodes,
                   "price_exports": asrc.exports},
        "checks": s.checks, "approximations": approx,
        "exhaustive": status == "proved",
        "time": {**{k: round(v, 1) for k, v in s.t.items()}, "search_s": round(time.perf_counter() - s.t0, 1)},
        "wall_s": round(time.perf_counter() - t0, 1)})
    try:
        res["summary"] = ladder_summary(s, res, ctx, lp, gd, mid, me, j, loadout, pl.get("dropped") or {})
        if res["summary"].get("best") is not None:
            # out_dir = <ladder>/<version>/<loadout>/r<j>
            res["summary"]["search_lines_file"] = str(write_search_line(Path(out_dir).parent.parent.parent,
                                                                        res["summary"]))
    except Exception as e:  # noqa: BLE001
        res["summary"] = {"error": f"{type(e).__name__}: {e}"}
    write_json(sdir / f"{sf}_r{j}{suffix}.json", res)
    if p2.CACHE and res.get("status") not in (None, "bound_error"):
        cache_put(sdir, ckey, sdir / f"{sf}_r{j}{suffix}.json")
    return res


# ------------------------------------------------------------------------------------------------------------------
# S7: the cache
# ------------------------------------------------------------------------------------------------------------------
_CACHE_SOURCES = ("search2.py", "bound.py", "policy.py", "items.py", "mono.py", "spots2.py", "params2.py",
                  "atoms.py", "search.py", "longer.py", "loadout.py")


def _best_line(s: Any) -> dict[str, Any] | None:
    """Round 8 item 3: the best line of the result (F and the forced lines, by lives then FW near) as its accepted
    inputs since the search root (``action_to_dict``) and its placement keys, for a drill from its end state
    (``drill-defence --from-line best``)."""
    from bloonsim.lab.answers import action_to_dict

    cands = [(tuple(x["v"]), x["n"], x.get("found_by") or (f"seed:{x['seed']}" if x.get("seed") else "search"))
             for x in s.F if not getattr(x["n"], "dead", False)]
    for name, n in s.forced_done.items():
        if not getattr(n, "dead", False):
            cands.append((tuple(s.final_vec(n)), n, f"forced:{name}"))
    if not cands:
        return None
    v, n, by = max(cands, key=lambda c: (int(c[0][0]), float(c[0][1])))
    try:
        acts, keys, _dep = s._line_acts(n)
        return {"v": list(v), "by": by, "acts": [[int(t), action_to_dict(a)] for t, a in acts],
                "keys": {str(k): list(val) for k, val in keys.items()}}
    except Exception as e:  # noqa: BLE001
        return {"v": list(v), "by": by, "error": f"{type(e).__name__}: {e}"}


def _rows_to_clock(rows: Sequence[tuple], T_from: Mapping, T_to: Mapping) -> list[tuple]:
    """Rows (tick, round, slot, seq, action) moved from the clock ``T_from`` (round -> start tick) to ``T_to``: each
    keeps its round and its ticks into that round, clamped before ``T_to``'s next round start; order kept (a moved
    tick is never before the previous row's). A round missing from either clock keeps its ticks."""
    Tf = {int(k): int(v) for k, v in dict(T_from).items()}
    Tt = {int(k): int(v) for k, v in dict(T_to).items()}
    out: list[tuple] = []
    last = 0
    for x in sorted(rows, key=lambda x: (int(x[0]), int(x[3]))):
        at, rnd = int(x[0]), int(x[1])
        t = at
        if rnd in Tf and rnd in Tt and at >= Tf[rnd]:
            t = Tt[rnd] + (at - Tf[rnd])
            if (rnd + 1) in Tt:
                t = min(t, Tt[rnd + 1] - 1)
        t = max(t, last)
        last = t
        out.append((t,) + tuple(x[1:]))
    return out


def cache_key(root: Any, opp_rows: Sequence[tuple], towers: Sequence[str], p2: Any, j: int, engine: Any,
              cap_s: float | None = None) -> str:
    import hashlib

    h = hashlib.sha256()
    # round 7 item 8: the search's cap is part of the key (a short-cap result is not a full-cap one)
    h.update(f"cap|{float(p2.SEARCH_CAP_S if cap_s is None else cap_s)}".encode())
    try:
        h.update(str(int(root.state_hash())).encode())
    except Exception:  # noqa: BLE001
        h.update(b"no-hash")
    h.update(repr([(int(x[0]), int(x[1]), repr(x[4])) for x in opp_rows]).encode())
    h.update(repr(tuple(str(t) for t in towers)).encode())
    h.update(json.dumps({k: v for k, v in p2.to_dict().items() if k != "CACHE"}, sort_keys=True, default=str).encode())
    h.update(f"{int(j)}|{engine}".encode())
    here = Path(__file__).resolve().parent
    for name in _CACHE_SOURCES:
        try:
            h.update((here / name).read_bytes())
        except OSError:
            h.update(name.encode())
    return h.hexdigest()[:24]


def cache_get(sdir: Path, key: str) -> dict[str, Any] | None:
    try:
        idx = json.loads((Path(sdir) / "_cache.json").read_text(encoding="utf-8"))
        f = Path(idx[key])
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def cache_put(sdir: Path, key: str, f: Path) -> None:
    p = Path(sdir) / "_cache.json"
    try:
        idx = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        idx = {}
    idx[key] = str(f)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(idx, indent=0, sort_keys=True), encoding="utf-8")


# ------------------------------------------------------------------------------------------------------------------
# round 4 item 7: the summary for the ladder and the search_lines source
# ------------------------------------------------------------------------------------------------------------------
SEARCH_LINES_SCHEMA = "search_lines/1"


def _cmp(v: Sequence[float] | None, p: Sequence[float] | None) -> dict[str, Any] | None:
    if v is None or p is None:
        return None
    d = [round(float(a) - float(b), 2) for a, b in zip(v[:3], p[:3])]
    return {"diff": {"lives": d[0], "fw_near": d[1], "fw_end": d[2]},
            "dominates": all(x >= -1e-6 for x in d) and any(x > 1e-6 for x in d),
            "equal": all(abs(x) <= 1e-6 for x in d), "dominated": all(x <= 1e-6 for x in d) and any(x < -1e-6 for x in d)}


def line_steps(line: Sequence[Any]) -> list[list[Any]]:
    """A search line (``[[tick, [item keys], cost], ...]``) as stored steps ``[kind, tower, nth, path, tier, x, y,
    tick, extra]`` (kinds place / upgrade / sell / target / eco / power; ``nth`` the type's placement number on the
    line, as ``decision_core/opening_lines.json``; ``extra`` the targeting mode, the eco set, the power)."""
    out: list[list[Any]] = []
    spots: dict[tuple[str, str], tuple[int, list[int]]] = {}  # (type, spot) -> (nth, tiers)
    count: dict[str, int] = {}
    for tick, keys, _cost in line:
        for key in keys:
            kind, _, rest = str(key).partition(":")
            if kind == "place":
                body, _, mode = rest.partition("/")
                t, _, sid = body.partition("@")
                x, _, y = sid.partition(",")
                count[t] = count.get(t, 0) + 1
                spots[(t, sid)] = (count[t], [0, 0])
                out.append(["place", t, count[t], 0, 0, float(x), float(y), int(tick), mode or None])
            elif kind == "up":
                body, _, to = rest.partition("->")
                t, _, sid = body.partition("@")
                nth, tiers = spots.get((t, sid), (None, [0, 0]))
                try:
                    na, nb = int(to[0]), int(to[1])
                except (ValueError, IndexError):
                    continue
                path = 0 if na > tiers[0] else 1
                tier = na if path == 0 else nb
                spots[(t, sid)] = (nth, [na, nb])
                x, _, y = sid.partition(",")
                out.append(["upgrade", t, nth, path, tier, float(x), float(y), int(tick), None])
            elif kind in ("sell", "tgt"):
                body, _, mode = rest.partition("/")
                t, _, sid = body.partition("@")
                nth = spots.get((t, sid), (None, None))[0]
                x, _, y = sid.partition(",")
                out.append(["sell" if kind == "sell" else "target", t, nth, None, None, float(x or 0), float(y or 0),
                            int(tick), mode or None])
            elif kind in ("eco", "send"):
                out.append(["eco", None, None, None, None, None, None, int(tick), rest])
            elif kind == "power":
                out.append(["power", None, None, None, None, None, None, int(tick), rest])
            else:
                out.append([kind, None, None, None, None, None, None, int(tick), rest])
    return out


def lottery_towers(mid: str, slot: int) -> list[str]:
    """The towers the record's seat played from the lobby's lottery slot (``pool.record_towers`` beyond
    ``record_slot``'s three); [] without a lottery."""
    try:
        from bloonsim.league import paths as LP
        from bloonsim.league.pool import record_towers
        from bloonsim.players.pro import load_records, record_slot

        rec_ = load_records(str(LP.records_dataset(None, mid)))[mid]
        if not rec_.get("lottery_tower"):
            return []
        three = set(str(t) for t in record_slot(rec_, int(slot))["towers"])
        return [t for t in record_towers(rec_, int(slot)) if t not in three]
    except Exception:  # noqa: BLE001
        return []


def ladder_summary(s: Search2, res: Mapping[str, Any], ctx: Any, lp: Any, gd: Any, mid: str, me: int, j: int,
                   loadout: str, dropped: Mapping[str, int]) -> dict[str, Any]:
    """Round 4 item 7: for a seat and round, the best line found (the most lives, then FW near; the seeds count,
    marked), its vector against the record's P (``precord``, the judge's: its own T(j+1), and moved to the search's
    common tick Tc by its own income payouts) and against P_sim (the search's replay of the pro's line), the gap,
    the claim, the longer-play verdict, and the line's moves as stored steps (:func:`line_steps`)."""
    from ladder_lib.table import p_wealth

    out: dict[str, Any] = {"schema": SEARCH_LINES_SCHEMA, "seat": res.get("fid"), "match": mid, "map": res.get("map"),
                           "slot": int(me), "round": int(j), "loadout": loadout, "version": res.get("version"),
                           "tag": res.get("tag"), "window": res.get("window"), "claim": res.get("claim"),
                           "status": res.get("status"), "gap": res.get("gap"), "best": None}
    try:
        side = str(s.root.state.sides[int(me)].map_side)
    except Exception:  # noqa: BLE001
        side = None
    out["side"] = side
    lg = res.get("longer") or {}
    out["longer"] = None if not lg or lg.get("error") else {
        "longer_play": lg.get("longer_play"), "pro_paid_later": lg.get("pro_paid_later"),
        "ahead_now": lg.get("ahead_now"), "P_repaid": lg.get("P_repaid")}
    # round 5 item 6: the lottery towers P had (the record's lobby lottery slot: his towers as played beyond the
    # record's three) apart from P's towers outside the bot's loadout (dropped from his line here)
    lot = lottery_towers(mid, me)
    out["pro_lottery_dropped"] = {t: int(n_) for t, n_ in dropped.items() if t in lot}
    out["pro_lottery_towers"] = lot
    out["pro_towers_outside_loadout"] = {t: int(n_) for t, n_ in dropped.items() if t not in lot}
    # the record's P (the judge's) at its own T(j+1)
    prec = None
    try:
        pr = ctx.p_record(mid, int(me), int(j), gd, lp)
        if pr and not pr.get("excluded") and pr.get("T") is not None:
            w = p_wealth(pr, int(pr["T"]), float(pr.get("collect") or lp.FARM_COLLECT), int(j), ctx, gd, lp)
            if w:
                # the search's own measure (Search2._fw_vec) on the record's row: its liquid moved to Tc by its
                # income payouts, then the near / end horizons from Tc, the search's FARM_COLLECT
                npay = max(0, int((int(s.Tc) - int(pr["T"])) // max(1, int(round(s.payout)))))
                inc = float(pr.get("income") or 0.0)
                fr = float(pr.get("farm_rate") or 0.0)
                liq = float(pr["liquid"]) + npay * inc
                pay, rounds = s.near
                pe, re_ = s.ctx.end(s.j, int(s.Tc), s.gd)
                coll = float(s.lp.FARM_COLLECT)
                prec = {"T": int(pr["T"]), "lives": int(pr["lives"]), "fw_near": w["fw_near"], "fw_end": w["fw_end"],
                        "vector": [int(pr["lives"]), w["fw_near"], w["fw_end"]],
                        "vector_at_Tc": [int(pr["lives"]), round(liq + inc * pay + fr * rounds * coll, 2),
                                         round(liq + inc * pe + fr * re_ * coll, 2)],
                        "payouts_to_Tc": npay, "missing": pr.get("missing"), "towers": pr.get("towers"),
                        "collect_record": pr.get("collect")}
        else:
            prec = {"excluded": (pr or {}).get("excluded")}
    except Exception as e:  # noqa: BLE001
        prec = {"error": f"{type(e).__name__}: {e}"}
    out["P_record"] = prec
    ps = res.get("P_sim_vector")
    out["P_sim"] = ps
    pv = (prec or {}).get("vector_at_Tc")
    out["P_record_minus_P_sim"] = None if (pv is None or ps is None) else \
        [round(float(a) - float(b), 2) for a, b in zip(pv, ps)]
    if s.F:
        lmax = max(int(x["v"][0]) for x in s.F)
        bx = max((x for x in s.F if int(x["v"][0]) == lmax), key=lambda x: float(x["v"][1]))
        out["best"] = {"v": list(bx["v"]), "seed": bx.get("seed"), "line": bx["n"].line,
                       "steps": line_steps(bx["n"].line)}
        # round 5 item 3: the whole verdict of the best line (the scored F member or forced line of its vector)
        cands = list(res.get("F") or []) + list(res.get("F_seeds") or []) + \
            [x for x in (res.get("bot"), res.get("pro_forced")) if x]
        wb = next((c_ for c_ in cands if c_.get("v") is not None and
                   all(abs(float(a) - float(b)) <= 1e-6 for a, b in zip(c_["v"], bx["v"]))), None)
        out["best"]["whole"] = None if wb is None else wb.get("whole")
        out["best"]["beats_P_whole"] = None if wb is None else wb.get("beats_P_whole")
        out["best_vs_P_record"] = _cmp(bx["v"], pv)
        out["best_vs_P_sim"] = _cmp(bx["v"], ps)
        out["F_above_P_sim"] = [list(x["v"]) for x in s.F if ps is not None and _cmp(x["v"], ps)["dominates"]]
        out["F_above_P_record"] = [list(x["v"]) for x in s.F if pv is not None and _cmp(x["v"], pv)["dominates"]]
    return out


def write_search_line(ladder_dir: Path, summary: Mapping[str, Any]) -> Path:
    """Round 4 item 7: the summary's best line into ``<ladder>/<version>/search_lines.json`` (format in
    ``docs/league/SEARCH_V2.md`` §16): ``{"schema", "lines": {"<map>/<side>/<seat>/r<round>/<loadout>": entry}}``,
    one entry per key, replaced by a later run of the same key."""
    from ladder_lib.game import write_json

    path = Path(ladder_dir) / str(summary.get("version")) / "search_lines.json"
    doc: dict[str, Any] = {"schema": SEARCH_LINES_SCHEMA, "lines": {}}
    if path.is_file():
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    key = f"{summary.get('map')}/{summary.get('side')}/{summary.get('seat')}/r{summary.get('round')}/" \
          f"{summary.get('loadout')}"
    b = summary.get("best") or {}
    doc.setdefault("lines", {})[key] = {
        "map": summary.get("map"), "side": summary.get("side"), "seat": summary.get("seat"),
        "slot": summary.get("slot"), "round": summary.get("round"), "loadout": summary.get("loadout"),
        "tag": summary.get("tag"), "window": summary.get("window"), "claim": summary.get("claim"),
        "gap": summary.get("gap"), "v": b.get("v"), "seed": b.get("seed"), "steps": b.get("steps"),
        "P_record": (summary.get("P_record") or {}).get("vector_at_Tc"), "P_sim": summary.get("P_sim"),
        "vs_P_record": summary.get("best_vs_P_record"), "vs_P_sim": summary.get("best_vs_P_sim"),
        "longer": summary.get("longer"), "pro_lottery_dropped": summary.get("pro_lottery_dropped"),
        "pro_towers_outside_loadout": summary.get("pro_towers_outside_loadout"),
        "whole": b.get("whole"), "beats_P_whole": b.get("beats_P_whole")}
    doc["schema"] = SEARCH_LINES_SCHEMA
    write_json(path, doc)
    return path


# ------------------------------------------------------------------------------------------------------------------
# command lines
# ------------------------------------------------------------------------------------------------------------------
def fixture_any(fid: str, version_id: str, loadout: str = "own") -> dict[str, Any]:
    """``game._fixture(fid)``; a survival fixture no longer in the current pool (the pool was rebuilt ZOMG-only on
    2026-11-13 after the stored ladder games were played) is rebuilt from its record: the seat row of
    ``pool.seats_of`` (``last_tick`` from the stored ladder game's ``max_ticks``), the stored game's seed, the pool's
    dataset. The rebuild is checked by the caller: the main run's digest against the stored game's
    (``main.ladder_json_digest_equal``). ``fixture_source`` says which."""
    from ladder_lib.game import _fixture, safe

    try:
        fx = _fixture(fid)
        fx["fixture_source"] = "pool"
        return fx
    except KeyError:
        pass
    from bloonsim.league import game as G
    from bloonsim.league import paths
    from bloonsim.league import pool as P
    from bloonsim.league import row as R
    from bloonsim.league.scoring import RECORDED, fixture_kind, seat_of
    from bloonsim.players.pro import load_records

    from ladder_lib.params import ladder_root

    if fixture_kind(fid) != RECORDED:
        raise KeyError(f"fixture {fid!r}: not in the pool and not a survival fixture")
    seat = seat_of(fid)
    mid, _, slot = seat.rpartition("/")
    stored = None
    for f in sorted((ladder_root() / str(version_id) / str(loadout)).glob(f"r*/{safe(fid)}.ladder.json")):
        try:
            stored = json.loads(f.read_text(encoding="utf-8"))
            break
        except (OSError, ValueError):
            continue
    if stored is None or stored.get("max_ticks") is None or stored.get("seed") is None:
        raise KeyError(f"fixture {fid!r} is not in the pool and no stored ladder game of {version_id} has its facts")
    pool = P.load_pool()
    ds = (pool.get("dataset") or {}).get("path")
    rec = load_records(str(paths.records_dataset(ds, mid)))[mid]
    last = int(stored["max_ticks"]) - int(G.END_PAD_TICKS)
    rows, _dropped = P.seats_of({"rec": rec, "last_ticks": {int(slot): last}, "fidelity": None}, None)
    row = next(r for r in rows if int(r["slot"]) == int(slot))
    fx = {"fid": fid, "seat": seat, "seed": int(stored["seed"]), "opp_kind": RECORDED, "seat_row": row,
          "dataset": ds, "fixture_source": f"rebuilt from the record ({stored.get('fid')} stored game of "
                                            f"{version_id}: seed and max_ticks)"}
    fx["opp_kind"] = R.opp_kind_of_fixture(fx)
    return fx


def _p2_from(sets: Sequence[str]) -> Any:
    from ladder_lib.params2 import SearchV2Params, parse_overrides

    return SearchV2Params().with_(**parse_overrides(list(sets or ())))


def main_search2_one(argv: Sequence[str] | None = None) -> int:
    """``ladder.py search2-one``: one S1 search (or, ``--v1``, v1's search written to ``r<j>/v1base/search/``)."""
    from bloonsim.league import game as G
    from bloonsim.league.bots import TIERS

    from ladder_lib.params import out_dir

    ap = argparse.ArgumentParser(prog="tools/ladder.py search2-one", description="Search v2 (S1), one fixture.")
    ap.add_argument("--fid", required=True)
    ap.add_argument("--version", required=True)
    ap.add_argument("--round", type=int, required=True, dest="j")
    ap.add_argument("--loadout", default="own", help="own, pro or q_<A>+<B>+<C> (S8)")
    ap.add_argument("--tier", default=LADDER_TIER, choices=sorted(TIERS))
    ap.add_argument("--cap-s", type=float, default=None)
    ap.add_argument("--set", nargs="*", default=[], help="NAME=value overrides of SearchV2Params")
    ap.add_argument("--tag", default="", help="a suffix of the result file (variants of one seat)")
    ap.add_argument("--engine", default=None, help="the engine root's name, recorded in the result")
    ap.add_argument("--v1", action="store_true", help="run v1's search (the baseline) into r<j>/v1base/")
    ap.add_argument("--beam", type=int, default=None, help="--v1: override v1's BEAM")
    ap.add_argument("--allow-hash-seed", action="store_true")
    a = ap.parse_args(list(argv) if argv is not None else None)
    hs = G.hash_seed_problem()
    if hs is not None and not a.allow_hash_seed:
        print(f"search2-one {a.fid}: refused: {hs}", file=sys.stderr)
        return 2
    version = G.resolve_version(a.version)
    fx = fixture_any(a.fid, str(version.get("id")), a.loadout)
    print(f"fixture {a.fid}: {fx.get('fixture_source')}", flush=True)
    od = out_dir(str(version.get("id")), a.loadout, a.j)
    if a.v1:
        import dataclasses

        from ladder_lib.params import LadderParams
        from ladder_lib.search import search_round, summary

        params = LadderParams()
        if a.beam is not None:
            params = dataclasses.replace(params, BEAM_EARLY=int(a.beam), BEAM_LATE=int(a.beam))
        res = search_round(fx, version, a.j, a.loadout, params, od / "v1base", a.tier, a.cap_s)
        res["engine"] = a.engine
        print(summary(res))
        return 0
    res = search2_round(fx, version, a.j, a.loadout, _p2_from(a.set), od, a.tier, a.cap_s, a.tag, a.engine)
    print("\n".join(report_lines(res, frontier=False)))
    return 0


def main_search2(argv: Sequence[str] | None = None) -> int:
    """``ladder.py search2``: :func:`main_search2_one` per fixture in child processes (``version.game_cmd``,
    PYTHONHASHSEED=0), one at a time by default. ``--engine pinned`` (default): the version's pinned worktree is
    the root (its engine and bot, as v1's ``search``); ``--engine here``: this worktree's root."""
    from bloonsim.league import game as G
    from bloonsim.league import version as V
    from bloonsim.league.bots import TIERS
    from bloonsim.league.takeover import run_procs

    from ladder_lib.game import safe, script_path
    from ladder_lib.params import out_dir

    ap = argparse.ArgumentParser(prog="tools/ladder.py search2", description="Search v2 (children).")
    ap.add_argument("--version", required=True)
    ap.add_argument("--round", type=int, required=True, dest="j")
    ap.add_argument("--fids", nargs="+", required=True)
    ap.add_argument("--loadout", default="own", help="own, pro or q_<A>+<B>+<C> (S8)")
    ap.add_argument("--tier", default=LADDER_TIER, choices=sorted(TIERS),
                    help="the budget tier of the replayed bot game (default the ladder's, params.LADDER_TIER)")
    ap.add_argument("--procs", type=int, default=1)
    ap.add_argument("--cap-s", type=float, default=1200.0, help="wall cap per search (the child stops itself)")
    # item 10 (2026-11-13): main's current build by default (this worktree's root: the simulator fixes, track
    # powers on the path line); "pinned" = the version's own worktree (its old engine and its bot)
    ap.add_argument("--engine", default="here", choices=("pinned", "here"))
    ap.add_argument("--set", nargs="*", default=[])
    ap.add_argument("--tag", default="")
    ap.add_argument("--v1", action="store_true")
    ap.add_argument("--beam", type=int, default=None)
    a = ap.parse_args(list(argv) if argv is not None else None)
    version = G.resolve_version(a.version)
    vid = str(version.get("id"))
    if a.engine == "here" or a.version == "worktree":
        root = Path(__file__).resolve().parents[2]
    else:
        root = V.pinned_path(vid)
    if not V.engine_built(root):
        print(f"search2: {root}: no built engine", file=sys.stderr)
        return 2
    eng = f"{a.engine}:{root.name}"
    tag = a.tag or ("" if a.engine == "pinned" else "engine-here")
    od = out_dir(vid, a.loadout, a.j)
    jobs = []
    # the child stops its own search in time for its finals (v2: 240 s before the cap; v1: 90 s, so it gets 150 s
    # less); the parent stops a child at the cap itself
    child_cap = float(a.cap_s) - (150.0 if a.v1 else 0.0)
    for fid in expand_fids(a.fids):
        cmd = V.game_cmd(root, str(script_path()), "search2-one", "--fid", fid, "--version", a.version, "--round",
                         str(a.j), "--loadout", a.loadout, "--tier", a.tier, "--cap-s", str(child_cap),
                         "--engine", eng,
                         *(["--tag", tag] if tag else []), *(["--set", *a.set] if a.set else []),
                         *(["--v1"] if a.v1 else []), *(["--beam", str(a.beam)] if a.beam is not None else []))
        sub = "v1base" if a.v1 else "search2"
        jobs.append((fid, cmd, od / sub / "_proc" / f"{safe(fid)}_r{a.j}{('.' + tag) if tag else ''}.log"))
    print(f"search2 {vid} r{a.j} {a.loadout} {a.tier}: {len(jobs)} fixtures, {a.procs} at a time, root {root}"
          f"{' (v1 baseline)' if a.v1 else ''}", flush=True)
    t0 = time.perf_counter()

    def done(fid: str, rc: Any, log: Path) -> None:
        print(f"{fid}: rc {rc} (log {log})", flush=True)

    run_procs(jobs, a.procs, float(a.cap_s), done)
    print(f"search2: wall {time.perf_counter() - t0:.0f} s -> {od}")
    return 0


def main_frontier_one(argv: Sequence[str] | None = None) -> int:
    """``ladder.py frontier-one --fid F --version V --round J [--set ...]``: the defence frontier of one seat alone
    (S5's check): ``search2`` with ``FRONTIER_ONLY=True`` (tag ``frontier``), then the staircase printed."""
    from ladder_lib.game import safe
    from ladder_lib.params import out_dir

    ap = argparse.ArgumentParser(prog="tools/ladder.py frontier-one", description="The defence frontier of a seat.")
    ap.add_argument("--fid", required=True)
    ap.add_argument("--version", required=True)
    ap.add_argument("--round", type=int, required=True, dest="j")
    ap.add_argument("--loadout", default="own", help="own, pro or q_<A>+<B>+<C> (S8)")
    ap.add_argument("--cap-s", type=float, default=1200.0)
    ap.add_argument("--set", nargs="*", default=[])
    ap.add_argument("--tag", default="frontier")
    a = ap.parse_args(list(argv) if argv is not None else None)
    rc = main_search2(["--version", a.version, "--round", str(a.j), "--fids", a.fid, "--loadout", a.loadout,
                       "--cap-s", str(a.cap_s), "--tag", a.tag, "--set", "FRONTIER_ONLY=True", *a.set])
    if rc:
        return rc
    from bloonsim.league import game as G

    vid = str(G.resolve_version(a.version).get("id"))
    f = out_dir(vid, a.loadout, a.j) / "search2" / f"{safe(a.fid)}_r{a.j}.{a.tag}.json"
    if not f.is_file():
        print(f"frontier-one: no result {f}", file=sys.stderr)
        return 1
    res = json.loads(f.read_text(encoding="utf-8"))
    df = res.get("defence_frontier") or {}
    print(f"frontier {a.fid} r{a.j}: budget {df.get('budget')} tested {df.get('tested')} wall {df.get('wall_s')} s "
          f"counts {json.dumps(df.get('counts'))}")
    mc = df.get("mono_check") or {}
    print(f"MONO_CHECK tried {mc.get('tried')} violated {mc.get('violated')} superset pruning "
          f"{mc.get('superset_pruning')}")
    for v in mc.get("violations") or []:
        print(f"    violation {json.dumps(v)}")
    print(f"needed_defence {df.get('needed_defence')}")
    for st in df.get("staircase") or []:
        print(f"  cost {st['cost']:>8} leak {st['leak']:>4} set {st['set']}")
    zero = [st for st in df.get("staircase") or [] if float(st["leak"]) <= 1e-9]
    print(f"cheapest zero-leak set: {zero[0] if zero else None}")
    for name, x in (res.get("seeds") or {}).items():
        print(f"seed {name}: vector {x.get('vector')} line {x.get('line')}")
    print(f"forced {res.get('forced_vectors')}")
    return 0


def covers_lines(res: Mapping[str, Any], moves: bool = True) -> list[str]:
    """The item-1 report of a result file: per stage, the record replay against the translated line, the holes."""
    out = [f"covers {res.get('fid')} r{res.get('round')} {res.get('loadout')} window {res.get('window')} "
           f"engine {res.get('engine')}"]
    for r_, cv in sorted((res.get("covers") or {}).items(), key=lambda kv: int(kv[0])):
        p, e, q = cv.get("search") or {}, cv.get("exact") or {}, cv.get("poll") or {}
        out.append(f"  stage r{r_}: record replay lives lost at {cv.get('record_life_drops')} end tick "
                   f"{cv.get('record_end_tick')} terms {json.dumps(cv.get('record_terms'))}")
        out.append(f"  stage r{r_}: record {cv.get('record_vector')} | items at the search's decision points "
                   f"{p.get('vector')} | at every poll {q.get('vector')} | at the pro's ticks {e.get('vector')} | "
                   f"moves {p.get('n_moves')} (delay to the decision point mean {p.get('delay_mean')} max "
                   f"{p.get('delay_max')} ticks) holes {p.get('n_holes')} {json.dumps(p.get('holes'))} excluded "
                   f"{json.dumps(p.get('excluded') or {})}")
    sm = res.get("summary") or {}
    if sm:
        out.append(f"  P_record {json.dumps(sm.get('P_record'))} | P_sim {sm.get('P_sim')} | record - sim "
                   f"{sm.get('P_record_minus_P_sim')} | round clock {(res.get('round_clock') or {}).get('mode')}")
    last = (res.get("covers") or {}).get(str(res.get("round"))) or {}
    if moves:
        for m in (last.get("search") or {}).get("moves") or []:
            out.append(f"    {m['tick']:>6} (at {str(m['at']):>6}) r{m['round']} {m['act']:<36} -> "
                       f"{m['item'] or '-'} {m['how'] or ''}{('HOLE: ' + m['hole']) if m['hole'] else ''}"
                       f"{('EXCLUDED: ' + m['excluded']) if m.get('excluded') else ''}"
                       f"{(' ' + json.dumps(m['why'])) if m.get('why') else ''}")
    for seat, x in (res.get("seed_records") or {}).items():
        out.append(f"  record {seat}: " + json.dumps({k: v for k, v in x.items()} if isinstance(x, dict) else x))
    return out


def expand_fids(fids: Sequence[str]) -> list[str]:
    """``all`` (round 7 item 9): every ladder seat of the pool (``pool.ladder_seats``: league and P-only seats), as
    ``<seat>~s``; ``map:<name>``: the seats of one map; any other entry as given."""
    out: list[str] = []
    seats = None
    for f in fids:
        if f == "all" or str(f).startswith("map:"):
            if seats is None:
                from bloonsim.league import pool as PO

                seats = PO.ladder_seats(PO.load_pool() or {})
            m = None if f == "all" else str(f)[4:]
            out.extend(f"{s['seat']}~s" for s in seats if m is None or str(s.get("map")) == m)
        else:
            out.append(str(f))
    return list(dict.fromkeys(out))


def main_search2_covers(argv: Sequence[str] | None = None) -> int:
    """``ladder.py search2-covers --version V --round J --fids F... [--loadout own|pro] [--set ...]``: item 1 (is
    the pro's line inside the search space?): ``search2`` with ``COVERS_ONLY=True`` (tag ``covers``), then each
    seat's report (:func:`covers_lines`)."""
    from ladder_lib.game import safe
    from ladder_lib.params import out_dir

    ap = argparse.ArgumentParser(prog="tools/ladder.py search2-covers", description="P inside the search space?")
    ap.add_argument("--fids", nargs="+", required=True)
    ap.add_argument("--version", required=True)
    ap.add_argument("--round", type=int, required=True, dest="j")
    ap.add_argument("--loadout", default="own", help="own, pro or q_<A>+<B>+<C> (S8)")
    ap.add_argument("--cap-s", type=float, default=1200.0)
    ap.add_argument("--set", nargs="*", default=[])
    ap.add_argument("--tag", default="covers")
    ap.add_argument("--engine", default="here", choices=("pinned", "here"))
    ap.add_argument("--no-moves", action="store_true")
    ap.add_argument("--procs", type=int, default=1)
    a = ap.parse_args(list(argv) if argv is not None else None)
    fids = expand_fids(a.fids)
    rc = main_search2(["--version", a.version, "--round", str(a.j), "--fids", *fids, "--loadout", a.loadout,
                       "--cap-s", str(a.cap_s), "--tag", a.tag, "--engine", a.engine, "--procs", str(a.procs),
                       "--set", "COVERS_ONLY=True", *a.set])
    if rc:
        return rc
    from bloonsim.league import game as G

    vid = str(G.resolve_version(a.version).get("id"))
    for fid in fids:
        f = out_dir(vid, a.loadout, a.j) / "search2" / f"{safe(fid)}_r{a.j}.{a.tag}.json"
        if not f.is_file():
            print(f"search2-covers: no result {f}")
            continue
        print("\n".join(covers_lines(json.loads(f.read_text(encoding="utf-8")), moves=not a.no_moves)))
    return 0


def _acts(x: Mapping[str, Any]) -> str:
    """A scored line's actions on one row: ``tick item[+item] $cost; ...``."""
    ln = x.get("line") or []
    out = []
    for a in ln:
        what = a[1] if isinstance(a[1], str) else "+".join(a[1])
        out.append(f"{a[0]} {what}" + (f" ${a[2]:.0f}" if len(a) > 2 and a[2] else ""))
    return "; ".join(out) or "-"


def _line_v(x: Mapping[str, Any]) -> list[float] | None:
    """A scored line's [lives, fw_near, fw_end]: its ``v``, else built from ``lives`` / ``fw_near`` / ``fw_end``."""
    v = x.get("v")
    if v is None:
        try:
            v = [x["lives"], x["fw_near"], x["fw_end"]]
        except KeyError:
            return None
    try:
        return [float(e) for e in list(v)[:3]] if len(v) >= 3 and all(e is not None for e in list(v)[:3]) else None
    except (TypeError, ValueError):
        return None


def verdict_rows(res: Mapping[str, Any], life_price: float, eps: float = 0.0) -> list[dict[str, Any]]:
    """Every scored line of a search2 result judged as the ladder judges it against the recorded pro at Tc
    (``summary.P_record.vector_at_Tc``): W = FW + ``life_price`` x lives; V1 fails when W is behind P's W at both
    horizons (by more than ``eps``), V2 fails when behind on lives and on FW at both horizons; ``dead_next`` when
    the line's whole verdict says the bot dies in the round after the window. Order: F, the seed lines not in F,
    the forced bot line, the forced pro line."""
    P = ((res.get("summary") or {}).get("P_record") or {}).get("vector_at_Tc")
    try:
        pv = [float(e) for e in P[:3]] if P is not None and len(P) >= 3 else None
    except (TypeError, ValueError):
        pv = None
    lp = float(life_price)
    items: list[tuple[str, Mapping[str, Any]]] = []
    F = list(res.get("F") or [])
    f_vs = [_line_v(x) for x in F]
    for i, x in enumerate(F):
        items.append((f"F{i}", x))
    for i, x in enumerate(res.get("F_seeds") or []):
        v = _line_v(x)
        if v is not None and v in f_vs:
            continue
        items.append((f"F_seed{i}", x))
    for lab, key in (("forced:bot", "bot"), ("forced:pro", "pro_forced")):
        if res.get(key):
            items.append((lab, res[key]))
    rows = []
    for fallback, x in items:
        v = _line_v(x)
        if v is None:
            continue
        label = x.get("found_by") or (f"seed:{x['seed']}" if x.get("seed") is not None else fallback)
        why = (x.get("whole") or {}).get("why")
        why = why if isinstance(why, str) else None
        dead = bool(why and why.startswith("bot dead"))
        r: dict[str, Any] = {"label": label, "v": v, "W_near": v[1] + lp * v[0], "W_end": v[2] + lp * v[0],
                             "dead_next": dead, "whole_why": why, "beats_P_whole": x.get("beats_P_whole"),
                             "line": x.get("line")}
        if pv is None:
            r.update({k: None for k in ("P_W_near", "P_W_end", "d_lives", "d_fw_near", "d_fw_end", "d_W_near",
                                        "d_W_end", "V1", "V2", "passes")})
        else:
            pwn, pwe = pv[1] + lp * pv[0], pv[2] + lp * pv[0]
            v1 = r["W_near"] < pwn - eps and r["W_end"] < pwe - eps
            v2 = v[0] < pv[0] and v[1] < pv[1] and v[2] < pv[2]
            r.update({"P_W_near": pwn, "P_W_end": pwe, "d_lives": v[0] - pv[0], "d_fw_near": v[1] - pv[1],
                      "d_fw_end": v[2] - pv[2], "d_W_near": r["W_near"] - pwn, "d_W_end": r["W_end"] - pwe,
                      "V1": v1, "V2": v2, "passes": not v1 and not v2 and not dead})
        rows.append(r)
    return rows


def verdict_lines(res: Mapping[str, Any], life_price: float, eps: float = 0.0,
                  show_actions: str = "passing") -> list[str]:
    """:func:`verdict_rows` printed: a header (seat, P at Tc and its W), one line per scored line, the actions of
    the passing lines (or of the closest one when none passes; ``show_actions="none"``: no actions), and the best
    line by the verdict (the passing line with the largest W near margin)."""
    rows = verdict_rows(res, life_price, eps)
    P = ((res.get("summary") or {}).get("P_record") or {}).get("vector_at_Tc")
    pw = (rows[0]["P_W_near"], rows[0]["P_W_end"]) if rows else (None, None)
    r1 = (lambda x: None if x is None else round(float(x), 1))
    out = [f"verdict {res.get('fid')} r{res.get('round')} {res.get('loadout')} tag {res.get('tag')!r}: life price "
           f"{life_price} eps {eps} | P at Tc {P} | P W near {r1(pw[0])} end {r1(pw[1])}"]
    passing = [r for r in rows if r["passes"]]
    scored = [r for r in rows if r["d_W_near"] is not None]
    closest = max(scored, key=lambda r: r["d_W_near"]) if scored else None
    shown = [] if show_actions == "none" else (passing or ([closest] if closest else []))
    for r in rows:
        if r["V1"] is None:
            st = "n/a(no P)"
        elif r["V1"] or r["V2"]:
            st = "fail(" + ",".join(n for n in ("V1", "V2") if r[n]) + ")"
        else:
            st = "PASS"
        if r["dead_next"]:
            st += "+dead_next"
        out.append(f"{st:<20} {r['label']:<24} v {r['v']} W near {r1(r['W_near'])} end {r1(r['W_end'])} | d lives "
                   f"{r1(r['d_lives'])} fw_near {r1(r['d_fw_near'])} fw_end {r1(r['d_fw_end'])} W_near "
                   f"{r1(r['d_W_near'])} W_end {r1(r['d_W_end'])}")
        if any(r is s for s in shown):
            out.append(f"    actions: {_acts(r)}")
    if passing:
        b = max(passing, key=lambda r: r["d_W_near"])
        out.append(f"passing {len(passing)} of {len(rows)}; best by verdict: {b['label']} v {b['v']}")
    elif closest:
        out.append(f"passing 0 of {len(rows)}; none passes; closest: {closest['label']} v {closest['v']} d_W_near "
                   f"{r1(closest['d_W_near'])} d_W_end {r1(closest['d_W_end'])}")
    else:
        out.append(f"passing 0 of {len(rows)}; none passes; no P vector at Tc to judge against")
    return out


def report_lines(res: Mapping[str, Any], frontier: bool = True) -> list[str]:
    """A readable report of a search2 file: status, counts, checks (violations first), named lines, frontier."""
    acts = _acts

    def one(label: str, x: Mapping[str, Any] | None) -> list[str]:
        if not x:
            return [f"{label}: -"]
        return [f"{label}: lives {x.get('lives')} | cash {x.get('cash')} | income {x.get('income')} | farm_rate "
                f"{x.get('farm_rate')} | sell {x.get('sell_total')} | liquid {x.get('liquid')} (clock "
                f"{x.get('liquid_clock')}) | hold1 lost {x.get('hold1_lost')} | FW near {x.get('fw_near')} end "
                f"{x.get('fw_end')} | T {x.get('T')} | towers {x.get('towers')}", f"    actions: {acts(x)}"]

    c = res.get("counts") or {}
    out = [f"search2 {res.get('fid')} r{res.get('round')} {res.get('loadout')} tier {res.get('tier')} tag "
           f"{res.get('tag')!r} engine "
           f"{res.get('engine')}: exhaustive {res.get('exhaustive')} nodes {c.get('nodes')} ticks "
           f"{c.get('step_ticks')} finished {c.get('finished')} prehold frontier {res.get('prehold_frontier')} "
           f"frontier {res.get('frontier_size')} wall {res.get('wall_s')} s",
           f"fixture {res.get('fixture_source')}; main run digest equal to the stored game: "
           f"{(res.get('main') or {}).get('ladder_json_digest_equal')}",
           f"counts {json.dumps(c, sort_keys=True)}", f"time {json.dumps(res.get('time'), sort_keys=True)}"]
    for name, ck in sorted((res.get("checks") or {}).items(), key=lambda kv: -int(kv[1].get("violated") or 0)):
        out.append(f"check {name}: tried {ck.get('tried')} violated {ck.get('violated')} worst {ck.get('worst')} "
                   f"skipped {ck.get('skipped')} fallback {ck.get('fallback')}")
        for v in (ck.get("violations") or [])[:5]:
            out.append(f"    {json.dumps(v)}")
    out.append(f"status {res.get('status')} gap {res.get('gap')} open nodes {res.get('open_nodes')} proves P "
               f"unbeatable {res.get('proves_P_unbeatable')} P vector {res.get('P_vector')} root bound "
               f"{res.get('root_bound')} forced beats F {res.get('forced_beats_F')} F size {res.get('F_size')}")
    out.append(f"claim {res.get('claim')} ({res.get('claim_note')}); window {res.get('window')}; P_sim "
               f"{res.get('P_sim_vector')} in F {res.get('P_sim_in_F')} proved unbeatable "
               f"{res.get('P_sim_proved_unbeatable')}")
    sm = res.get("summary") or {}
    if sm:
        out.append(f"summary: best {(sm.get('best') or {}).get('v')} (seed {(sm.get('best') or {}).get('seed')}) | "
                   f"P_record {(sm.get('P_record') or {}).get('vector')} at Tc "
                   f"{(sm.get('P_record') or {}).get('vector_at_Tc')} | P_sim {sm.get('P_sim')} | record - sim "
                   f"{sm.get('P_record_minus_P_sim')} | vs record {(sm.get('best_vs_P_record') or {}).get('diff')} "
                   f"| vs sim {(sm.get('best_vs_P_sim') or {}).get('diff')} | lottery {sm.get('pro_lottery_dropped')}"
                   f" | longer {sm.get('longer')} | {sm.get('search_lines_file') or sm.get('error')}")
        bw = (sm.get("best") or {}).get("whole") or {}
        if bw:  # round 6: the best line's whole verdict, short
            out.append(f"  best whole: p_source {bw.get('p_source')} cls {bw.get('cls')} lives {bw.get('lives')} "
                       f"W near {bw.get('W_near')} end {bw.get('W_end')} T {bw.get('T')} | P lives {bw.get('P_lives')} "
                       f"W near {bw.get('P_W_near')} end {bw.get('P_W_end')} | beats P whole "
                       f"{(sm.get('best') or {}).get('beats_P_whole')}")
        ff = [(x.get("v"), x.get("found_by")) for x in (res.get("F") or [])]
        if ff:
            out.append(f"  F found_by: {ff}")
    bx = res.get("bound_explain")
    if bx:
        for k_ in ("root", "root_end", "best"):
            if isinstance(bx.get(k_), dict):
                out.append(f"  bound {k_}: " + json.dumps({a: (round(b, 2) if isinstance(b, float) else b)
                                                           for a, b in bx[k_].items() if a not in ("chains", "line")}))
        if bx.get("error"):
            out.append(f"  bound explain error {bx['error']}")
    for st_ in res.get("stages") or []:
        out.append(f"  stage r{st_.get('round')}: starts {st_.get('starts')} claim {st_.get('claim')} passes "
                   f"{json.dumps(st_.get('passes'))} seeds {st_.get('seeds')} wall {st_.get('wall_s')}")
    for r_, tr in sorted((res.get("trace") or {}).items()):  # round 7 item 1
        if not isinstance(tr, dict) or tr.get("error"):
            out.append(f"  trace r{r_}: {tr.get('error') if isinstance(tr, dict) else tr}")
            continue
        out.append(f"  trace r{r_}: bot rows replayed {tr.get('record_vector')} holes {tr.get('holes')}")
        out.append(f"  trace r{r_}: bot line {tr.get('vector')} steps {len(tr.get('line') or [])} | search reached "
                   f"{tr.get('deepest')} purchases along it; first node per purchase {tr.get('hits')}")
        for k_ in ("before", "after"):
            w = tr.get(k_) or {}
            out.append(f"    walk vs F {k_}: followed {w.get('followed')}/{w.get('steps')} decisions "
                       f"{w.get('decisions')} end {w.get('end')} end dominated by F {w.get('end_dominated_by_F')} "
                       f"cut {w.get('cut')} shifts (step, its tick, matched at) {w.get('shifts')}")
            for row in (w.get("rows") or [])[:40]:
                out.append(f"      d{row['depth']} t{row['tick']} step {row['step']} want {row['want']} rank "
                           f"{row['rank']}/{row['subsets']} not offered {row['not_offered']} asleep {row['asleep']} "
                           f"bound dominated {row['bound_dominated']} ub_near {row['ub_near']} cash {row.get('cash')} "
                           f"cost {row.get('want_cost')}")
    if res.get("bound_error"):
        out.append(f"BOUND ERROR {json.dumps(res.get('bound_error'))}")
    out.append(f"policy {json.dumps(res.get('policy_counts'))} power refused {res.get('power_refused')} price cache "
               f"{res.get('price_cache')} bound calls {res.get('bound_calls')}")
    for name, x in (res.get("seeds") or {}).items():
        out.append(f"seed {name}: vector {x.get('vector')} kept {x.get('kept')} plan {x.get('plan')}")
    df = res.get("defence_frontier")
    if df:
        out.append(f"defence frontier: needed {df.get('needed_defence')} tested {df.get('tested')} budget "
                   f"{df.get('budget')} wall {df.get('wall_s')} s counts {json.dumps(df.get('counts'))} mono "
                   f"{json.dumps({k: v for k, v in (df.get('mono_check') or {}).items() if k != 'violations'})}")
        for st in df.get("staircase") or []:
            out.append(f"    staircase cost {st['cost']} leak {st['leak']} set {st['set']}")
    out += one("bot", res.get("bot")) + one("pro forced", res.get("pro_forced")) + one("P (run P)", res.get("P"))
    out += one("best at start lives", res.get("best_at_start_lives"))
    out += one(f"best economy (paid {res.get('best_economy_lives_paid')} lives)", res.get("best_economy"))
    if frontier:
        for i, x in enumerate(res.get("frontier") or []):
            out += one(f"frontier {i} ({x.get('name')})", x)
        for i, x in enumerate(res.get("F") or []):
            out.append(f"F {i}: v {x.get('v')} towers {x.get('towers')} powers {x.get('powers_used')}")
            out.append(f"    actions: {acts(x)}")
    return out


def compare_F(res_a: Mapping[str, Any], res_b: Mapping[str, Any], tol_lives: int = 0,
              tol_cash: float = 0.0) -> list[str]:
    """F of run ``a`` against F of run ``b`` on (lives, FW near, FW end): the members of each not dominated by a
    member of the other within the tolerances (a line of ``a`` beats ``b`` when no line of ``b`` has lives within
    ``tol_lives`` and both FW within ``tol_cash``), and whether the two vector sets are equal."""
    def vs(r: Mapping[str, Any]) -> list[tuple]:
        return [(x, tuple(float(v) for v in x["v"][:3])) for x in (r.get("F") or [])]

    A, B = vs(res_a), vs(res_b)

    def covered(v: tuple, others: list) -> bool:
        return any(o[0] >= v[0] - tol_lives and o[1] >= v[1] - tol_cash and o[2] >= v[2] - tol_cash
                   for _x, o in others)

    a_beats = [x for x, v in A if not covered(v, B)]
    b_beats = [x for x, v in B if not covered(v, A)]
    eq = sorted(v for _x, v in A) == sorted(v for _x, v in B)
    out = [f"F a {len(A)} b {len(B)}; vector sets equal {eq}; tolerance lives {tol_lives} cash {tol_cash}",
           f"lines of a not covered by b: {len(a_beats)}; lines of b not covered by a: {len(b_beats)}"]
    for lab, xs in (("a beats b", a_beats), ("b beats a", b_beats)):
        for x in xs[:10]:
            out.append(f"  {lab}: v {x.get('v')} towers {x.get('towers')} line {x.get('line')}")
    return out


#: item 9 (2026-11-13): F's own measure (lives, FW near, FW end; the scored columns both versions write), not v1's
#: frontier columns (hold1_lost, income, farm rate, liquid)
COMPARE_DIMS = (("lives", 1), ("fw_near", 1), ("fw_end", 1))


def compare_v1(res2: Mapping[str, Any], res1: Mapping[str, Any]) -> list[str]:
    """Check (b) of brief S1: v2's named lines against v1's, and every v1 frontier line against v2's lines (searched
    and forced) on v1's frontier dimensions without powers: a v1 line no v2 line equals-or-dominates is listed,
    marked when it holds targeting flips (A-F1: listed, not a failure)."""
    def vec(x: Mapping[str, Any]) -> list[float] | None:
        try:
            return [float(s) * float(x[k] if x.get(k) is not None else (x["liquid"] if k == "liquid_clock" else
                                                                          None)) for k, s in COMPARE_DIMS]
        except (TypeError, KeyError, ValueError):
            return None

    def flips(x: Mapping[str, Any]) -> int:
        """v1's free moves on the line: targeting flips, powers, abilities (policies in v2, A-F1 / A-F3 / A-F2)."""
        return sum(1 for a in (x.get("line") or []) if isinstance(a[1], str) and
                   any(k in a[1] for k in ("tgt:", "power:", "ability:")))

    out = []
    for k in ("best_at_start_lives", "best_economy"):
        a, b = res2.get(k) or {}, res1.get(k) or {}
        out.append(f"{k}: v2 fw_near {a.get('fw_near')} (lives {a.get('lives')}) vs v1 {b.get('fw_near')} (lives "
                   f"{b.get('lives')}): {'ok' if (a.get('fw_near') or -1e18) >= (b.get('fw_near') or -1e18) - 1e-6 else 'BELOW'}"
                   f"; v1's line has {flips(b)} free moves (targeting / power / ability)")
    mine = [v for v in (vec(x) for x in list(res2.get("frontier") or []) + list(res2.get("F") or [])) if v is not None]
    bad = 0
    for i, x in enumerate(res1.get("frontier") or []):
        v = vec(x)
        if v is None:
            continue
        if any(all(m >= w - 1e-6 for m, w in zip(mv, v)) for mv in mine):
            continue
        bad += 1
        nf = flips(x)
        if any(isinstance(a[1], str) and a[1].startswith(("bot:", "pro:")) for a in (x.get("line") or [])):
            out.append(f"  (v1 frontier {i} extends a forced line's prefix: v2 S1 does not expand forced prefixes)")
        out.append(f"v1 frontier {i} ({x.get('name')}) not covered by v2 ({'free moves: ' + str(nf) if nf else 'NO free moves'}):"
                   f" lives {x.get('lives')} fw_near {x.get('fw_near')} fw_end {x.get('fw_end')}")
    out.append(f"v1 frontier lines not covered by v2: {bad} of {len(res1.get('frontier') or [])}")
    return out


def main_search2_show(argv: Sequence[str] | None = None) -> int:
    """``ladder.py search2-show --version V --round J --fid F [--tag T] [--v1] [--verdict [--life-price X]]``: print
    a search2 file (``--v1``: the v1 baseline file of ``search2 --v1``, printed by v1's ``search-show`` report;
    ``--verdict``: :func:`verdict_lines`). ``--version worktree`` is resolved to this worktree's version id; any
    other value is the folder id itself."""
    from ladder_lib.game import safe
    from ladder_lib.params import out_dir

    ap = argparse.ArgumentParser(prog="tools/ladder.py search2-show", description="Print a search2 result.")
    ap.add_argument("--version", required=True)
    ap.add_argument("--round", type=int, required=True, dest="j")
    ap.add_argument("--fid", required=True)
    ap.add_argument("--loadout", default="own", help="own, pro or q_<A>+<B>+<C> (S8)")
    ap.add_argument("--tag", default="")
    ap.add_argument("--v1", action="store_true")
    ap.add_argument("--no-frontier", action="store_true")
    ap.add_argument("--compare-v1", action="store_true", help="check (b) of S1 against the v1 file (v1base, else "
                                                              "the stored search/)")
    ap.add_argument("--against", default=None, help="compare F with the run of this tag (a = --tag, b = this)")
    ap.add_argument("--covers", action="store_true", help="print the item-1 report of the file")
    ap.add_argument("--tol-lives", type=int, default=0)
    ap.add_argument("--tol-cash", type=float, default=0.0)
    ap.add_argument("--verdict", action="store_true", help="print every scored line judged against P at Tc (V1, V2, "
                                                           "dead next round) instead of the report")
    ap.add_argument("--life-price", type=float, default=20.0, help="W = FW + this x lives (--verdict)")
    a = ap.parse_args(list(argv) if argv is not None else None)
    vid = a.version
    if a.version == "worktree":
        from bloonsim.league import game as G

        vid = str(G.resolve_version(a.version).get("id"))
    od = out_dir(vid, a.loadout, a.j)
    if a.against is not None:
        fa = od / "search2" / f"{safe(a.fid)}_r{a.j}{('.' + a.tag) if a.tag else ''}.json"
        fb = od / "search2" / f"{safe(a.fid)}_r{a.j}{('.' + a.against) if a.against else ''}.json"
        print(f"a {fa}\nb {fb}")
        print("\n".join(compare_F(json.loads(fa.read_text(encoding="utf-8")),
                                  json.loads(fb.read_text(encoding="utf-8")), a.tol_lives, a.tol_cash)))
        return 0
    if a.v1:
        from ladder_lib.search import report_lines as v1_report

        f = od / "v1base" / "search" / f"{safe(a.fid)}_r{a.j}.json"
        print("\n".join(v1_report(json.loads(f.read_text(encoding="utf-8")), frontier=not a.no_frontier)))
        return 0
    f = od / "search2" / f"{safe(a.fid)}_r{a.j}{('.' + a.tag) if a.tag else ''}.json"
    res2 = json.loads(f.read_text(encoding="utf-8"))
    if a.covers:
        print("\n".join(covers_lines(res2)))
        return 0
    if a.verdict:
        print("\n".join(verdict_lines(res2, a.life_price)))
        return 0
    print("\n".join(report_lines(res2, frontier=not a.no_frontier)))
    if a.compare_v1:
        for f1 in (od / "v1base" / "search" / f"{safe(a.fid)}_r{a.j}.json", od / "search" / f"{safe(a.fid)}_r{a.j}.json"):
            if f1.is_file():
                print(f"--- against v1 {f1}")
                print("\n".join(compare_v1(res2, json.loads(f1.read_text(encoding="utf-8")))))
                break
    return 0


__all__ = ["Node", "Search2", "main_search2", "main_search2_one", "main_search2_show", "report_lines",
           "search2_round", "verdict_lines", "verdict_rows"]
