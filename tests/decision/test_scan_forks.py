"""The survival scan forks every affordable candidate on a failing forecast (E10 match 10b t25038 scan, logged at
t25160: "0 purchases forked" of 13 candidates with $4,527: the think started past its late stop, ``should_stop``
was already true, every fork was skipped) and the lethal cap reaches tier-4 chains."""

from __future__ import annotations

from bloonsim.decision import vulnfinder as V
from bloonsim.decision.reactions import placement_candidates
from bloonsim.decision.search import DefenceCandidate
from tests.decision._live_positions import position, requires

H = 1564  # the live forecast's window at t25038


def _table(st, me, gd, cap, steps=3):
    types = sorted({t.type_name for t in st.sides[me].towers.values()})
    cands = V.path_chains(st, me, gd, cap=cap, exclude=("BananaFarm",), max_steps=steps)
    for price, pt in placement_candidates(st, gd, me, types, max_types=3):
        cands.append(DefenceCandidate(actions=(pt,), cost=float(price), kind="extra", label=f"new:{pt.tower[:8]}"))
    return cands


@requires("m10b:t25160")
def test_m10b_t25160_stopped_scan_still_forks_and_chooses():
    """With the time stop already fired and max_forks 0 (the live think's state), every affordable single is forked
    once and one is chosen."""
    pos = position("m10b:t25160")
    st, me, gd = pos.state, pos.player, pos.gd
    cash, income = float(st.players[me].cash), float(st.players[me].income)
    base = V.scan_field(st, me, gd, horizon=H, max_loss=10)
    assert base.failing
    budget = V.scan_budget(cash, income, 1.0)
    cands = _table(st, me, gd, budget)[:13]
    affordable = [c for c in cands if float(c.cost) <= max(cash, budget)]
    assert affordable
    res = V.scan_fix(st, me, gd, cands, horizon=H, max_loss=10, cash=cash, base=base, budget=budget,
                     max_forks=0, should_stop=lambda: True)
    assert res.forks - base.forks >= len(affordable)
    assert len(res.table) - len(base.table) >= 1
    assert res.choice is not None


def test_max_forks_zero_forks_one_per_candidate(monkeypatch):
    """Unit: a dying forecast, max_forks 0 and a fired stop: each candidate is still forked once."""
    forked = []

    class _VF:
        lookahead = False

        def vuln_job(self, *a, **k):
            return k.get("set_key")

        def fork(self, job):
            forked.append(job)
            return V.ForkOutcome(verdict="alive", set_key=str(job), lives_lost=0, ticks=10)

        def close(self):
            pass

    monkeypatch.setattr(V, "_scan_forker", lambda *a, **k: _VF())
    monkeypatch.setattr(V, "_granted", lambda st, me, short: st)
    base = V.FieldScan(tick=0, lives=50, lost=50, dead=True, death_tick=90, leak_tick=10, horizon=100, max_loss=10)
    cands = [DefenceCandidate(actions=(f"a{i}",), cost=float(10 * i), kind="extra", label=f"c{i}") for i in range(5)]
    st = type("S", (), {"tick": 0})()
    res = V.scan_fix(st, 0, None, cands, horizon=100, max_loss=10, cash=100.0, base=base, max_forks=0,
                     should_stop=lambda: True)
    assert sorted(forked) == sorted(f"scan|c{i}" for i in range(5))
    assert res.choice is not None


@requires("m10b:t24714")
def test_m10b_t24714_lethal_cap_has_tier4_chain():
    """The lethal cap (cash + the window's income) with max_steps 4 lists a tier-4 chain on the real position."""
    pos = position("m10b:t24714")
    st, me, gd = pos.state, pos.player, pos.gd
    cash, income = float(st.players[me].cash), float(st.players[me].income)
    cap = V.scan_budget(cash, income, 3.0)
    chains = V.path_chains(st, me, gd, cap=cap, exclude=("BananaFarm",), max_steps=4)
    assert any("4" in c.label.rsplit("->", 1)[-1] for c in chains)  # a chain that ends at tier 4
