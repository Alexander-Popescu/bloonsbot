"""Trace v5: the sim export writes a bank's balance on its bank weapon (the slot with ``MaxMoney``), NaN on every
other weapon, and the value read back equals the sim's ``TowerState.bank.balance`` at every exported tick, through
deposits and a withdrawal. Needs the decrypted game data (``gd``)."""

from __future__ import annotations

import math

from bloonsim.match.actions import WithdrawBank
from bloonsim.trace import format as F
from bloonsim.trace.reader import Trace
from bloonsim.trace.sim_export import export_match
from bloonsim.trace.view import Names, canonical, compare

TICKS = 600
WITHDRAW_AFTER = 450  # ticks after the round-2 start


def _bank_match(gd):
    from bloonsim.match.scenario import TowerSpec
    from tests.conformance._support import only_tower, scenario_match

    m = scenario_match(gd, round=1, towers=((TowerSpec(type_name="BananaFarm", x=120.0, y=160.0,
                                                       upgrade_seq=(1, 1, 1)),), ()),
                       loadout=("BananaFarm", "DartMonkey", "MonkeyVillage"))
    return m, only_tower(m.state.sides[0], "BananaFarm")


def test_sim_export_writes_bank_balance(gd, tmp_path):
    from bloonsim.engine.towers import spec as tower_spec

    m, farm = _bank_match(gd)
    for _ in range(4000):  # to the round-2 start without exporting (deposits run in a round)
        if m.state.round.current >= 2:
            break
        m.step()
    assert m.state.round.current >= 2
    start = m.tick
    withdraw_tick = start + WITHDRAW_AFTER
    sim_balance: dict[int, float] = {}  # frame tick -> the sim's balance after that tick

    def before(match) -> None:
        sim_balance[match.tick - 1] = farm.bank.balance if farm.bank is not None else 0.0
        if match.tick == withdraw_tick:
            match.submit(0, [WithdrawBank(farm.id)])

    path = export_match(m, tmp_path / "bank.btrace", TICKS, before_step=before)
    sim_balance[m.tick - 1] = farm.bank.balance
    assert [r.accepted for r in m.state.action_results] == [True]

    bank_slots = [i for i, w in enumerate(tower_spec(gd, farm).weapons)
                  if w is not None and float(w.params.get("MaxMoney", 0) or 0) > 0]
    assert len(bank_slots) == 1 and len(farm.weapons) > 1
    (bank,) = bank_slots

    tr = Trace.open(path)
    assert tr.version == F.VERSION == 5
    names = Names.of_trace(tr)
    frames = list(tr.frames(slot=0))
    assert len(frames) == TICKS
    seen: list[tuple[int, float]] = []
    for fr in frames:
        (t,) = [t for t in fr.towers if t["id"] == farm.id]
        bal = {w["slot"]: w["balance"] for w in t["weapons"]}
        assert bank in bal and all(math.isnan(b) for s, b in bal.items() if s != bank), bal
        assert bal[bank] == sim_balance[fr.tick], fr.tick  # exact: whole dollars in a float32
        seen.append((fr.tick, bal[bank]))
        v = canonical(fr, names)
        (vt,) = [x for x in v["towers"] if x["_id"] == farm.id]
        vb = {w["slot"]: w["balance"] for w in vt["weapons"]}
        assert vb[bank] == bal[bank]
    # slot 1's field has no bank: every balance it exports is NaN
    for fr in tr.frames(slot=1):
        assert all(math.isnan(w["balance"]) for t in fr.towers for w in t["weapons"])
        break
    ticks = dict(seen)
    assert ticks[withdraw_tick - 1] > 0.0 and ticks[withdraw_tick] == 0.0  # the withdrawal empties the bank
    assert max(b for _, b in seen) > 0.0 and seen[-1][1] == farm.bank.balance

    # the diff view reports a changed balance on the bank weapon (generic path for --ignore)
    i = next(k for k, (tk, _) in enumerate(seen) if tk == withdraw_tick)
    d = [x for x in compare(canonical(frames[i - 1], names), canonical(frames[i], names))
         if x.generic == "towers.*.weapons.*.balance"]
    assert len(d) == 1 and d[0].path.endswith(".balance") and d[0].real > 0.0 and d[0].sim == 0.0
