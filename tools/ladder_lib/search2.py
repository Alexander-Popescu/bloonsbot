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

SCHEMA = "ladder-search/2-s1"
PREHOLD_DIMS = (("lives", 1), ("income", 1), ("farm_rate", 1), ("liquid", 1), ("defspend", 1), ("powers", 1))


# ------------------------------------------------------------------------------------------------------------------
# nodes
# ------------------------------------------------------------------------------------------------------------------
class Node:
    """A decision-point node (brief S1 item 2). ``forced`` is None for a searched line (v1's ``score_line`` reads
    ``r obs line forced T dead defspend spend``)."""

    __slots__ = ("r", "obs", "line", "seen", "sleep", "spend", "defspend", "done", "dead", "T", "forced", "name",
                 "offer", "n_dp", "pending", "liquid", "farm_rate", "fw")

    def __init__(self, r: Any, line: list, seen: frozenset = frozenset(), sleep: dict | None = None,
                 spend: float = 0.0, defspend: float = 0.0, n_dp: int = 0) -> None:
        self.r, self.line, self.seen = r, line, seen
        self.sleep: dict[str, float] = dict(sleep or {})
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
            "forced_ticks")}
        self.refused_by: dict[str, int] = {}
        self.t: dict[str, float] = {k: 0.0 for k in ("step", "observe", "items", "tt", "checks", "subsets")}
        self.capped = False
        self.node_capped = False
        self.open_nodes = 0
        self.tt_exact: dict[int, list] = {}
        self.tt_group: dict[tuple, list] = {}
        self.checks: dict[str, dict[str, Any]] = {
            "M1": {"tried": 0, "violated": 0, "worst": None, "skipped": 0, "violations": []},
            "TT_exact": {"tried": 0, "violated": 0, "worst": None, "violations": []},
            "TT_canonical": {"tried": 0, "violated": 0, "worst": None, "violations": []}}
        self.finished: list[dict[str, Any]] = []
        self.forced_done: dict[str, Node] = {}
        self.t0 = time.perf_counter()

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
        busy = bool(getattr(o.my_board, "collectables", None)) or any(
            str(t.type_name) in self.isrc.eco for t in _towers(o))
        if busy:
            ticks = min(ticks, int(self.p.POLL_TICKS))
        return ticks

    def _poll_refused(self, n: Node) -> bool:
        """True when one of the node's pending purchase seqs was refused (the result poll of its rollout)."""
        bad = False
        for seq, acc, why in n.r.poll_results():
            if int(seq) in n.pending:
                n.pending.discard(int(seq))
                if not acc:
                    bad = True
                    self.refused_by[str(why)] = self.refused_by.get(str(why), 0) + 1
        return bad

    # ---- items ----
    def _items(self, n: Node) -> list:
        t = time.perf_counter()
        its = self.isrc.items_for(n.obs, n.r, int(n.r.round))
        self.t["items"] += time.perf_counter() - t
        return its

    def _offer(self, n: Node) -> list:
        """The awake affordable items of ``n`` (sleeping keys that disappeared are dropped)."""
        its = self._items(n)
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
            off = self._offer(n)
            if any(i.key not in n.seen for i in off):
                n.offer = off
                return True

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
                if len(cand) > k:
                    if nc <= cash + 1e-6:
                        cut[0] = True
                    continue
                if nc <= cash + 1e-6:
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
        return (int(r.tick), self.isrc.board_key(o), r.queue_len(self.me), r.queue_len(self.opp),
                r.inflight_sends(self.me), r.inflight_sends(self.opp), self._bloon_hash(o), len(cols),
                round(sum(float(c.value) for c in cols), 1), _powers_left(o))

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

    def _fw_vec(self, x: Node) -> tuple[int, float, float]:
        """(lives, FW near, FW end) of an end node, liquid moved to the main run's T(j+1) by income."""
        o = x.obs
        cash = float(o.me.cash or 0.0)
        sell = sum(float(t.sell_value or 0.0) for t in _towers(o))
        inc = float(o.me.income or 0.0)
        Tm = int(self.T_main.get(self.j + 1, x.T or x.r.tick))
        liq = cash + sell + inc * (Tm - int(x.T or x.r.tick)) / self.payout
        fr = self.isrc.src.farm_rate(o)
        pay, rounds = self.near
        fwn = liq + inc * pay + fr * rounds * float(self.lp.FARM_COLLECT)
        pe, re_ = self.ctx.end(self.j, Tm, self.gd)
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
                    ra.submit(self.me, act, at_tick=tick)
            a = self._run_out(ra)
            rb = n.r.clone()
            for it in submit_order(list(C)):
                for act in it.actions():
                    rb.submit(self.me, act, at_tick=tick)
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
                b.r.submit(self.me, act, at_tick=late_tick)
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
                if x.kind not in self.exempt:
                    self.exempt.add(x.kind)
                    ck.setdefault("fallback", []).append(f"kind {x.kind} exempt from sleep from node "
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
                seqs.add(int(r.submit(self.me, act, at_tick=tick).seq))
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
            if self.p.SLEEP and x.kind != "sell" and x.kind not in self.exempt:
                sleep[x.key] = float(x.cost)
                self.c["asleep_cut"] += 1
                if _sample(self.p.M1_CHECK, "m1", tick, x.key, repr(n.line), repr(sorted(inC))):
                    self._m1_check(n, C, x)
        line = n.line + [[tick, sorted(inC), round(cost, 1)]] if C else n.line
        ch = Node(r, line, frozenset(seen), sleep, n.spend + cost,
                  n.defspend + sum(i.cost for i in C if i.defence), n.n_dp + 1)
        ch.pending = seqs
        ch.obs = n.obs
        self.c["nodes"] += 1
        if not self.advance(ch, bool(C)):
            self.c["refused"] += 1
            return None
        return ch

    def _enter(self, n: Node, stack: list) -> None:
        if self._tt(n):
            return
        cash = float(n.obs.me.cash or 0.0)
        subs = self.subsets(n.offer, cash)
        self.c["decisions"] += 1
        self.c["offers_sum"] += len(n.offer)
        self.c["offers_max"] = max(self.c["offers_max"], len(n.offer))
        self.c["subsets_sum"] += len(subs)
        stack.append(_Frame(n, subs))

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
        row = {"n": n, "lives": 0 if n.dead else max(0, int(n.r.lives(self.me))),
               "income": round(float(o.me.income or 0.0), 2), "farm_rate": float(n.farm_rate),
               "liquid": round(n.liquid, 2), "defspend": round(n.defspend, 2),
               "powers": sum(u for _p, u in _powers_left(o))}
        vec = [float(s) * float(row[k]) for k, s in PREHOLD_DIMS]
        keep = []
        for x in self.finished:
            xv = x["_v"]
            if all(a >= b - 1e-9 for a, b in zip(xv, vec)):
                if all(abs(a - b) <= 1e-9 for a, b in zip(xv, vec)):
                    self.c["final_merged"] += 1
                else:
                    self.c["final_dominated"] += 1
                return
            if not all(b >= a - 1e-9 for a, b in zip(xv, vec)):
                keep.append(x)
            else:
                self.c["final_dominated"] += 1
        row["_v"] = vec
        keep.append(row)
        self.finished = keep

    # ---- the loop ----
    def run(self) -> None:
        root = Node(self.root.clone(), [])
        self._observe(root)
        root.offer = self._offer(root)
        stack: list[_Frame] = []
        self._enter(root, stack)
        while stack:
            if (time.perf_counter() - self.t0) > self.cap_s:
                self.capped = True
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
            if ch.done:
                self._finish(ch)
                continue
            self._enter(ch, stack)
            if self.c["nodes"] % 2000 == 0:
                print(f"nodes {self.c['nodes']} stack {len(stack)} finished {self.c['finished']} frontier "
                      f"{len(self.finished)} ticks {self.c['step_ticks']} tt {len(self.tt_exact)} "
                      f"wall {time.perf_counter() - self.t0:.0f} s", flush=True)
        self.open_nodes = sum(len(f.subsets) - f.i for f in stack)

    # ---- forced lines (brief S1 item 8: replayed with all their own actions, prefixes not expanded) ----
    def forced(self, name: str, rows: Sequence[tuple]) -> Node:
        c = self.root.clone()
        for at, rnd, _s, _q, a in rows:
            if int(rnd) <= self.j:
                c.submit(self.me, a, at_tick=max(int(at), int(c.tick)))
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


# ------------------------------------------------------------------------------------------------------------------
# one search
# ------------------------------------------------------------------------------------------------------------------
def search2_round(fixture: Mapping[str, Any], version: Mapping[str, Any], j: int, loadout: str, p2: Any,
                  out_dir: Path, tier: str = "fast", cap_s: float | None = None, tag: str = "",
                  engine: str | None = None) -> dict[str, Any]:
    """The whole S1 search of one fixture and round (module docstring); the result dict is also written."""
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
                           "loadout": loadout, "tag": tag, "engine": engine, "params": p2.to_dict(),
                           "ladder_params": lp.to_dict()}
    main = replay_main(fixture, version, tier, loadout, j, sdir / f"{sf}_r{j}{suffix}_main.jsonl.gz")
    gs = main["gs"]
    gd, me, opp = gs.gd, int(gs.b), int(gs.p)
    mid = str(fixture["seat_row"]["match_id"])
    T_main = main["round_ticks"]
    res.update({"map": gs.game["map"], "bot_slot": me, "bot_towers": gs.game["bot_towers"],
                "opp_towers": gs.game["opp_towers"], "loadout_note": gs.loadout_note,
                "main": {"round_ticks": T_main, "digest": main["digest"], "wall_s": main["wall_s"],
                         "forks": main["forks"], "snaps": main["snaps"]}})
    res["fixture_source"] = fixture.get("fixture_source")
    lg = Path(out_dir) / f"{sf}.ladder.json"
    if lg.is_file():  # v1's check: the in-process main run is the stored ladder game
        try:
            g0 = json.loads(lg.read_text(encoding="utf-8"))
            res["main"]["ladder_json_digest_equal"] = (g0.get("digest") == main["digest"]) if \
                int(g0.get("k") or 0) == j and int(g0.get("hold_rounds") or 1) == 1 else None
            res["main"]["ladder_json_bot_snap"] = ((g0.get("snaps") or {}).get(str(j)) or {}).get("bot")
        except (OSError, ValueError):
            pass
    root = main["root"]
    opp_rows = [x for x in main["pro_rows"] if int(x[2]) == opp]
    for at, rnd, _s, _q, a in opp_rows:
        if int(rnd) <= j and int(at) >= int(root.tick):
            root.submit(opp, a, at_tick=int(at))
    hold_rows = [x for x in opp_rows if int(x[1]) == j + 1]
    bot_rows = [x for x in main["bot_rows"] if int(x[1]) <= j]
    pl = pro_line(root, gd, me, opp, j, [], gs.dataset, mid, tuple(gs.cfg.loadouts[me].towers))
    pro_rows = [x for x in pl["rows"] if int(x[1]) <= j]
    res["pro_line_stats"] = {k: v for k, v in pl["stats"].items() if k != "react"}
    res["pro_line_dropped"] = pl["dropped"]
    res["pro_line_T"] = pl["T"]
    refs = {}
    for f in sorted(ref_dir().glob("*.json")):
        try:
            refs[f.stem] = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    ref = refs.get(mid) or load_ref(mid)
    ctx = Context(refs)
    near = ctx.near(j, lp.NEAR_ROUNDS, gd)
    st = root.state
    asrc = AtomSource.build(st, me, gd, tuple(gs.cfg.loadouts[me].towers), j, lp,
                            [x[4] for x in pro_rows if type(x[4]).__name__ == "PlaceTower"])
    spot_classes = None
    if p2.SPOTS_V2:
        from ladder_lib.spots2 import apply_spots

        spot_classes = apply_spots(asrc, st, me, gd, p2, [x[4] for x in pro_rows
                                                          if type(x[4]).__name__ == "PlaceTower"])
    isrc = ItemSource(asrc, p2)
    res["spots"] = isrc.spot_table()
    res["spot_classes"] = spot_classes
    res["atom_notes"] = asrc.notes
    powers0 = sum(int(getattr(tr, "max_uses", 0)) - int(getattr(tr, "uses", 0))
                  for tr in getattr(st.players[me], "powers", ()) or ())
    cap = float(p2.SEARCH_CAP_S if cap_s is None else cap_s) - (time.perf_counter() - t0) - 240.0
    s = Search2(root, gd, me, opp, j, isrc, p2, lp, near, ctx, T_main, max(60.0, cap))
    s.run()
    for name, rows in (("bot", bot_rows), ("pro", pro_rows)):
        s.forced(name, rows)
    # finals (v1's columns)
    game_base = {"fid": fid, "seat": fixture.get("seat") or fixture["seat_row"].get("seat"), "map": gs.game["map"],
                 "bot_slot": me, "start": gs.start, "bot_towers": gs.game["bot_towers"],
                 "opp_towers": gs.game["opp_towers"],
                 "snaps": {k: v for k, v in main["snaps"].items() if int(k) < j}}
    front = list(s.finished)
    res["prehold_frontier"] = len(front)
    if len(front) > int(p2.FINALS):
        front = _round_robin(front, int(p2.FINALS))
    tf = time.perf_counter()
    kw = dict(me=me, opp=opp, j=j, gd=gd, hold_rows=hold_rows, T_main=T_main, params=lp, ref=ref, ctx=ctx,
              game_base=game_base, powers0=powers0)
    lines = [score_line(x["n"], name="search2", **kw) for x in front]
    forced_scored = {}
    for name, n in s.forced_done.items():
        forced_scored[name] = score_line(n, name=f"forced:{name}", **kw)
        forced_scored[name]["line"] = [[int(r_[0]), _act_str(r_[4])] for r_ in (bot_rows if name == "bot" else pro_rows)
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
    start_lives = int(gs.start["lives"][me]) if j <= 1 else int((main["snaps"].get(str(j - 1)) or {})
                                                                   .get("bot", {}).get("lives", 0))
    def fwn(x: Mapping[str, Any]) -> float:
        return float(x["fw_near"] if x.get("fw_near") is not None else -1e18)

    # v1's semantics (the forced lines count) and the searched lines alone
    best_full = max([x for x in allx if int(x["lives"]) >= start_lives], key=fwn, default=None)
    best_any = max(allx, key=fwn, default=None)
    best_full_s = max([x for x in lines if int(x["lives"]) >= start_lives], key=fwn, default=None)
    best_any_s = max(lines, key=fwn, default=None)
    dom_fw = [x for x in allx if P and dominates(x, P, ("fw_near", "fw_end"))]
    dp_n = max(1, s.c["finished"])
    approx = {"built": list(BUILT_S1) + (list(BUILT_S2) if p2.SPOTS_V2 else []),
              "window_rounds": [j], "look": "S1: round j only (LOOK_ROUNDS / LOOK_MODE are S6)",
              "targeting": "engine default at placement, never changed (A-F1; TARGET_* are S3)",
              "abilities": "none fired (ABILITY_RULE is S3)", "powers": "never used (A-F3)",
              "eco_sends": "none (eco streams are S3)", "bananas": "collected at every poll",
              "sells": f"items from round {p2.SELL_FROM_ROUND}; rule (s) not built",
              "submit_order": "sells first, then canonical index",
              "spots": "S2 coverage classes" if p2.SPOTS_V2 else "v1's spot lists (AtomSource)",
              "POLL_TICKS": p2.POLL_TICKS, "MAX_SET": p2.MAX_SET, "SLEEP": p2.SLEEP,
              "SLEEP_EXEMPT_KINDS_end": sorted(s.exempt), "TT_CANONICAL": p2.TT_CANONICAL,
              "TT_CANONICAL_end": s.canon_on, "D1": "sleep-subset form (no intersection)",
              "forced_lines": "replayed whole; prefixes not expanded"}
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
        "exhaustive": not (s.c["set_cut"] or s.capped or s.node_capped),
        "time": {**{k: round(v, 1) for k, v in s.t.items()}, "search_s": round(time.perf_counter() - s.t0, 1)},
        "wall_s": round(time.perf_counter() - t0, 1)})
    write_json(sdir / f"{sf}_r{j}{suffix}.json", res)
    return res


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

    from ladder_lib.params import out_dir

    ap = argparse.ArgumentParser(prog="tools/ladder.py search2-one", description="Search v2 (S1), one fixture.")
    ap.add_argument("--fid", required=True)
    ap.add_argument("--version", required=True)
    ap.add_argument("--round", type=int, required=True, dest="j")
    ap.add_argument("--loadout", default="own", choices=("own", "pro"))
    ap.add_argument("--tier", default="fast")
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
    from bloonsim.league.takeover import run_procs

    from ladder_lib.game import safe, script_path
    from ladder_lib.params import out_dir

    ap = argparse.ArgumentParser(prog="tools/ladder.py search2", description="Search v2 (children).")
    ap.add_argument("--version", required=True)
    ap.add_argument("--round", type=int, required=True, dest="j")
    ap.add_argument("--fids", nargs="+", required=True)
    ap.add_argument("--loadout", default="own", choices=("own", "pro"))
    ap.add_argument("--procs", type=int, default=1)
    ap.add_argument("--cap-s", type=float, default=1200.0, help="wall cap per search (the child stops itself)")
    ap.add_argument("--engine", default="pinned", choices=("pinned", "here"))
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
    for fid in a.fids:
        cmd = V.game_cmd(root, str(script_path()), "search2-one", "--fid", fid, "--version", a.version, "--round",
                         str(a.j), "--loadout", a.loadout, "--cap-s", str(child_cap), "--engine", eng,
                         *(["--tag", tag] if tag else []), *(["--set", *a.set] if a.set else []),
                         *(["--v1"] if a.v1 else []), *(["--beam", str(a.beam)] if a.beam is not None else []))
        sub = "v1base" if a.v1 else "search2"
        jobs.append((fid, cmd, od / sub / "_proc" / f"{safe(fid)}_r{a.j}{('.' + tag) if tag else ''}.log"))
    print(f"search2 {vid} r{a.j} {a.loadout}: {len(jobs)} fixtures, {a.procs} at a time, root {root}"
          f"{' (v1 baseline)' if a.v1 else ''}", flush=True)
    t0 = time.perf_counter()

    def done(fid: str, rc: Any, log: Path) -> None:
        print(f"{fid}: rc {rc} (log {log})", flush=True)

    run_procs(jobs, a.procs, float(a.cap_s), done)
    print(f"search2: wall {time.perf_counter() - t0:.0f} s -> {od}")
    return 0


def report_lines(res: Mapping[str, Any], frontier: bool = True) -> list[str]:
    """A readable report of a search2 file: status, counts, checks (violations first), named lines, frontier."""
    def acts(x: Mapping[str, Any]) -> str:
        ln = x.get("line") or []
        out = []
        for a in ln:
            what = a[1] if isinstance(a[1], str) else "+".join(a[1])
            out.append(f"{a[0]} {what}" + (f" ${a[2]:.0f}" if len(a) > 2 and a[2] else ""))
        return "; ".join(out) or "-"

    def one(label: str, x: Mapping[str, Any] | None) -> list[str]:
        if not x:
            return [f"{label}: -"]
        return [f"{label}: lives {x.get('lives')} | cash {x.get('cash')} | income {x.get('income')} | farm_rate "
                f"{x.get('farm_rate')} | sell {x.get('sell_total')} | liquid {x.get('liquid')} (clock "
                f"{x.get('liquid_clock')}) | hold1 lost {x.get('hold1_lost')} | FW near {x.get('fw_near')} end "
                f"{x.get('fw_end')} | T {x.get('T')} | towers {x.get('towers')}", f"    actions: {acts(x)}"]

    c = res.get("counts") or {}
    out = [f"search2 {res.get('fid')} r{res.get('round')} {res.get('loadout')} tag {res.get('tag')!r} engine "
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
    out += one("bot", res.get("bot")) + one("pro forced", res.get("pro_forced")) + one("P (run P)", res.get("P"))
    out += one("best at start lives", res.get("best_at_start_lives"))
    out += one(f"best economy (paid {res.get('best_economy_lives_paid')} lives)", res.get("best_economy"))
    if frontier:
        for i, x in enumerate(res.get("frontier") or []):
            out += one(f"frontier {i} ({x.get('name')})", x)
    return out


COMPARE_DIMS = (("lives", 1), ("hold1_lost", -1), ("income", 1), ("farm_rate", 1), ("liquid_clock", 1))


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
    mine = [v for v in (vec(x) for x in list(res2.get("frontier") or [])) if v is not None]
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
                   f" lives {x.get('lives')} hold1_lost {x.get('hold1_lost')} income {x.get('income')} farm_rate "
                   f"{x.get('farm_rate')} liquid_clock {x.get('liquid_clock')} fw_near {x.get('fw_near')}")
    out.append(f"v1 frontier lines not covered by v2: {bad} of {len(res1.get('frontier') or [])}")
    return out


def main_search2_show(argv: Sequence[str] | None = None) -> int:
    """``ladder.py search2-show --version V --round J --fid F [--tag T] [--v1]``: print a search2 file (``--v1``:
    the v1 baseline file of ``search2 --v1``, printed by v1's ``search-show`` report)."""
    from ladder_lib.game import safe
    from ladder_lib.params import out_dir

    ap = argparse.ArgumentParser(prog="tools/ladder.py search2-show", description="Print a search2 result.")
    ap.add_argument("--version", required=True)
    ap.add_argument("--round", type=int, required=True, dest="j")
    ap.add_argument("--fid", required=True)
    ap.add_argument("--loadout", default="own", choices=("own", "pro"))
    ap.add_argument("--tag", default="")
    ap.add_argument("--v1", action="store_true")
    ap.add_argument("--no-frontier", action="store_true")
    ap.add_argument("--compare-v1", action="store_true", help="check (b) of S1 against the v1 file (v1base, else "
                                                              "the stored search/)")
    a = ap.parse_args(list(argv) if argv is not None else None)
    od = out_dir(a.version, a.loadout, a.j)
    if a.v1:
        from ladder_lib.search import report_lines as v1_report

        f = od / "v1base" / "search" / f"{safe(a.fid)}_r{a.j}.json"
        print("\n".join(v1_report(json.loads(f.read_text(encoding="utf-8")), frontier=not a.no_frontier)))
        return 0
    f = od / "search2" / f"{safe(a.fid)}_r{a.j}{('.' + a.tag) if a.tag else ''}.json"
    res2 = json.loads(f.read_text(encoding="utf-8"))
    print("\n".join(report_lines(res2, frontier=not a.no_frontier)))
    if a.compare_v1:
        for f1 in (od / "v1base" / "search" / f"{safe(a.fid)}_r{a.j}.json", od / "search" / f"{safe(a.fid)}_r{a.j}.json"):
            if f1.is_file():
                print(f"--- against v1 {f1}")
                print("\n".join(compare_v1(res2, json.loads(f1.read_text(encoding="utf-8")))))
                break
    return 0


__all__ = ["Node", "Search2", "main_search2", "main_search2_one", "main_search2_show", "report_lines",
           "search2_round"]
