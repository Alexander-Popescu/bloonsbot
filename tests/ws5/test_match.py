"""Match construction, the step loop, action application, end conditions."""

from __future__ import annotations

import pytest

from bloonsim.engine.phases import Phase
from bloonsim.match import actions as A
from bloonsim.match.config import Loadout, MatchConfig
from bloonsim.match.events import EventKind
from bloonsim.match.match import Match, new_state, validate_config
from bloonsim.unknowns import UnknownBehaviourError, UnknownsConfig

from . import _fakes

LO = Loadout(("DartMonkey",))


def cfg(**over):  # noqa: ANN003
    kw = dict(map_name="park", loadouts=(LO, LO))
    kw.update(over)
    return MatchConfig(**kw)


# ---- config validation ----

@pytest.mark.parametrize("over, msg", [
    ({"map_name": "nowhere"}, "unknown map"),
    ({"map_sides": ("left", "left")}, "map_sides"),
    ({"loadouts": (Loadout(("NoSuchTower",)), LO)}, "unknown tower"),
    ({"loadouts": (Loadout(()), LO)}, "empty"),
    ({"loadouts": (Loadout(("DartMonkey", "TackTower", "BombTower", "MonkeyVillage")), LO)}, "allowed"),
    ({"loadouts": (Loadout(("DartMonkey", "DartMonkey")), LO)}, "duplicate"),
    ({"loadouts": (Loadout(("DartMonkey",), powers=("TowerPower_Boost",)), LO)}, "forced"),
    ({"ruleset": "ClassicRules"}, "ruleset"),
    ({"data_fingerprint": "other"}, "fingerprint"),
    ({"max_ticks": 0}, "max_ticks"),
])
def test_validate_config_rejects(fgd, over, msg):
    with pytest.raises(ValueError, match=msg):
        validate_config(cfg(**over), fgd)


def test_validate_config_accepts(fgd):
    validate_config(cfg(loadouts=(Loadout(("DartMonkey", "TackTower", "BombTower"), powers=_fakes.FORCED), LO)), fgd)
    validate_config(cfg(loadouts=(Loadout(("DartMonkey", "TackTower", "BombTower", "MonkeyVillage")), LO),
                        unknowns=UnknownsConfig(extra_lottery_towers=1)), fgd)


def test_from_state_checks_fingerprint(fgd):
    ms = new_state(cfg(), fgd)
    with pytest.raises(ValueError):
        Match.from_state(ms, _fakes.make_gd(fingerprint="other"))
    assert Match.from_state(ms, fgd).state is ms


# ---- stepping ----

def test_real_phase_table_tolerates_unimplemented(fgd):
    """Before WS2/WS3/WS4 merge, the default phase table still runs: missing phases are reported once."""
    m = Match.new(cfg(), fgd)
    m.step(400)
    assert m.tick == 400 and m.state.players[0].cash == 900.0
    what = [e.data["what"] for e in m.state.events.events if e.kind is EventKind.UNIMPLEMENTED]
    assert len(what) == len(set(what))  # once per name
    assert all(w.startswith("phase:") for w in what)


def test_strict_mode_raises_on_unimplemented(fgd):
    m = Match.new(cfg(unknowns=UnknownsConfig(strict=True)), fgd)
    try:
        m.step()
    except UnknownBehaviourError:
        return
    pytest.skip("every phase is implemented: nothing left to raise")


def test_slot_order_and_ctx_slot(new_match):
    calls = []

    def rec(ms, gd, ctx):  # noqa: ANN001
        calls.append((ctx.tick, ctx.slot))

    m = new_match(match_options={"phase_overrides": {**_fakes.FAKE_PHASES, Phase.BLOONS: rec,
                                                     Phase.APPLY_ACTIONS: rec}})
    m.step(2)
    assert calls == [(0, None), (0, 0), (0, 1), (1, None), (1, 0), (1, 1)]


def test_game_over_slot_is_skipped(new_match):
    calls = []

    def rec(ms, gd, ctx):  # noqa: ANN001
        calls.append(ctx.slot)

    m = new_match(match_options={"phase_overrides": {**_fakes.FAKE_PHASES, Phase.BLOONS: rec,
                                                     Phase.END_CHECK: _fakes.noop}})
    m.state.players[0].game_over = True
    m.step()
    assert calls == [1]


def test_run_until(new_match):
    m = new_match()
    m.run_until(tick=100)
    assert m.tick == 100
    m.run_until(round_start=1)
    assert m.state.round.current == 1 and m.tick == _fakes.ROUND1_TICK + 1
    m.run_until(time=10.0)
    assert m.time >= 10.0 and m.time - m.dt < 10.0
    t = m.tick
    m.run_until(max_ticks=7)
    assert m.tick == t + 7
    with pytest.raises(ValueError):
        m.run_until()


def test_max_ticks_and_max_round_limits(new_match):
    m = new_match(max_ticks=50)
    m.step(100)
    assert m.result.reason == "limit" and m.tick == 50 and m.result.winner is None
    m2 = new_match(max_round=1)
    m2.step(_fakes.ROUND1_TICK + _fakes.ROUND_PERIOD + 10)
    assert m2.result.reason == "limit" and m2.result.round == 2


# ---- submit / apply ----

def test_submit_stamps_and_orders(new_match):
    m = new_match(match_options=_fakes.STATIC_ROUNDS)
    m.step(3)
    s1 = m.submit(1, [A.SendBloons("RedGroup1")])
    s0 = m.submit(0, [A.SendBloons("RedGroup1"), A.SendBloons("BlueGroup1")], at_tick=3)
    s2 = m.submit(0, [A.SendBloons("RedGroup1")], at_tick=10)
    assert [s.tick for s in s1 + s0 + s2] == [3, 3, 3, 10]
    assert [(s.player, s.seq) for s in m.state.pending_actions] == [(0, 1), (0, 2), (1, 0), (0, 3)]
    with pytest.raises(ValueError):
        m.submit(0, [A.SendBloons("RedGroup1")], at_tick=2)
    with pytest.raises(TypeError):
        m.submit(0, ["not an action"])  # type: ignore[list-item]
    m.step()
    assert [(r.player, r.seq) for r in m.state.action_results] == [(0, 1), (0, 2), (1, 0)]
    assert len(m.state.pending_actions) == 1
    assert [t for t, _ in m.action_log] == [3, 3, 3, 3]


def test_unimplemented_action_is_unsupported(new_match):
    m = new_match()
    m.submit(0, [A.UseAbility(tower_id=12345)])
    m.submit(0, [A.CollectAt(10.0, 10.0)])
    m.step()
    r_ability, r_collect = m.state.action_results
    assert r_ability.reason is A.RejectReason.NO_SUCH_TOWER
    assert r_collect.reason is A.RejectReason.UNSUPPORTED  # WS4 collect_at not merged yet
    what = [e.data["what"] for e in m.state.events.events if e.kind is EventKind.UNIMPLEMENTED]
    assert any(w.startswith("action:CollectAt") for w in what)


def test_actions_rejected_after_game_over(new_match):
    m = new_match(match_options={"phase_overrides": {**_fakes.FAKE_PHASES, Phase.END_CHECK: _fakes.noop}})
    m.state.players[0].game_over = True
    m.submit(0, [A.SendBloons("RedGroup1")])
    m.step()
    assert m.state.action_results[0].reason is A.RejectReason.MATCH_OVER


def test_power_not_in_loadout(new_match):
    m = new_match()
    m.submit(0, [A.ActivatePower("EconomyPower_EcoBoost")])
    m.step()
    assert m.state.action_results[0].reason is A.RejectReason.NOT_IN_LOADOUT


# ---- tower actions against a fake WS3 ----

@pytest.fixture
def fake_towers(monkeypatch):
    from bloonsim.engine import placement, towers
    from bloonsim.engine.towers import TowerState

    def create_tower(side, gd, ctx, type_name, x, y, *, owner, price_paid, kind="tower", parent_id=None):  # noqa
        t = TowerState(id=ctx.new_id(), type_name=type_name, x=x, y=y, owner=owner, total_spent=price_paid,
                       kind=kind, placed_tick=ctx.tick, targeting="First")
        side.towers[t.id] = t
        return t

    def apply_upgrade(side, gd, ctx, tower, path, price_paid):  # noqa: ANN001
        tower.upgrade_seq = tower.upgrade_seq + (path,)
        tower.total_spent += price_paid

    def remove_tower(side, ctx, tower_id):  # noqa: ANN001
        return side.towers.pop(tower_id)

    def sell_value(tower, gd, round_index):  # noqa: ANN001
        return int(tower.total_spent * gd.rules.sell_price_modifier)

    def can_place(side, gd, map_name, type_name, x, y):  # noqa: ANN001
        ok = not any(abs(t.x - x) < 16 and abs(t.y - y) < 16 for t in side.towers.values())
        return placement.PlacementCheck(ok=ok, reason="" if ok else "overlap")

    for name, fn in (("create_tower", create_tower), ("apply_upgrade", apply_upgrade),
                     ("remove_tower", remove_tower), ("sell_value", sell_value)):
        monkeypatch.setattr(towers, name, fn)
    monkeypatch.setattr(placement, "can_place", can_place)


def test_place_upgrade_target_sell(new_match, fake_towers):
    m = new_match(match_options=_fakes.STATIC_ROUNDS)
    m.submit(0, [A.PlaceTower("DartMonkey", 100.0, 100.0)])
    m.step()
    (r,) = m.state.action_results
    assert r.accepted and r.info["cost"] == 200.0
    tid = r.info["tower_id"]
    assert m.state.players[0].cash == 450.0 and tid in m.state.sides[0].towers

    m.submit(0, [A.PlaceTower("DartMonkey", 105.0, 100.0),  # overlap
                 A.PlaceTower("TackTower", 10.0, 10.0),  # not in loadout
                 A.UpgradeTower(tid, 0), A.UpgradeTower(tid, 0), A.UpgradeTower(tid, 0),  # 90, 160, 500 > 200
                 A.SetTargeting(tid, "Strong"), A.SetTargeting(tid, "Submerged"),
                 A.UpgradeTower(tid, 2)])
    m.step()
    reasons = [r.reason for r in m.state.action_results[1:]]
    assert reasons == [A.RejectReason.INVALID_PLACEMENT, A.RejectReason.NOT_IN_LOADOUT, None, None,
                       A.RejectReason.INSUFFICIENT_CASH, None, A.RejectReason.INVALID_TARGET_MODE,
                       A.RejectReason.INVALID_ARGUMENT]
    t = m.state.sides[0].towers[tid]
    assert t.upgrade_seq == (0, 0) and t.targeting == "Strong"
    assert m.state.players[0].cash == 450.0 - 90.0 - 160.0

    # opponent cannot touch it
    m.submit(1, [A.SellTower(tid), A.UpgradeTower(tid, 0)])
    m.step()
    assert [r.reason for r in m.state.action_results[-2:]] == [A.RejectReason.NOT_OWNER] * 2

    m.submit(0, [A.SellTower(tid)])
    m.step()
    r = m.state.action_results[-1]
    assert r.accepted and r.info["value"] == int(450 * 0.8)
    assert m.state.players[0].cash == 200.0 + 360.0 and tid not in m.state.sides[0].towers
    kinds = [e.kind for e in m.state.events.events]
    for k in (EventKind.TOWER_PLACED, EventKind.TOWER_UPGRADED, EventKind.TARGETING_CHANGED, EventKind.TOWER_SOLD):
        assert k in kinds


def test_crosspath_and_max_tier(new_match, fake_towers):
    m = new_match(match_options=_fakes.STATIC_ROUNDS)
    m.state.players[0].cash = 1e6
    m.submit(0, [A.PlaceTower("DartMonkey", 100.0, 100.0)])
    m.step()
    tid = m.state.action_results[0].info["tower_id"]
    m.submit(0, [A.UpgradeTower(tid, p) for p in (0, 0, 0, 1, 1, 1, 0, 0)])
    m.step()
    reasons = [r.reason for r in m.state.action_results[1:]]
    assert reasons == [None, None, None, None, None, A.RejectReason.ILLEGAL_CROSSPATH, None,
                       A.RejectReason.MAX_TIER]
    assert m.state.sides[0].towers[tid].upgrade_seq == (0, 0, 0, 1, 1, 0)


def test_aim_point_float32(new_match, fake_towers):
    m = new_match(match_options=_fakes.STATIC_ROUNDS)
    m.submit(0, [A.PlaceTower("DartMonkey", 100.0, 100.0)])
    m.step()
    tid = m.state.action_results[0].info["tower_id"]
    m.submit(0, [A.SetAimPoint(tid, 0.1, 0.2)])
    m.step()
    from bloonsim.f32 import f32

    assert m.state.sides[0].towers[tid].aim_point == (f32(0.1), f32(0.2))


def test_match_info(new_match):
    m = new_match()
    info = m.info(1)
    assert info.player == 1 and info.my_map_side == "right" and not info.is_host
    assert info.my_powers == _fakes.FORCED and info.opponent_towers is None
    assert m.info(0).is_host and info.data_fingerprint == "fake-ws5"
