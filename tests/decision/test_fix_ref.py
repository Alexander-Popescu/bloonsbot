"""[scan.cycle / new-tower chains] The fix rung's follow-ups of its own placement: the candidate's tiers / ability
name the fork's probe id; ``SearchPlayer._fix_ref_action`` binds it to the tower the Observation shows at the issued
spot (type, first seen after the issue, not standing before, within spot_px) and ``FixAction.emit`` sends them with
the real id, in order. The live cycle (owner 2026-11-05: "quickly selling and rebuying the tower to refresh ability,
mainly for big things like ace bomb; slight position changes and timing randomness"): sell, place >= 12 units away,
tiers, ability, each part after its sampled gap."""

from __future__ import annotations

import math
import random
from types import SimpleNamespace

from bloonsim.decision.actions import FixAction, FixNeed
from bloonsim.decision.player import SearchPlayer
from bloonsim.decision.search import DefenceCandidate
from bloonsim.match.actions import PlaceTower, SellTower, UpgradeTower, UseAbility
from bloonsim.players.scripted import _Budget, _Pending


class _P:
    """The fix rung's player surface (no match, no search)."""

    _fix_ref_action = SearchPlayer._fix_ref_action
    _cycle_gaps = SearchPlayer._cycle_gaps

    def __init__(self, live: bool = False) -> None:
        self.enact = SimpleNamespace(live=live, k={"spot_px": 12.0}, unsupported=set())
        self._refs: dict[str, int] = {}
        self._tower_seen: dict[int, int] = {}
        self._pending: list[_Pending] = []
        self.orders: list[str] = []
        self.notes: list[str] = []

    def _my_towers(self, obs):  # noqa: ANN001, ANN202
        return obs.my_board.towers

    def _note(self, s: str) -> None:
        self.notes.append(s)

    def _dt(self) -> float:
        return 1.0 / 60.0

    def _action_cost(self, obs, a, towers):  # noqa: ANN001, ANN202
        if isinstance(a, PlaceTower):
            return 1000.0
        if isinstance(a, UpgradeTower):
            return 500.0 if a.tower_id in towers else None
        return None


def _tw(i: int, typ: str, x: float, y: float) -> SimpleNamespace:
    return SimpleNamespace(id=i, type_name=typ, x=x, y=y)


def _obs(tick: int, towers: list) -> SimpleNamespace:  # noqa: ANN001
    return SimpleNamespace(tick=tick, round=20, player=0, me=SimpleNamespace(income=0.0),
                           my_board=SimpleNamespace(towers=tuple(towers)))


def _step(p: _P, need: FixNeed, tick: int, towers: list) -> list:  # noqa: ANN001
    obs = _obs(tick, towers)
    for t in towers:
        p._tower_seen.setdefault(int(t.id), tick)
    out: list[_Pending] = []
    from bloonsim.decision.actions import Actuation

    acts = FixAction.of(need, 0).emit(obs, Actuation(p, _Budget(50000.0), out))
    return acts


def test_ref_resolution_place_then_tiers_then_ability() -> None:
    old = _tw(7, "MonkeyAce", 300.0, 200.0)
    other = _tw(5, "MonkeyAce", 330.0, 200.0)  # standing before the issue at the very spot: never the new tower
    cand = DefenceCandidate(actions=(SellTower(7), PlaceTower("MonkeyAce", 330.0, 200.0), UpgradeTower(99, 1),
                                     UpgradeTower(99, 1), UseAbility(99, 5)), cost=2000.0, label="cycle:Ace#7")
    need = FixNeed(cand=cand, created=100, expires=10_000, needed_by=100, source="scan")
    p = _P()
    assert _step(p, need, 100, [old, other]) == [SellTower(7)]
    assert need.ref_of == {99: 1}
    assert _step(p, need, 101, [other]) == [PlaceTower("MonkeyAce", 330.0, 200.0)]
    p._pending = [_Pending(PlaceTower("MonkeyAce", 330.0, 200.0), 101, "place", cost=1000.0)]
    assert _step(p, need, 102, [other]) == []  # the placement's result first
    p._pending = []
    assert _step(p, need, 103, [other]) == []  # not on the field yet: the follow-ups wait
    new = _tw(12, "MonkeyAce", 331.5, 201.0)
    dart = _tw(13, "DartMonkey", 330.0, 200.5)  # wrong type at the spot
    assert _step(p, need, 104, [other, dart, new]) == [UpgradeTower(12, 1)]
    assert need.refs == {99: 12} and p._refs == {"fix#cycle:Ace#7#99": 12}
    assert _step(p, need, 105, [other, dart, new]) == [UpgradeTower(12, 1)]
    p._pending = [_Pending(UpgradeTower(12, 1), 105, "upgrade", cost=500.0)]
    assert _step(p, need, 106, [other, dart, new]) == []  # the ability after the last tier's result
    p._pending = []
    assert _step(p, need, 107, [other, dart, new]) == [UseAbility(12, 5)]
    assert need.done == need.n_parts


def test_ref_placement_never_shows_ends_the_rest() -> None:
    from bloonsim.players.scripted import PENDING_TIMEOUT_TICKS

    cand = DefenceCandidate(actions=(PlaceTower("BombShooter", 100.0, 100.0), UpgradeTower(50, 0)), cost=900.0,
                            label="new:BombSh->40")
    need = FixNeed(cand=cand, created=0, expires=100_000, needed_by=0, source="scan")
    p = _P()
    assert _step(p, need, 10, []) == [PlaceTower("BombShooter", 100.0, 100.0)]
    far = _tw(3, "BombShooter", 140.0, 100.0)  # 40 px away: not the placed tower
    assert _step(p, need, 20, [far]) == []
    assert _step(p, need, 11 + 2 * PENDING_TIMEOUT_TICKS, [far]) == []
    assert need.done == need.n_parts and any("never showed" in s for s in p.orders)


def test_live_cycle_order_and_gaps(gd) -> None:  # noqa: ANN001
    from tests.decision.test_scan_cycle import _fired

    from bloonsim.decision.vulnfinder import cycle_candidates, cycle_live_refusal

    ms = _fired(gd, ("MonkeyAce@0/4", "DartMonkey"), ("MonkeyAce", "DartMonkey"))
    ace = next(t for t in ms.sides[0].towers.values() if t.type_name == "MonkeyAce" and t.kind == "tower")
    row = cycle_candidates(ms, 0, gd, cap=60000.0, rng=random.Random(3))[0]
    assert cycle_live_refusal(gd, "MonkeyAce") == ""
    assert cycle_live_refusal(gd, "NoSuchTower")
    place = row.actions[1]
    assert math.hypot(place.x - ace.x, place.y - ace.y) >= 12.0 - 1e-6
    probe = row.actions[2].tower_id
    p = _P(live=True)
    p._cycle_human = __import__("bloonsim.screen.actuator", fromlist=["HumanGaps"]).HumanGaps.load(
        rng=random.Random(2))
    need = FixNeed(cand=row, created=0, expires=10**6, needed_by=0, source="scan")
    old = _tw(int(ace.id), "MonkeyAce", float(ace.x), float(ace.y))
    towers = [old]
    sent: list[tuple[int, object]] = []
    real = 777
    for tick in range(1000, 1000 + 60 * 120):
        acts = _step(p, need, tick, towers)
        for a in acts:
            sent.append((tick, a))
            if isinstance(a, SellTower):
                towers = []
            if isinstance(a, PlaceTower):
                towers = [_tw(real, "MonkeyAce", a.x + 0.5, a.y)]  # the client's spot, half a px off
        if need.done >= need.n_parts:
            break
    kinds = [type(a).__name__ for _t, a in sent]
    assert kinds == ["SellTower", "PlaceTower", "UpgradeTower", "UpgradeTower", "UpgradeTower", "UpgradeTower",
                     "UseAbility"], kinds
    assert all(a.tower_id == real for _t, a in sent[2:])
    assert sent[-1][1].slot == 5
    gaps = need.gaps
    assert len(gaps) == len(row.actions) and gaps[0] == 0 and all(g >= 1 for g in gaps[1:])
    for i in range(1, len(sent)):
        assert sent[i][0] - sent[i - 1][0] >= gaps[i], (i, sent[i][0] - sent[i - 1][0], gaps[i])
    assert len(set(gaps[1:])) > 1  # sampled, not one constant


def test_new_tower_chain_rows(gd) -> None:  # noqa: ANN001
    from tests.decision.test_scan_cycle import _fired

    from bloonsim.decision.vulnfinder import new_tower_chains

    ms = _fired(gd, ("MonkeyAce@0/4", "DartMonkey"), ("MonkeyAce", "DartMonkey"))
    rows = new_tower_chains(ms, 0, gd, cap=10000.0, loadout=("MonkeyAce", "DartMonkey"), exclude=("BananaFarm",))
    assert rows and all(r.cost <= 10000.0 for r in rows)
    for r in rows:
        assert r.label.startswith("new:") and isinstance(r.actions[0], PlaceTower)
        ids = {a.tower_id for a in r.actions[1:]}
        assert len(ids) == 1 and not ids & set(ms.sides[0].towers)  # the clone's id of the placed tower
    # the fix rung binds it: the first tier goes to the real tower at the spot
    r = rows[0]
    need = FixNeed(cand=r, created=0, expires=10**6, needed_by=0, source="scan")
    p = _P()
    assert _step(p, need, 10, []) == [r.actions[0]]
    pa = r.actions[0]
    assert _step(p, need, 11, [_tw(40, pa.tower, pa.x, pa.y)]) == [UpgradeTower(40, r.actions[1].path)]


def test_ready_ability_no_cycle_row(gd) -> None:  # noqa: ANN001
    from bloonsim.decision.vulnfinder import _ability_ready_any, cycle_candidates
    from bloonsim.engine.abilities import ability_ready
    from bloonsim.match.match import Match
    from tests.fast.zoos import Zoo, zoo_state

    m = Match.from_state(zoo_state(gd, Zoo(("MonkeyAce@0/4",), 0, 25, "park", loadout=("MonkeyAce",), lives=1000,
                                           cash=60000.0)), gd)
    m.step(1)
    ace = next(t for t in m.state.sides[0].towers.values() if t.type_name == "MonkeyAce" and t.kind == "tower")
    assert _ability_ready_any(m.state.sides[0], gd, ace, 5, ability_ready)  # Ground Zero on the plane, ready
    assert cycle_candidates(m.state, 0, gd, cap=60000.0, loadout=("MonkeyAce",)) == []
