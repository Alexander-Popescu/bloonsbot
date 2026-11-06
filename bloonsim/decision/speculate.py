"""Background speculation (``bloonsim/decision/speculate.py``): the fork pool never idles between thinks.

Owner (2026-11-05): "you need more parallel simulations going in the background to judge different possibilities as
well." Today a think runs when its trigger fires and the 8 workers idle between thinks; the kill finder's verdict
can be 840 ticks old at send time (E10 match 9b: he built a Sniper 2-3 in that gap and a $9,000 ZOMG took 0 lives),
the survival table is searched only once a forecast fails, and a tier-4 / farm purchase is never judged unless a rule
asks for it.

Design (15 lines)
-----------------
1. A :class:`Speculator` owns a ranked queue of :class:`SpecItem` (state signature, question key, fork job, value)
   and a :class:`SpecCache` of :class:`Verdict` (key, signature, record, tick done, forks).
2. Four item kinds, each a builder: ``kill_item`` (a lattice kill plan x one pro-response / robust set against his
   CURRENT board), ``survive_item`` (a survival-table purchase, tier 4 and second placements included, against the
   field + the next round's naturals at depth), ``threat_item`` (his affordable plan next round against our board +
   our best reserve purchase), ``eco_item`` (farm #n / tier 4 of the main defence judged "still survives his best
   affordable rush next round").
3. Value = kind weight x closeness (a kill plan we can afford now > one $2,000 away; a survival purchase the cash pays
   > a dear one) x staleness (a key whose cached verdict is old or signature-stale ranks above a fresh one).
4. The player re-feeds the items every decision (``refresh``); items whose key is cached fresh for the same signature
   are skipped; a changed signature (his board / cash / lives, our board / cash) re-queues the kill items first.
5. Budget: items launch only when the think runner has no triggered think queued or running (``busy``) and a token
   bucket (``max_forks_per_s``, CycleBudget-style) has tokens; thinks always win, speculation uses idle workers only.
6. Launch: each item becomes a ``ThinkTicket(kind="spec", priority=4)`` + ``ThinkInput`` + ``run`` + ``finish``
   for ``SearchPlayer._launch``: no new plumbing, the runner's existing priority order and ``_collect`` apply.
7. ``finish`` stores the Verdict in the cache with the signature the item was built for; results from a stale
   signature are kept only as ``stale`` (readable with ``allow_stale`` for the send-time re-check's trend).
8. Consumers read first: ``cache.get(key, sig, now, max_age)`` returns a fresh Verdict or None; a hit skips the fork.
9. ``log_row`` gives one row per decision: queued / launched / hits / misses / age of the hit used.
10. Memory: one record per cached key (~1 KB), ``max_items`` keys (default 256) with LRU eviction: < 1 MB.
11. Cost: at most ``max_forks_per_s`` forks per second (default 4 = half the pool's steady throughput of ~8/s).
12. Determinism: with ``speculate.on`` false nothing is queued; the inline (simulator) mode never launches
    (``deferred`` only), so every existing fixture digest is unchanged.
13. Kill: the send-time re-check (``_kill_orders``) asks ``cache.get(kill_key(plan, rs), sig)``; a fresh "held" for
    the plan drops the order before the first send instead of sending into a Sniper 2-3.
14. Survive: a failing forecast asks the cache for ``survive_key(label)`` of each table purchase first; the scan's
    stage forks only the misses.
15. Threat / eco: the threat think reads ``threat_key``; the line's farm / tier-4 step asks ``eco_key`` before buying.

Hook for ``SearchPlayer`` (player.py; ~10 lines, I wire nothing here)
---------------------------------------------------------------------
::

    from bloonsim.decision.speculate import Speculator, THINK_KINDS           # imports
    self.spec = Speculator.from_behaviour(self.behaviour, workers=self.scfg.fork_workers)   # __init__
    # at the end of the act, after _collect and the triggered thinks' launches (self._deferred only):
    if self.spec is not None and self._deferred:
        self.spec.refresh(obs.tick, self.spec.signature(obs), self._spec_items(obs))
        if not self.think_runner.busy(THINK_KINDS):
            for tk, inp, run, finish in self.spec.launch(obs.tick):
                self._launch(obs, tk, inp, run, finish)
        self.orders.append(self.spec.log_line(obs))                      # one speculation row per decision
    # _spec_items(obs): [kill_item(...) for the lattice's top-K plans x kf.robust_sets()] + [survive_item(...) for the
    #   scan table's top purchases] + [threat_item(...) for his affordable plans] + [eco_item(...) for farm #n / tier 4]

Consumer read-first (killfinder.robust / vulnfinder.scan_fix; each a few lines, ``cache=None`` keeps today's path)::

    # killfinder, inside robust(v), before kf.fork(kf.kill_job(v.plan, rs, ...)):
    hit = cache.get(kill_key(v.plan, rs), sig, now) if cache is not None else None
    f = capped(hit.record) if hit is not None else capped(kf.fork(kf.kill_job(v.plan, rs, leak_hint=v.leak_tick)))
    # vulnfinder.scan_fix run_stage, before vf.fork(job):
    hit = cache.get(survive_key(c.label, hz), sig, now) if cache is not None else None
    o = hit.record if hit is not None else vf.fork(job)
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable, Hashable, Iterable, Mapping, Sequence

#: the triggered think kinds speculation yields to (``ThinkRunner.busy(THINK_KINDS)``)
THINK_KINDS = frozenset({"threat", "event", "survive", "kill", "counter", "curve", "loop", "scan"})
SPEC_KIND = "spec"
SPEC_PRIORITY = 4  # below loop (3): last (thinks.PRIORITY)
TICKS_PER_S = 60

#: kind weights of the value ranking (owner's order: the kill verdict fresh at send time first)
KIND_WEIGHT = {"kill": 4.0, "survive": 3.0, "threat": 2.0, "eco": 1.0}
#: default freshness per kind (ticks): a kill verdict must be younger than his reaction time, a survive verdict a round
DEFAULT_MAX_AGE = {"kill": 240, "survive": 600, "threat": 600, "eco": 900}


# ------------------------------------------------------------------------------------------------------------------
# keys and signatures
# ------------------------------------------------------------------------------------------------------------------

def kill_key(plan: Any, reactions: Sequence[str]) -> tuple:
    """The cache key of a kill plan x a reaction set (``KillFinder.kill_job`` identity without the leak hint)."""
    pk = getattr(plan, "key", plan)
    return ("kill", pk, tuple(reactions))


def survive_key(label: Any, horizon: int) -> tuple:
    return ("survive", str(label), int(horizon))


def threat_key(plan: Any, reserve: Any = None) -> tuple:
    return ("threat", getattr(plan, "key", plan), getattr(reserve, "label", reserve))


def eco_key(move: Any) -> tuple:
    return ("eco", getattr(move, "label", move))


def cached(cache: Any, key: tuple, sig: tuple | None, now: int) -> "Verdict | None":
    """The consumers' read-first on a :class:`Speculator` (its current signature when ``sig`` is None) or a
    :class:`SpecCache` (``sig`` required); None for no cache / a miss."""
    if cache is None:
        return None
    if isinstance(cache, Speculator):
        return cache.get(key, int(now), sig=sig)
    if sig is None:
        return None
    return cache.get(key, tuple(sig), int(now))


def board_hash(towers: Any) -> int:
    """A hash of a board (type, tiers / path, position per tower; order-free); 0 for none."""
    if not towers:
        return 0
    try:  # [W2 belief fix 2] aircraft are not towers (a flying plane's position changed the hash every tick)
        rows = sorted((str(getattr(t, "type_name", "")), int(getattr(t, "p1", 0) or 0), int(getattr(t, "p2", 0) or 0),
                       int(getattr(t, "x", 0) or 0), int(getattr(t, "y", 0) or 0)) for t in towers
                      if getattr(t, "kind", "tower") != "aircraft")
    except TypeError:
        return 0
    return hash(tuple(rows))


def signature(obs: Any) -> tuple:
    """The position of a decision, raw: (round, his board, his cash, his lives, our board, our cash). Duck-typed on
    the Observation: ``round``, ``cash`` / ``lives``, and ``board_hash`` / ``opp_board_hash`` / ``opp_cash`` /
    ``opp_lives`` when present (else 0). Whether a cached verdict still holds is :func:`same_position` per kind (the
    cash is never bucketed: e10_match11 keyed cash // 250 and every eco send / banana moved the bucket, 0 hits)."""
    g = lambda n, d=0: getattr(obs, n, d)  # noqa: E731
    return (int(g("round")), g("opp_board_hash"), float(g("opp_cash") or 0), int(g("opp_lives")),
            g("board_hash"), float(g("cash") or 0))


#: his cash moves a kill verdict only through his reactions' purchases: within max(OPP_CASH_ABS, OPP_CASH_REL x his
#: cash) of the cash it was forked with, the same position (one payout of his; a kill verdict lives 240 ticks)
OPP_CASH_ABS = 400.0
OPP_CASH_REL = 0.25


def same_position(kind: str, a: tuple | None, b: tuple | None, cost: float | None = None, *,
                  opp_abs: float = OPP_CASH_ABS, opp_rel: float = OPP_CASH_REL) -> bool:
    """Is position ``b`` the same as ``a`` (a verdict's) for the purpose of a ``kind`` verdict? The round always;
    kill: his board, his lives and his cash within the band above (our cash only decides affordability, which the
    consumer checks itself); threat: our board and his plan affordable (``cost`` <= his cash) in both; survive: our
    board and the purchase affordable (``cost`` <= our cash) in both; eco: that and his board. A signature of another
    shape (tests, the pre-raw format) must be equal."""
    if a is None or b is None:
        return a is b
    a, b = tuple(a), tuple(b)
    if a == b:
        return True
    if len(a) != 6 or len(b) != 6:
        return False
    r1, hb1, hc1, hl1, mb1, mc1 = a
    r2, hb2, hc2, hl2, mb2, mc2 = b
    if r1 != r2:
        return False
    try:
        hc1, hc2, mc1, mc2 = float(hc1), float(hc2), float(mc1), float(mc2)
    except (TypeError, ValueError):
        return False
    if kind == "kill":
        return hb1 == hb2 and hl1 == hl2 and abs(hc1 - hc2) <= max(float(opp_abs), float(opp_rel) * max(hc1, hc2))
    if kind == "threat":
        return mb1 == mb2 and (cost is None or (float(cost) <= hc1) == (float(cost) <= hc2))
    if mb1 != mb2 or (kind == "eco" and hb1 != hb2):
        return False
    return cost is None or (float(cost) <= mc1) == (float(cost) <= mc2)


# ------------------------------------------------------------------------------------------------------------------
# items, verdicts, cache
# ------------------------------------------------------------------------------------------------------------------

@dataclass(slots=True)
class SpecItem:
    """One question for the pool. ``job(ctx, stop)`` returns the fork record (a ``ForkOutcome`` / kill record);
    ``forks``: its estimated fork count (the budget's cost); ``closeness`` in (0, 1]: 1 = affordable / due now."""

    kind: str
    key: tuple
    sig: tuple
    job: Callable[[Any, Any], Any]
    closeness: float = 1.0
    forks: int = 1
    note: str = ""
    #: the purchase's / plan's price (:func:`same_position`'s affordability band); None: not part of the position
    cost: float | None = None

    def value(self, cache: "SpecCache", now: int) -> float:
        """Kind weight x closeness x staleness (2 when nothing is cached or the cached verdict is stale, 1 + age
        fraction otherwise)."""
        w = KIND_WEIGHT.get(self.kind, 1.0) * max(0.05, min(1.0, float(self.closeness)))
        v = cache.peek(self.key)
        if v is None or not cache.same(v, self.sig):
            return w * 2.0
        age = max(0, int(now) - v.tick)
        return w * (1.0 + min(1.0, age / max(1, cache.max_age(self.kind))))


@dataclass(slots=True)
class Verdict:
    key: tuple
    sig: tuple
    record: Any
    tick: int
    forks: int = 1
    kind: str = ""
    cost: float | None = None

    def age(self, now: int) -> int:
        return max(0, int(now) - self.tick)

    @property
    def verdict(self) -> str | None:
        return getattr(self.record, "verdict", None)


class SpecCache:
    """Verdicts by key, LRU-bounded. ``get`` is the consumers' read-first: a Verdict whose signature matches and
    whose age is within the kind's ``max_age`` (else None, counted as a miss). ``allow_stale`` returns a verdict of
    another signature too (the send-time re-check's trend, never a decision alone)."""

    def __init__(self, max_items: int = 256, max_age: Mapping[str, int] | None = None) -> None:
        self.max_items = int(max_items)
        self._age = dict(DEFAULT_MAX_AGE)
        if max_age:
            self._age.update({str(k): int(v) for k, v in max_age.items()})
        self._d: "OrderedDict[tuple, Verdict]" = OrderedDict()
        self.hits = 0
        self.misses = 0
        self.hit_ages: list[int] = []

    def max_age(self, kind: str) -> int:
        return int(self._age.get(kind, 600))

    def same(self, v: Verdict, sig: tuple | None) -> bool:
        """``sig`` is the position ``v`` was forked for (:func:`same_position` of its kind and price)."""
        return same_position(v.kind or str(v.key[0]), v.sig, sig, v.cost)

    def __len__(self) -> int:
        return len(self._d)

    def peek(self, key: tuple) -> Verdict | None:
        return self._d.get(key)

    def put(self, v: Verdict) -> None:
        self._d[v.key] = v
        self._d.move_to_end(v.key)
        while len(self._d) > self.max_items:
            self._d.popitem(last=False)

    def get(self, key: tuple, sig: tuple, now: int, max_age: int | None = None, *,
            allow_stale: bool = False) -> Verdict | None:
        v = self._d.get(key)
        if v is not None:
            lim = int(max_age) if max_age is not None else self.max_age(v.kind or str(key[0]))
            if (allow_stale or self.same(v, sig)) and v.age(now) <= lim:
                self._d.move_to_end(key)
                self.hits += 1
                self.hit_ages.append(v.age(now))
                return v
            if not allow_stale and not self.same(v, sig):
                del self._d[key]  # another position (same_position of its kind): discarded
        self.misses += 1
        return None

    def take_stats(self) -> tuple[int, int, int | None]:
        """(hits, misses, age of the oldest hit used) since the last call; counters reset."""
        h, m, ages = self.hits, self.misses, self.hit_ages
        self.hits, self.misses, self.hit_ages = 0, 0, []
        return h, m, (max(ages) if ages else None)


# ------------------------------------------------------------------------------------------------------------------
# the speculator
# ------------------------------------------------------------------------------------------------------------------

class Speculator:
    """The queue, the budget and the launch adapter (see the module docstring). ``max_forks_per_s``: the token
    bucket's refill (CycleBudget-style cap of the speculation's share of the pool); ``burst``: its capacity (the
    idle workers it may fill at once); ``workers``: the pool size (the launch cap per decision)."""

    def __init__(self, *, on: bool = True, max_forks_per_s: float = 4.0, burst: int | None = None, workers: int = 8,
                 max_items: int = 256, max_queue: int = 64, max_age: Mapping[str, int] | None = None,
                 ticks_per_s: int = TICKS_PER_S, kinds: Iterable[str] | None = None) -> None:
        self.on = bool(on)
        #: the item kinds queued (None: all); pro.json ``speculate.kinds``: only kinds a consumer reads first
        self.kinds = frozenset(str(k) for k in kinds) if kinds is not None else None
        self.rate = float(max_forks_per_s)
        self.workers = max(1, int(workers))
        self.burst = int(burst) if burst is not None else self.workers
        self.tokens = float(self.burst)
        self.ticks_per_s = int(ticks_per_s)
        self.max_queue = int(max_queue)
        self.cache = SpecCache(max_items=max_items, max_age=max_age)
        self._queue: list[SpecItem] = []
        self._inflight: dict[tuple, int] = {}  # key -> launch tick
        self._last_tick: int | None = None
        self.sig: tuple | None = None
        # per-decision counters (log_row resets them)
        self.n_queued = 0
        self.n_launched = 0
        self.n_done = 0
        self.n_dropped = 0
        self.total_launched = 0
        self.total_forks = 0

    @classmethod
    def from_behaviour(cls, behaviour: Any, *, workers: int = 8) -> "Speculator | None":
        """The ``speculate`` block of the behaviour (pro.json); None when absent or off."""
        # a Behaviour's params are flattened dotted keys ("speculate.on"): get("speculate") is None there (e10_match10b:
        # the knob was on in pro.json, from_behaviour returned None, no speculation ran live); read its block()
        get = getattr(behaviour, "get", None)
        blk = get("speculate") if get is not None else None
        if not isinstance(blk, Mapping) and callable(getattr(behaviour, "block", None)):
            blk = behaviour.block("speculate") or None
        if not isinstance(blk, Mapping) and get is not None and get("speculate.on") is not None:
            pre = "speculate."
            items = behaviour.items() if callable(getattr(behaviour, "items", None)) else ()
            blk = {k[len(pre):]: v for k, v in items if isinstance(k, str) and k.startswith(pre)}
        if not isinstance(blk, Mapping) or not blk.get("on", False):
            return None
        ages = {k[:-len("_max_age_ticks")]: int(v) for k, v in blk.items() if k.endswith("_max_age_ticks")}
        kinds = blk.get("kinds")
        return cls(on=True, max_forks_per_s=float(blk.get("max_forks_per_s", 4.0)), burst=blk.get("burst"),
                   workers=int(blk.get("workers", workers) or workers), max_items=int(blk.get("max_items", 256)),
                   max_queue=int(blk.get("max_queue", 64)), max_age=ages,
                   kinds=tuple(kinds) if isinstance(kinds, (list, tuple)) else None)

    signature = staticmethod(signature)

    # ---- queue ----
    def refresh(self, now: int, sig: tuple, items: Iterable[SpecItem]) -> int:
        """Replace the queue with ``items`` (the player's current questions), each stamped with ``sig``; items whose
        key is cached fresh for this signature or in flight are skipped; the rest ranked by value, ``max_queue`` kept.
        Returns the queue length. A changed signature forgets nothing (the cache's ``get`` discards on read) but
        every kill item's value doubles (stale), so his new board is judged first."""
        if not self.on:
            return 0
        self.sig = tuple(sig)
        keep: list[SpecItem] = []
        seen: set[tuple] = set()
        for it in items:
            if it.key in seen or it.key in self._inflight:
                continue
            seen.add(it.key)
            it.sig = self.sig
            if self.kinds is not None and it.kind not in self.kinds:
                continue  # a kind no consumer reads (speculate.kinds): never worth a fork
            v = self.cache.peek(it.key)
            if v is not None and self.cache.same(v, self.sig) and v.age(now) <= self.cache.max_age(it.kind) // 2:
                continue  # fresh enough: not worth a worker yet
            keep.append(it)
        keep.sort(key=lambda i: -i.value(self.cache, now))
        dropped = max(0, len(keep) - self.max_queue)
        self._queue = keep[:self.max_queue]
        self.n_queued += len(self._queue)
        self.n_dropped += dropped
        return len(self._queue)

    def _refill(self, now: int) -> None:
        if self._last_tick is not None and now > self._last_tick:
            self.tokens = min(float(self.burst), self.tokens + self.rate * (now - self._last_tick) / self.ticks_per_s)
        self._last_tick = int(now)

    def launch(self, now: int, free: int | None = None) -> list[tuple[Any, Any, Any, Any]]:
        """The items to hand to ``SearchPlayer._launch`` now: at most ``free`` (default: the workers less the
        in-flight items) and the budget's tokens. Each is ``(ThinkTicket, ThinkInput, run, finish)``; ``run(inp,
        stop, ctx)`` runs the job and ``finish(obs, inp, out, tm)`` stores the verdict."""
        if not self.on or not self._queue:
            self._refill(now)
            return []
        self._refill(now)
        room = (self.workers - len(self._inflight)) if free is None else int(free)
        out = []
        while self._queue and room > 0 and self.tokens >= 1.0:
            it = self._queue.pop(0)
            if it.key in self._inflight:
                continue
            self.tokens -= max(1, int(it.forks))
            room -= 1
            self._inflight[it.key] = int(now)
            self.n_launched += 1
            self.total_launched += 1
            out.append(self._adapt(it, now))
        return out

    def _adapt(self, it: SpecItem, now: int) -> tuple[Any, Any, Any, Any]:
        from bloonsim.decision.thinks import ThinkInput, ThinkOutput, ThinkTicket

        tk = ThinkTicket(query_id=f"{SPEC_KIND}@{int(now)}#{self.total_launched}", kind=SPEC_KIND,
                         launch_tick=int(now), ready_tick=int(now), priority=SPEC_PRIORITY)
        inp = ThinkInput(kind=SPEC_KIND, tick=int(now), round=0, state=None, qkind="SPEC", params={}, budget=None,
                         applies_at=None, extra={"item": it})
        job, key, kind, sig, forks, cost = it.job, it.key, it.kind, it.sig, int(it.forks), it.cost

        def run(inp_: Any, stop: Any, ctx: Any) -> Any:
            rec = job(ctx, stop)
            return ThinkOutput(answer=rec, spends=[(SPEC_KIND, forks, int(getattr(rec, "ticks", 0) or 0))],
                               extra={"key": key, "kind": kind, "sig": sig})

        def finish(obs: Any, inp_: Any, out: Any, tm: Any) -> None:
            # the verdict's age runs from the position it was forked for (the launch), not from its collection
            self.done(key, kind, sig, getattr(out, "answer", out), tick=int(now), forks=forks, cost=cost)

        return tk, inp, run, finish

    def done(self, key: tuple, kind: str, sig: tuple, record: Any, *, tick: int, forks: int = 1,
             cost: float | None = None) -> None:
        """A finished job: cached with the position it was built for (another position's too: ``get`` decides)."""
        self._inflight.pop(key, None)
        self.n_done += 1
        self.total_forks += int(forks)
        if record is None or getattr(record, "verdict", None) == "error":
            return
        self.cache.put(Verdict(key=key, sig=tuple(sig), record=record, tick=int(tick), forks=int(forks), kind=kind,
                               cost=None if cost is None else float(cost)))

    def fail(self, key: tuple) -> None:
        self._inflight.pop(key, None)

    @property
    def inflight(self) -> int:
        return len(self._inflight)

    # ---- consumers ----
    def get(self, key: tuple, now: int, *, sig: tuple | None = None, max_age: int | None = None,
            allow_stale: bool = False) -> Verdict | None:
        return self.cache.get(key, self.sig if sig is None else tuple(sig), now, max_age, allow_stale=allow_stale)

    def kill_fresh(self, plan: Any, reactions: Sequence[str], now: int) -> str | None:
        """The send-time re-check: the fresh cached verdict ("kill" / "held" / ...) of this plan x set, else None."""
        v = self.get(kill_key(plan, reactions), now)
        return None if v is None else v.verdict

    # ---- logging ----
    def log_row(self, now: int) -> dict[str, Any]:
        """One row per decision; the per-decision counters reset."""
        h, m, age = self.cache.take_stats()
        row = {"tick": int(now), "queued": self.n_queued, "launched": self.n_launched, "done": self.n_done,
               "dropped": self.n_dropped, "inflight": len(self._inflight), "hits": h, "misses": m, "hit_age": age,
               "cached": len(self.cache), "tokens": round(self.tokens, 2)}
        self.n_queued = self.n_launched = self.n_done = self.n_dropped = 0
        return row

    def log_line(self, obs: Any) -> str:
        r = self.log_row(int(getattr(obs, "tick", 0)))
        return (f"t{r['tick']} r{getattr(obs, 'round', '?')} speculate queued {r['queued']} launched {r['launched']} "
                f"done {r['done']} inflight {r['inflight']} hits {r['hits']} misses {r['misses']} "
                f"hit_age {r['hit_age']} cached {r['cached']} dropped {r['dropped']}")


# ------------------------------------------------------------------------------------------------------------------
# item builders (the player's _spec_items composes these)
# ------------------------------------------------------------------------------------------------------------------

def kill_item(kf: Any, plan: Any, reactions: Sequence[str], *, cash: float, leak_hint: int | None = None) -> SpecItem:
    """(1) a kill plan x one reaction set against his current board. ``closeness``: the plan's cost over our cash
    (affordable = 1)."""
    cost = float(getattr(plan, "cost", 0.0) or 0.0)
    close = 1.0 if cost <= float(cash) else max(0.1, float(cash) / cost)

    def job(ctx: Any, stop: Any) -> Any:
        return kf.fork(kf.kill_job(plan, tuple(reactions), leak_hint=leak_hint))

    return SpecItem("kill", kill_key(plan, reactions), (), job, closeness=close,
                    note=f"{getattr(plan, 'label', plan)} vs {'+'.join(reactions) or 'none'}")


def survive_item(fork_fn: Callable[[], Any], label: Any, *, cost: float, cash: float, horizon: int) -> SpecItem:
    """(2) a survival-table purchase (tier 4 / a second placement included) against the field at ``horizon``
    (the depth stage's 2 x horizon reaches the next round's naturals). ``fork_fn``: the scan's forker call."""
    close = 1.0 if float(cost) <= float(cash) else max(0.1, float(cash) / max(1.0, float(cost)))
    return SpecItem("survive", survive_key(label, horizon), (), lambda ctx, stop: fork_fn(), closeness=close,
                    note=str(label), cost=float(cost))


def threat_item(fork_fn: Callable[[], Any], plan: Any, *, his_cash: float, reserve: Any = None) -> SpecItem:
    """(3) his plan next round against our board + our best reserve purchase; closeness: his cash over its cost."""
    cost = float(getattr(plan, "cost", 0.0) or 0.0)
    close = 1.0 if cost <= float(his_cash) else max(0.1, float(his_cash) / cost)
    return SpecItem("threat", threat_key(plan, reserve), (), lambda ctx, stop: fork_fn(), closeness=close,
                    note=f"{getattr(plan, 'label', plan)}", cost=cost)


def eco_item(fork_fn: Callable[[], Any], move: Any, *, cost: float, cash: float) -> SpecItem:
    """(4) an economy move (farm #n, tier 4 of the main defence) judged "still survives his best affordable rush
    next round" (``fork_fn`` buys it at the fork point and runs his best plan)."""
    close = 1.0 if float(cost) <= float(cash) else max(0.1, float(cash) / max(1.0, float(cost)))
    return SpecItem("eco", eco_key(move), (), lambda ctx, stop: fork_fn(), closeness=close, note=str(move),
                    cost=float(cost))
