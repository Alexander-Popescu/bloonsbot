"""Background speculation (``bloonsim/decision/speculate.py``): the queue's ranking, the idle-only token budget, the
cache's freshness / signature rules, the launch adapter's run / finish shape for ``SearchPlayer._launch``, and the
one-row-per-decision log. Fake fork functions only (no engine, no pool)."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from bloonsim.decision.speculate import (SPEC_KIND, SPEC_PRIORITY, SpecCache, SpecItem, Speculator, Verdict,
                                         eco_item, kill_item, kill_key, signature, survive_item, threat_item)


@dataclass
class Rec:
    verdict: str
    ticks: int = 100


@dataclass
class Plan:
    key: tuple
    cost: float
    label: str = "p"


class FakeKF:
    def __init__(self, verdict: str = "kill") -> None:
        self.calls: list[tuple] = []
        self.verdict = verdict

    def kill_job(self, plan, reactions, *, leak_hint=None):
        return (plan.key, reactions, leak_hint)

    def fork(self, job):
        self.calls.append(job)
        return Rec(self.verdict)


class FakeObs:
    def __init__(self, tick: int, round_: int = 10, cash: float = 1000.0, opp_cash: float = 2000.0,
                 opp_board_hash: int = 1, board_hash: int = 7, opp_lives: int = 150) -> None:
        self.tick, self.round, self.cash, self.opp_cash = tick, round_, cash, opp_cash
        self.opp_board_hash, self.board_hash, self.opp_lives = opp_board_hash, board_hash, opp_lives


def _items(kf: FakeKF, cash: float = 1000.0) -> list[SpecItem]:
    p1, p2 = Plan(("zomg",), 9000.0, "zomg"), Plan(("ceram",), 800.0, "ceram")
    its = [kill_item(kf, p1, ("income",), cash=cash), kill_item(kf, p2, ("income",), cash=cash),
           survive_item(lambda: Rec("alive"), "Sniper 4-2", cost=3000.0, cash=cash, horizon=600),
           threat_item(lambda: Rec("held"), p2, his_cash=2000.0),
           eco_item(lambda: Rec("alive"), "farm#2", cost=1000.0, cash=cash)]
    return its


def test_ranking_kill_affordable_first_then_kind_weights() -> None:
    kf = FakeKF()
    sp = Speculator(workers=8, max_forks_per_s=4.0)
    sig = signature(FakeObs(0))
    n = sp.refresh(0, sig, _items(kf))
    assert n == 5
    kinds = [it.kind for it in sp._queue]
    # the affordable ceramic kill (closeness 1) ranks above the $9,000 ZOMG kill (closeness 1000/9000)
    assert kinds[0] == "kill" and sp._queue[0].note.startswith("ceram")
    # his affordable threat (2.0 x 1 x 2 = 4) above the dear survive purchase (3.0 x 1/3 x 2 = 2), then eco
    # (1.0 x 1 x 2 = 2), the ZOMG kill last (4.0 x 0.11 x 2 = 0.89)
    assert kinds[1] == "threat" and kinds[-1] == "kill"


def test_launch_uses_tokens_and_workers_and_finish_caches() -> None:
    kf = FakeKF()
    sp = Speculator(workers=2, max_forks_per_s=60.0, burst=2)  # burst 2: two launches then dry
    sig = signature(FakeObs(0))
    sp.refresh(0, sig, _items(kf))
    launched = sp.launch(0)
    assert len(launched) == 2 and sp.inflight == 2
    tk, inp, run, finish = launched[0]
    assert tk.kind == SPEC_KIND and tk.priority == SPEC_PRIORITY and inp.kind == SPEC_KIND
    out = run(inp, None, None)
    assert out.answer.verdict == "kill" and out.forks == 1
    finish(FakeObs(5), inp, out, None)
    assert sp.inflight == 1
    assert len(sp.cache) == 1
    # no tokens left: nothing launches at the same tick; a second later the rate refills one (60/s x 1 tick = 1)
    assert sp.launch(0) == []
    assert len(sp.launch(1)) == 1
    row = sp.log_row(1)
    assert row["launched"] == 3 and row["done"] == 1 and row["queued"] == 5


def test_cache_fresh_hit_stale_signature_discard_and_age() -> None:
    c = SpecCache(max_items=2, max_age={"kill": 100})
    k = kill_key(Plan(("a",), 1.0), ("income",))
    c.put(Verdict(k, (1,), Rec("held"), tick=0, kind="kill"))
    assert c.get(k, (1,), 50) is not None  # fresh, same signature
    assert c.get(k, (1,), 101) is None  # too old
    c.put(Verdict(k, (1,), Rec("held"), tick=200, kind="kill"))
    assert c.get(k, (2,), 210) is None and len(c) == 0  # the board moved: discarded
    c.put(Verdict(k, (1,), Rec("held"), tick=300, kind="kill"))
    assert c.get(k, (2,), 310, allow_stale=True).verdict == "held"
    h, m, age = c.take_stats()
    assert (h, m, age) == (2, 2, 50)  # the oldest hit used (ages 50 and 10)
    for i in range(3):  # LRU bound
        c.put(Verdict(("survive", str(i), 1), (1,), Rec("alive"), tick=0, kind="survive"))
    assert len(c) == 2


def test_refresh_skips_fresh_cached_and_inflight_and_kill_fresh_read() -> None:
    kf = FakeKF("held")
    sp = Speculator(workers=8, max_forks_per_s=8.0)
    sig = signature(FakeObs(0))
    items = _items(kf)
    sp.refresh(0, sig, items)
    for tk, inp, run, finish in sp.launch(0):
        finish(FakeObs(1), inp, run(inp, None, None), None)
    assert len(sp.cache) == 5 and sp.inflight == 0
    # every verdict is fresh (age 1 < max_age / 2): the same items are not queued again
    assert sp.refresh(2, sig, _items(kf)) == 0
    p = Plan(("ceram",), 800.0)
    assert sp.kill_fresh(p, ("income",), 2) == "held"
    # his board changed: the kill and eco items queue again (kill first), the survive / threat verdicts (our board
    # against the field / his plan) still hold; the old kill verdict is discarded on read
    sig2 = signature(FakeObs(3, opp_board_hash=2))
    assert sp.refresh(3, sig2, _items(kf)) == 3
    assert sp._queue[0].kind == "kill" and {i.kind for i in sp._queue} == {"kill", "eco"}
    assert sp.kill_fresh(p, ("income",), 3) is None
    # our board changed: the survive / threat / eco items queue again
    sig3 = signature(FakeObs(4, board_hash=8))
    assert {i.kind for i in sp._queue} <= {"kill", "eco"}
    sp.refresh(4, sig3, _items(kf))
    assert {"survive", "threat", "eco"} <= {i.kind for i in sp._queue}


def test_hit_two_decisions_apart_after_an_eco_send() -> None:
    """e10_match11 (453 rows, 101 reads, 0 hits): the cash // 250 buckets moved with every eco send / banana. A kill
    verdict forked at decision N serves the read at N+2 after one eco send ($40 less of ours) and his payout (+$250,
    within the band); his board, lives or a cash jump past the band do not."""
    kf = FakeKF("held")
    sp = Speculator(workers=8, max_forks_per_s=8.0, kinds=("kill",))
    p = Plan(("ceram",), 800.0)
    sp.refresh(100, signature(FakeObs(100, cash=1010.0, opp_cash=2010.0)), _items(kf))
    assert {i.kind for i in sp._queue} == {"kill"}  # speculate.kinds: no reader, no fork
    for tk, inp, run, finish in sp.launch(100):
        finish(FakeObs(160), inp, run(inp, None, None), None)
    later = signature(FakeObs(220, cash=970.0, opp_cash=2260.0))  # one eco send of ours, one payout of his
    v = sp.get(kill_key(p, ("income",)), 220, sig=later)
    assert v is not None and v.verdict == "held" and v.age(220) == 120  # aged from the position it was forked for
    assert sp.cache.take_stats()[0] == 1  # a served read is a hit
    # the recheck's own read: the same position through speculate.cached
    from bloonsim.decision.speculate import cached

    assert cached(sp, ("kill", ("ceram",), ("income",)), later, 230).verdict == "held"
    assert sp.get(kill_key(p, ("income",)), 230, sig=signature(FakeObs(230, opp_lives=140))) is None
    sp.refresh(240, later, _items(kf))
    for tk, inp, run, finish in sp.launch(240):
        finish(FakeObs(250), inp, run(inp, None, None), None)
    assert sp.get(kill_key(p, ("income",)), 250, sig=signature(FakeObs(250, opp_cash=4000.0))) is None


def test_same_position_affordability_band() -> None:
    from bloonsim.decision.speculate import same_position

    a = signature(FakeObs(0, cash=1000.0))
    # a survive purchase of $1,200: unaffordable at $1,000 and at $1,150, affordable at $1,250
    assert same_position("survive", a, signature(FakeObs(0, cash=1150.0)), 1200.0)
    assert not same_position("survive", a, signature(FakeObs(0, cash=1250.0)), 1200.0)
    assert not same_position("survive", a, signature(FakeObs(0, cash=1150.0, board_hash=9)), 1200.0)
    assert not same_position("kill", a, signature(FakeObs(0, round_=11)))
    assert same_position("x", (1,), (1,)) and not same_position("x", (1,), (2,))


def test_from_behaviour_off_and_on() -> None:
    assert Speculator.from_behaviour({"speculate": {"on": False}}) is None
    assert Speculator.from_behaviour({}) is None
    sp = Speculator.from_behaviour({"speculate": {"on": True, "max_forks_per_s": 2.5, "kill_max_age_ticks": 120}},
                                   workers=4)
    assert sp is not None and sp.rate == 2.5 and sp.workers == 4 and sp.cache.max_age("kill") == 120
    assert sp.refresh(0, (1,), []) == 0 and sp.launch(0) == []
    assert "speculate queued 0" in sp.log_line(FakeObs(0))


def test_off_queues_nothing() -> None:
    sp = Speculator(on=False)
    assert sp.refresh(0, (1,), _items(FakeKF())) == 0 and sp.launch(0) == []


def test_pro_json_knob_block() -> None:
    import json
    from pathlib import Path

    p = Path(__file__).resolve().parents[2] / "bloonsim" / "decision" / "behaviours" / "pro.json"
    blk = json.loads(p.read_text())["speculate"]
    assert blk["on"] is True and blk["max_forks_per_s"] > 0 and "note" in blk
    assert Speculator.from_behaviour({"speculate": blk}) is not None


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
