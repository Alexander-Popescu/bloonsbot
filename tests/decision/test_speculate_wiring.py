"""The speculation layer's wiring in SearchPlayer (stub player, fake forks; no engine fork runs)."""

from __future__ import annotations

from types import SimpleNamespace as NS

from bloonsim.decision.player import SearchPlayer
from bloonsim.decision.speculate import Speculator, Verdict, kill_key


class _Runner:
    def __init__(self, busy: bool) -> None:
        self._busy = busy
        self.submitted: list = []

    def busy(self, kinds=None) -> bool:
        return self._busy

    def submit(self, tk, fn) -> None:
        self.submitted.append(tk)

    def cancel(self, kinds) -> list:
        return []


class _Beh(dict):
    def get(self, k, d=None):  # noqa: D401 - dotted keys as the Behaviour
        return super().get(k, d)


class _Stub:
    _spec_sig = SearchPlayer._spec_sig
    _spec_held = SearchPlayer._spec_held
    _spec_step = SearchPlayer._spec_step
    _spec_items = SearchPlayer._spec_items
    _spec_threat_eco = SearchPlayer._spec_threat_eco
    _spec_hz = SearchPlayer._spec_hz
    _spec_wants = SearchPlayer._spec_wants
    _spec_read_kw = SearchPlayer._spec_read_kw

    def __init__(self, busy: bool = False) -> None:
        self.spec = Speculator(workers=8)
        self._deferred = True
        self.think_runner = _Runner(busy)
        self.orders: list[str] = []
        self.launched: list = []
        self._pending: list = []
        self.behaviour = _Beh({"line.tier4_continuation": True})
        self.scfg = NS(kill_finder=True, strip_other=False, kill_sim_s=20.0)
        self.threat_reserve = NS(defence="Sniper 0-2")
        self._spec_threat = None
        self._spec_scan = None
        self._kill_last = None

    # the player's helpers the items read
    def _launch(self, obs, tk, inp, run, finish) -> None:
        self.launched.append(tk)

    def _gd_(self):
        return None

    def _think_ctx(self):
        return NS(forks=None)

    def _tier4_on(self) -> bool:
        return True

    def _tier4_next(self, obs):
        return (7, 1, 4500.0)

    def _my_towers(self, obs):
        return [NS(id=3, type_name="BananaFarm", p1=2, p2=0), NS(id=7, type_name="SniperMonkey", p1=0, p2=3)]

    def _spec_finder(self, obs, sig):
        return NS(robust_sets=lambda: (("income", "powers"), ("save",)), fork=lambda j: j, kill_job=lambda *a, **k: a)


def _obs(tick: int = 1000):
    tw = (NS(type_name="SniperMonkey", p1=0, p2=3, x=10, y=20),)
    return NS(tick=tick, round=12, player=0, me=NS(cash=3000.0), opponent=NS(cash=1500.0, lives=78),
              my_board=NS(towers=tw), opponent_board=NS(towers=tw))


def _plan(key: str, cost: float, rnd: int | None = None):
    return NS(key=key, label=key, cost=cost, purchase_ticks=(1000, 1100), tick0=1000, upcoming=rnd)


def _planted(p: _Stub) -> None:
    import bloonsim.decision.rushes as rushes

    p._kill_last = NS(evaluated=[NS(plan=_plan("2xZOMG", 9000.0), verdict="kill", lives_taken=78, leak_tick=1500),
                                 NS(plan=_plan("40xBlack", 2000.0), verdict="held", lives_taken=10, leak_tick=None)])
    p._spec_scan = (NS(tick=1000), [NS(label="Sniper 0-3", cost=2500.0, actions=()),
                                    NS(label="Sniper 0-4", cost=8000.0, actions=())], 600, 3000.0, 2.0)
    p._spec_threat = (NS(), NS(vulns=[NS(plan=_plan("Blimp6", 2100.0), verdict="held"),
                                      NS(plan=_plan("Ceram30", 1500.0), verdict="held")]),
                      [NS(label="Sniper 0-2", actions=("A",))], 12)
    rushes_upcoming = rushes.upcoming_round
    return rushes_upcoming


def test_items_of_all_four_kinds(monkeypatch) -> None:
    import bloonsim.decision.rushes as rushes
    import bloonsim.decision.threats as threats

    monkeypatch.setattr(rushes, "upcoming_round", lambda plan: 13)
    monkeypatch.setattr(threats, "reserve_plan", lambda *a, **k: None)
    p = _Stub()
    _planted(p)
    items = p._spec_items(_obs())
    kinds = [i.kind for i in items]
    assert kinds.count("kill") == 2 * 3  # 2 plans x (no reaction + 2 robust sets)
    assert kinds.count("survive") == 2
    assert kinds.count("threat") == 2
    assert kinds.count("eco") == 2  # the tier-4 step + the farm's next tier
    # speculate.kinds ["kill"] (pro.json since e10_match11): the kinds without a reader are not even built
    k = _Stub()
    k.spec = Speculator(workers=8, kinds=("kill",))
    _planted(k)
    assert {i.kind for i in k._spec_items(_obs())} == {"kill"}
    assert k._spec_read_kw(_obs())["sig"] == k._spec_sig(_obs())


def test_kill_verdict_served_after_an_eco_send_and_a_payout() -> None:
    """e10_match11: cash // 250 in the signature, 101 reads and 0 hits. A held verdict of decision N serves the
    send-time drop at N+2 when our cash fell by one eco send and his rose by one payout."""
    p = _Stub()
    o = _obs()
    p._spec_sets = ((), ("save",))
    p.spec.cache.put(Verdict(key=kill_key("2xZOMG", ("save",)), sig=p._spec_sig(o), record=NS(verdict="held"),
                             tick=1000, kind="kill"))
    later = _obs(tick=1120)
    later.me = NS(cash=2960.0)
    later.opponent = NS(cash=1750.0, lives=78)
    assert p._spec_held(later, "2xZOMG") == "save"
    assert p.spec.cache.take_stats()[0] == 1


def test_nothing_launches_while_a_triggered_think_is_busy(monkeypatch) -> None:
    import bloonsim.decision.rushes as rushes

    import bloonsim.decision.threats as threats

    monkeypatch.setattr(rushes, "upcoming_round", lambda plan: 13)
    monkeypatch.setattr(threats, "reserve_plan", lambda *a, **k: None)
    busy = _Stub(busy=True)
    _planted(busy)
    busy._spec_step(_obs())
    assert busy.launched == []
    assert busy.orders and "speculate queued" in busy.orders[-1]
    idle = _Stub(busy=False)
    _planted(idle)
    idle._spec_step(_obs())
    assert idle.launched and all(t.kind == "spec" and t.priority == 4 for t in idle.launched)
    assert "launched" in idle.orders[-1]


def test_cached_held_is_read() -> None:
    p = _Stub()
    o = _obs()
    p._spec_sets = ((), ("save",))
    sig = p._spec_sig(o)
    p.spec.sig = sig
    p.spec.cache.put(Verdict(key=kill_key("2xZOMG", ("save",)), sig=sig, record=NS(verdict="held"), tick=990,
                             kind="kill"))
    assert p._spec_held(o, "2xZOMG") == "save"
    assert p._spec_held(o, "other") is None
    old = _obs(tick=990 + 241)  # older than the kill max age: no longer fresh
    assert p._spec_held(old, "2xZOMG") is None


def test_off_or_inline_queues_nothing() -> None:
    p = _Stub()
    p._deferred = False
    p._spec_step(_obs())
    assert p.orders == [] and p.launched == []
