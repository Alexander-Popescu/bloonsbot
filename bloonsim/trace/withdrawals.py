"""Bank withdrawals inferred from a spectator record's cash samples.

A Battles TV replay is recorded on a spectator: both fields are mirrors, a mirror never sees its owner's
``WithdrawBank`` (no network event carries it; the dataset's ``battles_tv_replay`` records have none), and the owner's
cash reaches the mirror only as the periodic ``SetCash`` copy (``series[slot]`` rows ``[tick, cash, income, lives]``,
about every 2 s). A replay (``trace.propos.replay_record``, spectator mode, SetCash at every sample) therefore keeps
every deposit of a pro's bank up to its MaxMoney, the pro's replayed cash between samples misses what he withdrew, and
a later sale of the bank pays the full simulated balance (``match.match._do_sell``) where the real one paid what was
left.

The inference (:func:`infer_record`) replays the record once and reads, at every sample of a slot, the drift = the
sim's cash entering the sample's tick (its own ledger since the previous SetCash: payouts, collects, sells, sends,
purchases) minus the recorded cash. A withdrawal of W shows as a drift of about -W. Where the recorded cash jumped
above the sim's by more than :data:`JUMP_MIN`, the slot's banks whose simulated balances (deposits and interest are
the engine's, deterministic from the tier and the rounds) sum to the jump within ``max(TOL_ABS, TOL_REL x sum)`` are
withdrawn: the subset with the fewest banks that matches, then the smallest residual (a set of many small balances
fits almost any jump: DUEKMRR p1 drained 9 banks on a jump of 900). In order: the balances
now, then those at the slot's previous sample (a withdrawal just before a round start's interest step); each also
with one income payout added to or taken from the jump (the mirror pays income on the sim's own timer, out of phase
with the owner's, so one payout can fall in the other interval); a jump equal to one payout (within ``TOL_ABS``) is
left alone; so are [reversal] a jump the next :data:`REVERSAL_SAMPLES` samples take back (a plain replay without
withdrawals runs first and gives their drifts), [sale] a jump next to a sale of one of the seat's banks
(:data:`SALE_EXPLAINS`) and [collect] a jump of a whole number of the seat's crates (:data:`COLLECT_TOL`).
[resync] A jump of at least :data:`RESYNC_MIN` that nothing matches while a bank holds more than the jump
is that bank's whole withdrawal with a simulated balance above the real one (an earlier withdrawal missed): it is
withdrawn so later balances start right (``how`` "resync"; the replay pays the sim's balance there once). The
withdrawal is applied in the same replay at once (before the sample's SetCash, so every later balance starts from 0)
and stored at the engine tick before the sample (a later replay applies it before the sample is read).

Sidecar: ``<dataset>/withdrawals/<match_id>.json`` (``tools/build_withdrawals.py``; the inputs files are not touched):
``{"match_id", "params", "withdrawals": [{slot, tick (engine), tower_ordinal, amount, balance_sim, residual, group}],
"quality": {slot: {...}}}``. :func:`timed_actions` reads it as ``WithdrawBank`` inputs (placement-ordinal refs).
"""

from __future__ import annotations

import itertools
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Sequence

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.trace.inputs import TimedAction

SCHEMA = "bloonsim-inferred-withdrawals"
DIR = "withdrawals"
#: a recorded cash jump above the sim's (one sample interval) smaller than this is not looked at (collection timing
#: of bananas, 60-120 a pickup, is the usual noise)
JUMP_MIN = 250.0
#: a jump matches a set of banks when |jump - sum of their balances| <= max(TOL_ABS, TOL_REL x sum)
TOL_ABS = 150.0
TOL_REL = 0.10
#: at most this many banks (largest balances first) are combined to match one jump
MAX_BANKS = 12
#: [resync] a jump of at least this that no set of balances matches, while one of the slot's banks holds more than
#: the jump: that bank's simulated balance is above the real one (an earlier withdrawal was missed), the owner
#: withdrew it all (WithdrawBank pays the whole balance): it is withdrawn here too, so later balances start right
#: again (None: off). It can fire on pickups clicked late (DUEKHAP p1 35436: a jump of 3300 = 3 crates of 900 + one of
#: 600 emptied a bank of 10,297 the pro sold full at 37149, the sale then 11,456 short), but without it one missed
#: withdrawal leaves the bank above the real one for good (DUEKFTC p1, DUDOKRY p0: every later withdrawal unmatched,
#: the bank sold at 20,000 against an empty real one). tools/probe_cycle.py bank sales (60), within +-120 / undershoot
#: > 2,000 / overshoot > 2,000: on 10 / 17 / 10, off 10 / 15 / 16 (2026-11-13): kept on
RESYNC_MIN: float | None = 1000.0
#: [reversal] a jump that the next samples of the slot (up to this many) take back (the plain replay's jumps there sum
#: with it to within the tolerance) is a credit the sim books in a different sample interval (a crate or banana collected, an
#: income payout or a sale stamped across the sample), not a withdrawal (a withdrawal's cash stays: the drift after it is
#: the usual one). Measured on DUEKMRR p1: every +900 jump while its banks stood was followed by -900 (crate timing),
#: and the subset match drained the banks the pro sold full later; crate clicks lag up to several samples (DUEKHAP
#: p1). The number of later samples looked at (0: off).
REVERSAL_SAMPLES = 4
#: [collect] a jump within this of a whole number (1..COLLECT_MAX_K) of a pickup amount the seat has collected in the sim
#: (amounts of at least COLLECT_MIN: a crate, not a banana) is pickups the pro clicked in a different sample interval
#: than the sim's auto-collect (DUEKHAP p1: crates of 900 drift +-900 x k for minutes with no bank standing), not a
#: withdrawal (None: off)
COLLECT_TOL: float | None = 60.0
COLLECT_MIN = 300.0
COLLECT_MAX_K = 8
#: [sale] a jump in a sample interval next to a sale of one of the seat's banks (from the previous sample to the next
#: one) is that sale's error (the sold bank's simulated balance against the real one), not a withdrawal of another bank
SALE_EXPLAINS = True


@dataclass
class _Track:
    """The inference's per-slot bookkeeping."""

    found: list[dict[str, Any]] = field(default_factory=list)
    jumps: int = 0
    jumps_bank: int = 0  # jumps while the slot held a bank with a balance
    drift: list[tuple[int, float]] = field(default_factory=list)  # (engine tick, drift with the inferred ones)
    bank_ticks: list[int] = field(default_factory=list)  # engine ticks a bank of the slot stood
    unmatched: list[list[Any]] = field(default_factory=list)  # [tick, jump, the banks' balances] (first 30)
    payouts: int = 0  # jumps equal to one income payout (out of phase), left alone
    reversed: int = 0  # [reversal] jumps the next samples take back, left alone
    sale: int = 0  # [sale] jumps next to a sale of the seat's bank, left alone
    collect: int = 0  # [collect] jumps of a whole number of pickups, left alone


def _bank_sales(rec: dict[str, Any]) -> dict[int, list[int]]:
    """Per slot the engine ticks of its recorded sales of a bank (a BananaFarm at path-2 tier 3+; a Temple's sacrifice
    pays nothing and is left out)."""
    off = int(rec.get("tick_offset") or 0)
    out: dict[int, list[int]] = {0: [], 1: []}
    farms: dict[tuple[int, Any], list[int]] = {}
    for a in rec.get("actions") or ():
        p = int(a["p"])
        k = a.get("tower")
        if a["type"] == "PlaceTower" and a.get("tower_type") == "BananaFarm":
            farms[(p, k)] = [0, 0]
        elif a["type"] == "UpgradeTower" and (p, k) in farms and a.get("tiers"):
            farms[(p, k)] = list(a["tiers"])
        elif (a["type"] == "SellTower" and (p, k) in farms and int(farms[(p, k)][1]) >= 3
              and not a.get("sacrificed") and p in out):
            out[p].append(int(a["tick"]) - off)
    return out


def plain_jumps(rec: dict[str, Any], gd: "GameData", actions: Sequence["TimedAction"], until: int
                ) -> "_Hook":
    """The plain replay (no withdrawal): its hook, whose ``track[s].drift`` holds (engine tick, drift) per sample."""
    from bloonsim.trace import propos as P

    plain = _Hook(rec, detect=False)
    P.replay_record(rec, actions, gd, (), until=until, withdrawals=False, inject=plain, send_lag=0, send_rtt=None)
    return plain


def _samples(rec: dict[str, Any]) -> dict[int, list[tuple[int, float]]]:
    off = int(rec.get("tick_offset") or 0)
    out: dict[int, list[tuple[int, float]]] = {}
    for s in (0, 1):
        for row in (rec.get("series") or {}).get(str(s), []):
            if row[1] is None:
                continue
            out.setdefault(int(row[0]) - off, []).append((s, float(row[1])))
    return out


def _banks(ms: Any, s: int) -> list[tuple[int, float]]:
    return [(int(t.id), float(t.bank.balance)) for t in ms.sides[s].towers.values()
            if getattr(t, "bank", None) is not None and t.kind == "tower" and not t.flags.get("sold")]


def _best(jump: float, banks: Sequence[tuple[int, float]]) -> tuple[tuple[int, ...], float] | None:
    """The subset of ``banks`` (id, balance > 0) whose balances match ``jump`` within the tolerance with the fewest
    banks (then the smallest residual): (ids, residual), else None."""
    pool = sorted((b for b in banks if b[1] > 0.0), key=lambda b: -b[1])[:MAX_BANKS]
    best: tuple[float, int, tuple[int, ...]] | None = None
    for n in range(1, len(pool) + 1):
        for combo in itertools.combinations(pool, n):
            tot = sum(b[1] for b in combo)
            res = jump - tot
            if abs(res) > max(TOL_ABS, TOL_REL * tot):
                continue
            key = (n, abs(res), tuple(b[0] for b in combo))
            if best is None or key[:2] < best[:2]:
                best = key
        if best is not None:
            break  # [fewest] the fewest banks that match: a set of many small balances fits almost any jump
    return None if best is None else (best[2], jump - sum(b[1] for b in pool if b[0] in best[2]))


class _Hook:
    """``replay_record``'s ``inject``: reads the drift at every sample; with ``detect`` withdraws the matching banks."""

    def __init__(self, rec: dict[str, Any], detect: bool, plain: "_Hook | None" = None) -> None:
        self.samples = _samples(rec)
        self.detect = detect
        self.track = {0: _Track(), 1: _Track()}
        #: per slot the banks' balances at its previous sample (a withdrawal just before a round start's interest
        #: step matches the balance before it)
        self.prev: dict[int, dict[int, float]] = {0: {}, 1: {}}
        #: per slot its sample ticks in order, and [reversal] the plain replay's drift at each (``plain_jumps``)
        self.ticks = {s: sorted(t for t, xs in self.samples.items() if any(q == s for q, _c in xs)) for s in (0, 1)}
        self.pos = {s: {t: i for i, t in enumerate(self.ticks[s])} for s in (0, 1)}
        self.plain = {s: dict(plain.track[s].drift) for s in (0, 1)} if plain is not None else None
        self.bank_sales = _bank_sales(rec)
        #: [collect] per slot the pickup amounts (>= COLLECT_MIN) the sim has paid it so far; the events read up to
        self.picked: dict[int, set[float]] = {0: set(), 1: set()}
        self.ev_seen = 0

    def _collect(self, s: int, ms: Any, jump: float) -> bool:
        """[collect] ``jump`` is a whole number of one of the slot's pickup amounts (within COLLECT_TOL)."""
        if COLLECT_TOL is None:
            return False
        from bloonsim.match.events import EventKind

        evs = ms.events.events
        for e in evs[self.ev_seen:]:
            if e.kind == EventKind.COLLECTED and e.player in (0, 1):
                amt = float(e.data.get("amount") or 0.0)
                if amt >= COLLECT_MIN:
                    self.picked[int(e.player)].add(round(amt, 1))
        self.ev_seen = len(evs)
        for v in self.picked[s]:
            k = round(jump / v)
            if 1 <= k <= COLLECT_MAX_K and abs(jump - k * v) <= COLLECT_TOL:
                return True
        return False

    def _reversed(self, s: int, t: int, jump: float) -> bool:
        """[reversal] the next ``REVERSAL_SAMPLES`` samples' plain jumps take ``jump`` back (cumulative sum within the
        tolerance)."""
        if self.plain is None or not REVERSAL_SAMPLES:
            return False
        i = self.pos[s].get(t)
        if i is None:
            return False
        tol = max(TOL_ABS, TOL_REL * jump)
        cum = jump
        for nt in self.ticks[s][i + 1:i + 1 + REVERSAL_SAMPLES]:
            d = self.plain[s].get(nt)
            if d is None or self._sale(s, nt):
                # a bank's sale there: the plain replay pays the balance a real withdrawal had emptied, its drift is
                # no take-back (DUEKMRR p1 47755: +20000, then the plain sale of that bank -19838)
                return False
            cum -= d  # a later jump = -drift
            if abs(cum) <= tol:
                return True
        return False

    def _sale(self, s: int, t: int) -> bool:
        """[sale] a sale of one of the seat's banks from the previous sample (exclusive) to the next one."""
        if not self.bank_sales[s]:
            return False
        i = self.pos[s].get(t)
        ts = self.ticks[s]
        lo = ts[i - 1] if i else t - 120
        hi = ts[i + 1] if i is not None and i + 1 < len(ts) else t + 120
        return any(lo < x <= hi for x in self.bank_sales[s])

    def _match(self, s: int, jump: float, banks: list[tuple[int, float]], pay: float
               ) -> tuple[tuple[int, ...], float, dict[int, float], str] | None:
        # [payout] the mirror pays income on the sim's own timer, not in phase with the owner's: one payout (``pay``)
        # can sit in the record's interval and not the sim's, or the other way round
        prev = [(tid, self.prev[s][tid]) for tid, _b in banks if self.prev[s].get(tid, 0.0) > 0.0]
        for off, tag in ((0.0, ""), (pay, "+payout"), (-pay, "-payout")):
            if off and pay <= 0.0:
                continue
            got = _best(jump - off, banks)
            if got is not None:
                return got[0], got[1], dict(banks), "match" + tag
            got = _best(jump - off, prev)
            if got is not None:
                return got[0], got[1], dict(prev), "match_prev" + tag
        if RESYNC_MIN is not None and jump >= RESYNC_MIN:
            over = [(b - jump, tid, b) for tid, b in banks if b > jump]
            if over:
                _d, tid, b = min(over)
                return (tid,), jump - b, {tid: b}, "resync"
        return None

    def __call__(self, t: int, ms: Any, rr: Any) -> list["TimedAction"]:
        from bloonsim.match.actions import WithdrawBank
        from bloonsim.trace.inputs import TimedAction, ordinal_ref

        out: list[TimedAction] = []
        for s in (0, 1):
            banks = _banks(ms, s)
            if banks:
                self.track[s].bank_ticks.append(t)
        for s, rcash in self.samples.get(t, ()):
            tr = self.track[s]
            drift = float(ms.players[s].cash) - rcash
            jump = -drift
            banks = [b for b in _banks(ms, s) if b[1] > 0.0]
            if jump > JUMP_MIN:
                tr.jumps += 1
                if banks:
                    tr.jumps_bank += 1
                pl = ms.players[s]
                pay = float(pl.income) * float(getattr(pl, "income_multiplier", 1.0) or 1.0)
                if self.detect and banks and pay > 0.0 and abs(jump - pay) <= TOL_ABS:
                    tr.payouts += 1  # one income payout out of phase, not a withdrawal
                elif self.detect and banks and self._reversed(s, t, jump):
                    tr.reversed += 1  # a credit booked across the sample, taken back by the next ones
                elif self.detect and banks and SALE_EXPLAINS and self._sale(s, t):
                    tr.sale += 1  # the error of a bank's sale next to the sample
                elif self.detect and banks and self._collect(s, ms, jump):
                    tr.collect += 1  # pickups clicked in another sample interval
                elif self.detect and banks:
                    got = self._match(s, jump, banks, pay)
                    if got is None and len(tr.unmatched) < 30:
                        tr.unmatched.append([int(t), round(jump, 1), sorted(round(b) for _i, b in banks)])
                    if got is not None:
                        ids, res, bal, how = got
                        placed = rr.placed[s]
                        now = dict(banks)
                        for tid in ids:
                            if tid not in placed:
                                continue
                            k = placed.index(tid)
                            out.append(TimedAction(int(t), int(s), WithdrawBank(ordinal_ref(k))))
                            # amount: what the owner withdrew (the matched balance; a resync: the jump), balance_sim:
                            # the sim's balance at the sample
                            amt = bal[tid] if how != "resync" else jump
                            tr.found.append({"slot": int(s), "tick": int(t) - 1, "tower_ordinal": int(k),
                                             "amount": round(amt, 1), "balance_sim": round(now[tid], 1),
                                             "residual": round(res, 1), "group": len(ids), "jump": round(jump, 1),
                                             "how": how})
                            drift += now[tid]
                            now[tid] = 0.0
                        banks = list(now.items())
            self.prev[s] = {tid: b for tid, b in _banks(ms, s)}
            if self.detect:
                for w in out:
                    if int(w.player) == s:
                        k = -int(w.action.tower_id) - 1
                        tid = rr.placed[s][k]
                        self.prev[s][tid] = 0.0
            tr.drift.append((int(t), drift))
        return out


def _window_error(tr: _Track, lo: int, hi: int, drift: Sequence[tuple[int, float]]) -> dict[str, Any]:
    xs = [abs(d) for t, d in drift if lo <= t <= hi]
    return {"samples": len(xs), "abs_sum": round(sum(xs), 1), "abs_mean": round(sum(xs) / len(xs), 1) if xs else None,
            "within_120": sum(1 for x in xs if x <= 120.0)}


def infer_record(rec: dict[str, Any], gd: "GameData", actions: Sequence["TimedAction"] | None = None, *,
                 dataset: Any = None, compare: bool = True) -> dict[str, Any]:
    """Both slots' inferred withdrawals of ``rec`` and the quality (module docstring): per slot the jumps found, those
    while a bank had a balance, the withdrawals matched, and the cash error over the bank's life (first to last tick
    a bank of the slot stood; samples of |drift|) with the inferred withdrawals and (``compare``: a second replay)
    without them."""
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import propos as P

    if actions is None:
        ds = Path(dataset) if dataset is not None else DS.default_dataset_dir()
        actions = DS.load_inputs(ds, str(rec["match_id"]))[0]
    off = int(rec.get("tick_offset") or 0)
    last = max((int(r[0]) - off for s in (0, 1) for r in (rec.get("series") or {}).get(str(s), [])), default=0)
    plain = plain_jumps(rec, gd, actions, last) if (compare or REVERSAL_SAMPLES) else None
    hook = _Hook(rec, detect=True, plain=plain)
    # sends at their recorded ticks (no ``PRO_SEND_LAG_TICKS``): the sender pays at the click, and the drift is read
    # against the recorded cash
    P.replay_record(rec, actions, gd, (), until=last, withdrawals=False, inject=hook, send_lag=0, send_rtt=None)
    found = sorted(hook.track[0].found + hook.track[1].found, key=lambda w: (w["tick"], w["slot"]))
    quality: dict[str, Any] = {}
    for s in (0, 1):
        tr = hook.track[s]
        q: dict[str, Any] = {"jumps": tr.jumps, "jumps_with_bank": tr.jumps_bank,
                             "withdrawals": len(tr.found),
                             "jumps_matched": len({w["tick"] for w in tr.found}),
                             "by_rule": {h: sum(1 for w in tr.found if w.get("how") == h)
                                         for h in sorted({str(w.get("how")) for w in tr.found})},
                             "payout_jumps": tr.payouts, "reversed_jumps": tr.reversed, "sale_jumps": tr.sale,
                             "collect_jumps": tr.collect,
                             "bank_life": None, "unmatched": tr.unmatched}
        if tr.bank_ticks:
            lo, hi = min(tr.bank_ticks), max(tr.bank_ticks)
            q["bank_life"] = [lo, hi]
            q["error_with"] = _window_error(tr, lo, hi, tr.drift)
            if plain is not None:
                q["error_without"] = _window_error(tr, lo, hi, plain.track[s].drift)
        quality[str(s)] = q
    return {"schema": SCHEMA, "match_id": str(rec["match_id"]),
            "params": {"jump_min": JUMP_MIN, "tol_abs": TOL_ABS, "tol_rel": TOL_REL, "max_banks": MAX_BANKS,
                       "resync_min": RESYNC_MIN, "reversal_samples": REVERSAL_SAMPLES, "sale_explains": SALE_EXPLAINS,
                       "collect_tol": COLLECT_TOL},
            "withdrawals": found, "quality": quality}


def infer_withdrawals(rec: dict[str, Any], slot: int, gd: "GameData", *, actions: Any = None,
                      dataset: Any = None) -> list[dict[str, Any]]:
    """``slot``'s inferred withdrawals: [{tick (engine), tower_ordinal, amount, balance_sim, residual}, ...]."""
    out = infer_record(rec, gd, actions, dataset=dataset, compare=False)
    return [w for w in out["withdrawals"] if int(w["slot"]) == int(slot)]


def has_bank(rec: dict[str, Any]) -> list[int]:
    """The slots whose recorded actions bring a BananaFarm to a bank tier (path-2 tier 3 or more)."""
    out = []
    for p in (0, 1):
        farms: set[Any] = set()
        k = 0
        for a in rec.get("actions") or ():
            if int(a["p"]) != p:
                continue
            if a["type"] == "PlaceTower":
                if a.get("tower_type") == "BananaFarm":
                    farms.add(k)
                k += 1
            elif (a["type"] == "UpgradeTower" and a.get("tower") in farms and a.get("tiers")
                  and int(a["tiers"][1]) >= 3):
                out.append(p)
                break
    return out


def path(dataset: Any, match_id: str) -> Path:
    from bloonsim.trace import dataset as DS

    ds = Path(dataset) if dataset is not None else DS.default_dataset_dir()
    return ds / DIR / f"{match_id}.json"


def write(dataset: Any, result: dict[str, Any]) -> Path:
    p = path(dataset, result["match_id"])
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(result, indent=1), encoding="utf-8")
    tmp.replace(p)
    return p


def load(dataset: Any, match_id: str) -> dict[str, Any] | None:
    p = path(dataset, match_id)
    if not p.is_file():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def timed_actions(dataset: Any, match_id: str, slot: int | None = None) -> list[tuple["TimedAction", float]]:
    """The sidecar's withdrawals as (``WithdrawBank`` timed input with a placement-ordinal ref, inferred amount);
    [] without a sidecar. ``slot``: that slot's only."""
    from bloonsim.match.actions import WithdrawBank
    from bloonsim.trace.inputs import TimedAction, ordinal_ref

    d = load(dataset, match_id)
    if d is None:
        return []
    return [(TimedAction(int(w["tick"]), int(w["slot"]), WithdrawBank(ordinal_ref(int(w["tower_ordinal"])))),
             float(w["amount"])) for w in d.get("withdrawals") or ()
            if slot is None or int(w["slot"]) == int(slot)]


__all__ = ["DIR", "JUMP_MIN", "SCHEMA", "TOL_ABS", "TOL_REL", "has_bank", "infer_record", "infer_withdrawals", "load",
           "path", "timed_actions", "write"]
