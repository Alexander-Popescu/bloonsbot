"""A3 (eco half): the income ledger of every player balances on the three Battles TV traces (ROADMAP A3, ES §8.1).

On a spectator both fields are mirrors: a player's income is a network copy (``HandleGameNetTick`` -> ``SetIncome``
every 2 s), so it moves in batches, but each copy is the owner's exact value. The ledger replays, in trace-tick
order and through the sim's own code, every income change the inputs explain:

* each derived ``SendBloons`` (``trace.dataset.derive`` = the diff's ``inputs.derive_actions``; the wave first seen
  in the receiver's queue, stamped one tick earlier) -> ``match.economy.update_income(match.sends.quote(...).
  income_change)``, i.e. ``IncomeChange x BloonSpawnIncomeMul`` (x Monkey Town, x spawn-modifier mults), clamped at
  ``MinGiveCashAmount``;
* each derived Economy-power use (Dual Eco Boost on park) -> ``engine.tasks.special.income_change`` with the
  power's IncomeChange task (``MoneyPerRound x`` the caster's round ``x BonusIncomeMul``), the round read from the
  caster's round record in that frame;
* each round start of a field (the trace's round record) -> the same handler for every ``FiresOnRoundEnd``
  IncomeChange weapon of the towers standing on that field (Monkey Bank 0/3 +30, 0/4 +80, ``x BonusIncomeMul``;
  ES §6.4 "Bank"), over the owner's towers (:data:`OWNER_WINDOW`).

It asserts ``income(end) == ledger(end)`` for both players of each trace (exact up to float64 summation order), for
the clean slots that the ledger equals the copy at every frame where the copy changes, and that the spectator's own
round-start bank lump equals the sim's bank sum.

**The spectator fires the banks itself.** In every round-start frame with a bank (park 18, swamp 24) the copy jumps
by exactly the sim's bank IncomeChange over the towers the mirror shows in that frame; the owner's next net tick then
overwrites it with the owner's value, which differs when the owner bought / upgraded / sold a bank before its own
round start but after the mirror's (the owner starts the round later): swamp player 1 round 12 (0/3 at 9894, 0/4
shown at 9899: mirror +860, owner +960, correction +100 at 9938), rounds 13 and 20 (+160 corrections), round 25 (a
bank sold, shown 24 frames after the mirror's start: -160 at 23150). Park's +80 / -80 / +80 blips are the same
mirror lump followed by a net tick posted before the owner's round start.

Findings (2026-10-19, main ``fe5d648``):

* mine: player 0 48 sends, residual 0 at every one of the 15 copy changes; player 1 132 sends (13 distinct sets,
  regrow ones included), residual exactly +210 = three Salted Wounds uses (``EconomyPower_SaltedWounds``,
  ``GiveCashForLeaks``: +10 income per RBE the opponent leaks for 25 s, cap +100 per use;
  research/powers/economy.md). The mirror never counts that use on player 1's tracker (uses stay 0), so the input
  is not derivable; the residual steps at the copies 5545 (+10: field 0 lost 1 life at 5439), 10846 (+100: 35
  lives lost 10727-10876, capped) and 14689 / 14808 (+70 / +30: one capped use while field 0 leaked from 14580).
  :data:`UNDERIVED` pins the steps; the test checks each use against the data's cap and per-RBE value.
* park: player 0 243 sends + Dual Eco Boost at rounds 5 and 9 (+15, +27) + its bank (+30 at round 13, then +80 at
  each round start); player 1 49 sends + Dual Eco Boost at rounds 4, 7, 11 (+12, +21, +33) + three banks
  (+840 in all). Both balance exactly (with the mirror's or the owner's tower set alike); the round-start blips
  above keep park to the end check.
* swamp (Speed + Bananza: ``BloonSpawnIncomeMul`` 2, ``BonusIncomeMul`` 2): player 0 62 sends incl. camo + regrow
  LeadGroup1 (eco 12) / RainbowGroup1 (6) / ZOMGGroup1 (-900), income clamped at 0 by the ZOMG rush, residual 0 at
  every copy change; player 1 101 sends + banks paying 160 (0/4 x 2) per round start (25440 over the owner's set,
  25180 over the mirror's: the 260 are the four corrections above), 24 ZOMGGroup1 at -900; balances exactly.

So the send table's ``IncomeChange``, the Bananza multipliers, the Dual Eco Boost and bank IncomeChange, and the
clamp are right. Cost per send cannot be checked on a mirror (cash is ``SetCash``-synced): P1
(``test_private_park_economy.py``).
"""

from __future__ import annotations

import bisect
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from types import SimpleNamespace
from typing import Any

import pytest

from tests.trace_real._traces import needs, path

KEYS = ("tv_mine_arena", "tv_park_arena", "tv_swamp_speed_bananza")

#: Income the derived inputs cannot explain, per (trace, player): (first copy frame showing it, amount, use index).
#: mine player 1: Salted Wounds (its use is not counted on a spectator's tracker; see the module docstring).
UNDERIVED: dict[tuple[str, int], tuple[tuple[int, float, int], ...]] = {
    ("tv_mine_arena", 1): ((5545, 10.0, 0), (10846, 100.0, 1), (14689, 70.0, 2), (14808, 30.0, 2)),
}
UNDERIVED_POWER = "EconomyPower_SaltedWounds"
#: slots whose ledger equals the copy at every copy change (the others are checked at the end)
CLEAN = {("tv_mine_arena", 0), ("tv_mine_arena", 1), ("tv_swamp_speed_bananza", 0)}
#: float64 summation-order tolerance (income ~1e4, deltas are float32 values)
TOL = 1e-6
#: Frames after the mirror's round start at which the owner's tower set is read for its bank IncomeChange. The owner's
#: round start comes later than the spectator's (a bank bought / upgraded / sold that the mirror shows up to 24 frames
#: after its round start was in place at the owner's; one shown 34 frames after was not: swamp player 1, rounds 12,
#: 13, 20, 25 vs 32). FITTED to that one trace, inside [24, 34); park has no bank change in the window.
OWNER_WINDOW = 30
#: Frames a copy may lag the ledger (one network latency, 1 s)
COPY_LAG = 60
#: distinct (set, camo, regrow) over the three traces
DISTINCT_TRIPLES = 27


@dataclass
class Side:
    start: float = 0.0
    end: float = 0.0
    sends: int = 0
    triples: Counter = field(default_factory=Counter)
    send_eco: float = 0.0
    powers: list[tuple[int, str, int, float]] = field(default_factory=list)  # (tick, power, round, delta)
    banks: float = 0.0
    ledger_end: float = 0.0
    #: (copy frame, copy income, ledger income) at every frame where the copy changes
    steps: list[tuple[int, float, float]] = field(default_factory=list)
    #: (frame, ledger income from that frame on), one entry per change
    history: list[tuple[int, float]] = field(default_factory=list)
    #: (round-start frame, the sim's bank IncomeChange over the towers standing in that frame)
    mirror_banks: list[tuple[int, float]] = field(default_factory=list)
    #: (round-start frame, change of the income copy in that frame)
    mirror_jumps: list[tuple[int, float]] = field(default_factory=list)


@dataclass
class Ledger:
    key: str
    rules: Any
    sides: tuple[Side, Side]


def _income_tasks(spec: Any) -> list[Any]:
    return [t for t in (spec.tasks if spec is not None else ()) if getattr(t, "type", None) == "IncomeChange"]


def _bank_tasks(gd: Any, tname: str, ul0: int, ul1: int, cache: dict) -> list[Any]:
    """IncomeChange tasks of the tower's ``FiresOnRoundEnd`` weapons (they fire at this field's round start)."""
    k = (tname, ul0, ul1)
    if k not in cache:
        out: list[Any] = []
        if tname in gd.towers:
            try:
                rt = gd.resolved(tname, (0,) * ul0 + (1,) * ul1)
            except Exception:  # noqa: BLE001 - not a legal tier pair of a farm: no bank
                rt = None
            for w in (rt.weapons if rt is not None else ()):
                if w is not None and w.params.get("FiresOnRoundEnd"):
                    out += _income_tasks(w)
        cache[k] = out
    return cache[k]


@lru_cache(maxsize=None)
def ledger(key: str) -> Ledger:
    from bloonsim.engine.tasks.special import income_change
    from bloonsim.match import actions as A
    from bloonsim.match import economy
    from bloonsim.match.match import new_state
    from bloonsim.match.powers import power_weapon
    from bloonsim.match.sends import quote
    from bloonsim.trace import dataset as DS
    from bloonsim.trace.view import Names

    ctx = DS.open_context(path(key))
    gd, tr = ctx.gd, ctx.trace
    ms = new_state(ctx.config, gd)
    stub = SimpleNamespace(ms=ms, unknowns=ms.config.unknowns, tick=0, emit=lambda e: None,
                           report_unknown=lambda *a, **k: None)
    nm = Names.of_trace(tr)

    # one pass: income copies, round starts, the towers standing in the round-start frame (the mirror's set) and
    # OWNER_WINDOW frames later (the owner's set at its own, later round start)
    copies: list[list[tuple[int, float]]] = [[], []]
    round_starts: list[list[tuple[int, int]]] = [[], []]
    mirror_towers: list[dict[int, list[tuple[str, int, int]]]] = [{}, {}]
    owner_towers: list[dict[int, list[tuple[str, int, int]]]] = [{}, {}]
    pending: list[list[int]] = [[], []]
    last_round = [None, None]

    def standing(fr: Any) -> list[tuple[str, int, int]]:
        return [(nm.tower(t["type"]), int(t["ul0"]), int(t["ul1"])) for t in fr.towers if not t["removed"]]

    for fr in tr.frames():
        s = fr.slot
        if s not in (0, 1) or fr.player is None:
            continue
        copies[s].append((fr.tick, float(fr.player["income"])))
        if fr.round is not None:
            rd = int(fr.round.get("round", 0))
            if last_round[s] is not None and rd > last_round[s]:
                round_starts[s].append((fr.tick, rd))
                mirror_towers[s][fr.tick] = standing(fr)
                pending[s].append(fr.tick)
            last_round[s] = rd
        while pending[s] and fr.tick >= pending[s][0] + OWNER_WINDOW:
            owner_towers[s][pending[s].pop(0)] = standing(fr)
    for s in (0, 1):
        for t in pending[s]:  # a round start in the last OWNER_WINDOW frames: the last frame's set
            owner_towers[s][t] = mirror_towers[s][t]

    def round_at(s: int, tick: int) -> int:
        i = bisect.bisect_right([t for t, _ in round_starts[s]], tick) - 1
        return round_starts[s][i][1] if i >= 0 else 0

    sides = (Side(), Side())
    events: list[tuple[int, int, int, Any]] = []  # (trace tick, player, order, fn)
    order = 0
    acts, _notes = DS.derive(ctx)
    for ta in acts:
        a, p, t = ta.action, ta.player, ta.tick + ctx.offset
        if isinstance(a, A.SendBloons):
            q = quote(ms, gd, p, a.bloonset, a.camo, a.regrow)
            sides[p].sends += 1
            sides[p].triples[(a.bloonset, bool(a.camo), bool(a.regrow))] += 1
            sides[p].send_eco += q.income_change
            events.append((t, p, order, lambda p=p, d=q.income_change: economy.update_income(ms, gd, stub, p, d)))
        elif isinstance(a, A.ActivatePower):
            pd = gd.powers.get(a.power)
            tasks = _income_tasks(power_weapon(gd, pd)) if pd is not None else []
            rd = round_at(p, t)
            for task in tasks:
                def fire(p=p, task=task, rd=rd, t=t, name=a.power):  # noqa: ANN001, ANN202
                    before = ms.players[p].income
                    income_change(task, SimpleNamespace(ctx=stub, gd=gd, tower=None, owner_player=p, extra={},
                                                        side=SimpleNamespace(round=SimpleNamespace(round=rd),
                                                                             stats={})))
                    sides[p].powers.append((t, name, rd, ms.players[p].income - before))
                events.append((t, p, order, fire))
        order += 1
    cache: dict = {}

    def bank_sum(towers: list[tuple[str, int, int]]) -> float:
        """The sim's bank IncomeChange at a round start for ``towers`` (from an income of 0: no clamp)."""
        ms2 = new_state(ctx.config, gd)
        stub2 = SimpleNamespace(ms=ms2, unknowns=ms2.config.unknowns, tick=0, emit=lambda e: None,
                                report_unknown=lambda *a, **k: None)
        ms2.players[0].income = 0.0
        for tname, ul0, ul1 in towers:
            for task in _bank_tasks(gd, tname, ul0, ul1, cache):
                income_change(task, SimpleNamespace(ctx=stub2, gd=gd, tower=None, owner_player=0, extra={}, side=None))
        return ms2.players[0].income

    for s in (0, 1):
        for t, rd in round_starts[s]:
            sides[s].mirror_banks.append((t, bank_sum(mirror_towers[s][t])))
            for tname, ul0, ul1 in owner_towers[s][t]:
                for task in _bank_tasks(gd, tname, ul0, ul1, cache):
                    def bank(s=s, task=task):  # noqa: ANN001, ANN202
                        before = ms.players[s].income
                        income_change(task, SimpleNamespace(ctx=stub, gd=gd, tower=None, owner_player=s, extra={},
                                                            side=None))
                        sides[s].banks += ms.players[s].income - before
                    events.append((t, s, order, bank))
                    order += 1
    events.sort(key=lambda e: (e[0], e[2]))
    for s in (0, 1):
        jumps = {t: v - copies[s][i - 1][1] for i, (t, v) in enumerate(copies[s]) if i}
        sides[s].mirror_jumps = [(t, jumps.get(t, 0.0)) for t, _ in round_starts[s]]

    for s in (0, 1):
        sd = sides[s]
        sd.start, sd.end = copies[s][0][1], copies[s][-1][1]
        ms.players[s].income = sd.start
    i = 0
    prev = [None, None]
    merged = sorted(((t, s, v) for s in (0, 1) for t, v in copies[s]), key=lambda e: e[0])
    for t, s, v in merged:
        while i < len(events) and events[i][0] <= t:
            events[i][3]()
            i += 1
        if prev[s] is not None and v != prev[s]:
            sides[s].steps.append((t, v, ms.players[s].income))
        if not sides[s].history or sides[s].history[-1][1] != ms.players[s].income:
            sides[s].history.append((t, ms.players[s].income))
        prev[s] = v
    while i < len(events):
        events[i][3]()
        i += 1
    for s in (0, 1):
        sides[s].ledger_end = ms.players[s].income
    return Ledger(key, gd.rules, sides)


def underived_at(key: str, s: int, tick: int) -> float:
    return sum(a for t, a, _ in UNDERIVED.get((key, s), ()) if t <= tick)


def _report(lg: Ledger) -> str:
    out = []
    for s, sd in enumerate(lg.sides):
        out.append(f"{lg.key} player {s}: {sd.sends} sends, {len(sd.triples)} distinct (set, camo, regrow), send eco "
                   f"{sd.send_eco:.4f}, powers {[(t, n, r, round(d, 4)) for t, n, r, d in sd.powers]}, banks "
                   f"{sd.banks:.4f}; income {sd.start:.4f} -> {sd.end:.4f}, ledger {sd.ledger_end:.4f}, residual "
                   f"{sd.end - sd.ledger_end:.6f}")
        mm = [(t, j, b) for (t, j), (_, b) in zip(sd.mirror_jumps, sd.mirror_banks) if b != 0.0 or j != 0.0]
        out.append(f"  round-start frames (frame, copy jump, sim bank sum on the mirror's towers): {mm}")
    return "\n".join(out)


@pytest.mark.slow
@pytest.mark.parametrize("key", [pytest.param(k, marks=needs(k)) for k in KEYS])
def test_income_ledger_balances_at_the_end(key):
    lg = ledger(key)
    print(_report(lg))
    for s, sd in enumerate(lg.sides):
        assert sd.start == float(lg.rules.initial_income)
        assert sd.sends > 0
        extra = underived_at(key, s, 10 ** 9)
        assert sd.end - sd.ledger_end == pytest.approx(extra, abs=TOL), _report(lg)


@pytest.mark.slow
@pytest.mark.parametrize("key,slot", [pytest.param(k, s, marks=needs(k)) for k, s in sorted(CLEAN)])
def test_income_ledger_matches_every_copy(key, slot):
    """Every new copy equals the ledger as of its frame or up to ``COPY_LAG`` frames earlier (a net tick posted just
    before a purchase can arrive after that purchase's wave: mine player 0, copy 11236, one YellowGroup1 behind)."""
    sd = ledger(key).sides[slot]
    assert sd.steps
    ticks = [t for t, _ in sd.history]
    bad = []
    for t, v, _led in sd.steps:
        lo = max(0, bisect.bisect_right(ticks, t - COPY_LAG) - 1)
        hi = bisect.bisect_right(ticks, t)
        if not any(abs(v - sd.history[i][1] - underived_at(key, slot, t)) <= TOL for i in range(lo, hi)):
            bad.append((t, v, sd.history[hi - 1][1]))
    assert bad == []
    lagged = [t for t, v, led in sd.steps if abs(v - led - underived_at(key, slot, t)) > TOL]
    assert len(lagged) <= 1


@pytest.mark.slow
@pytest.mark.parametrize("key", [pytest.param(k, marks=needs(k)) for k in ("tv_park_arena", "tv_swamp_speed_bananza")])
def test_mirror_applies_bank_income_at_its_own_round_start(key):
    """The spectator's mirror fires the banks' IncomeChange itself at ITS round start (over the towers it shows then):
    the copy jumps by exactly the sim's bank sum in every round-start frame with a bank; the owner's net tick
    corrects it later when the owner's set differed (``OWNER_WINDOW``)."""
    n = 0
    for sd in ledger(key).sides:
        pairs = [(t, j, b) for (t, j), (_, b) in zip(sd.mirror_jumps, sd.mirror_banks) if b != 0.0]
        n += len(pairs)
        assert [p for p in pairs if abs(p[1] - p[2]) > TOL] == []
    assert n == {"tv_park_arena": 18, "tv_swamp_speed_bananza": 24}[key]


@pytest.mark.slow
@needs("tv_mine_arena")
def test_mine_underived_income_is_salted_wounds_within_its_cap():
    """The three residual steps of mine player 1 are Salted Wounds uses: whole multiples of IncomePerRBE, each use at
    most IncomeCap, and the power is in that player's loadout (``UNDERIVED``)."""
    from bloonsim.match.powers import power_weapon
    from bloonsim.trace import dataset as DS

    ctx = DS.open_context(path("tv_mine_arena"))
    assert UNDERIVED_POWER in ctx.powers[1]
    tasks = [t for t in power_weapon(ctx.gd, ctx.gd.powers[UNDERIVED_POWER]).tasks if t.type == "GiveCashForLeaks"]
    assert len(tasks) == 1
    per_rbe, cap = float(tasks[0].params["IncomePerRBE"]), float(tasks[0].params["IncomeCap"])
    assert (per_rbe, cap) == (10.0, 100.0)
    uses: dict[int, float] = {}
    for _t, amount, use in UNDERIVED[("tv_mine_arena", 1)]:
        assert amount % per_rbe == 0.0
        uses[use] = uses.get(use, 0.0) + amount
    assert all(0.0 < v <= cap for v in uses.values()) and len(uses) == 3


@pytest.mark.slow
@pytest.mark.parametrize("key", [pytest.param(k, marks=needs(k)) for k in KEYS])
def test_ledger_inputs(key):
    """What each ledger exercised (pinned so a derivation change that drops sends shows up)."""
    lg = ledger(key)
    got = tuple((sd.sends, len(sd.triples), len(sd.powers)) for sd in lg.sides)
    assert got == {"tv_mine_arena": ((48, 6, 0), (132, 13, 0)),
                   "tv_park_arena": ((243, 9, 2), (49, 5, 3)),
                   "tv_swamp_speed_bananza": ((62, 6, 0), (101, 5, 0))}[key]
    if key == "tv_park_arena":
        assert [(r, d) for _t, _n, r, d in lg.sides[0].powers] == [(5, 15.0), (9, 27.0)]
        assert [(r, d) for _t, _n, r, d in lg.sides[1].powers] == [(4, 12.0), (7, 21.0), (11, 33.0)]
        assert (lg.sides[0].banks, lg.sides[1].banks) == (590.0, 840.0)
    if key == "tv_swamp_speed_bananza":
        assert (lg.rules.bloon_spawn_income_mul, lg.rules.bonus_income_mul) == (2.0, 2.0)
        assert lg.sides[1].banks == 25440.0 and lg.sides[0].banks == 0.0


@pytest.mark.slow
@needs("tv_mine_arena")
@needs("tv_park_arena")
@needs("tv_swamp_speed_bananza")
def test_twelve_plus_distinct_send_variants_incl_camo_and_regrow():
    triples: set[tuple[str, bool, bool]] = set()
    for k in KEYS:
        for sd in ledger(k).sides:
            triples |= set(sd.triples)
    assert len(triples) >= 12 and len(triples) == DISTINCT_TRIPLES
    assert any(c for _, c, _ in triples) and any(r for _, _, r in triples)
    assert any(c and not r for _, c, r in triples) is False  # no camo-only send on these traces (camo came with regrow)
    assert ("LeadGroup1", True, True) in triples and ("YellowGroup1", False, True) in triples
