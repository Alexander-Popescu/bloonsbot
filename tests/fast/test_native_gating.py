"""[C2/C5] The per-tower native set, structured fallback reasons and the no-silent-fallback switches of the full-tick
engine bridge (``bloonsim.fast``): ``bridge.NATIVE_TOWER_TYPES`` / ``BLOONSIM_NATIVE_TOWERS``, ``FallbackReason``,
``Rollout(require_native=...)``, ``drive.make_strict``, ``Rollout.fallback_counts``, ``training_check`` and
``run_what_ifs(require_native=True)``."""

from __future__ import annotations

import dataclasses
import pickle

import pytest

from bloonsim.match.match import Match

from .helpers import SYNTHETIC_REFUSAL, refuse_tiers, zoo_state

#: the stage 2a towers whose low tiers compile into C++ specs
STAGE2A = ("DartMonkey", "TackTower", "SuperMonkey")
# [sim-cobra] every loadout tier but the Heli x/4 compiles since the Cobra port: the "unported tower" of these tests is
# the Cobra 3/1 and 1/3 of a ``tiers=4`` zoo made refused by helpers.refuse_tiers (a synthetic SpecUnsupported)


@pytest.fixture(scope="module")
def cfull():
    from bloonsim import fast

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built (python tools/build_core.py)")
    return fast.lib


@pytest.fixture
def no_env(monkeypatch):
    from bloonsim import fast
    from bloonsim.fast import bridge

    monkeypatch.delenv(bridge.NATIVE_TOWERS_ENV, raising=False)
    monkeypatch.delenv(fast.REQUIRE_NATIVE_ENV, raising=False)
    return monkeypatch


def _idle(gd, core: str = "py", towers=STAGE2A, **kw) -> Match:
    from bloonsim.match.config import Loadout, MatchConfig

    lo = Loadout(tuple(towers))
    m = Match.new(MatchConfig(map_name="park", loadouts=(lo, lo), seed=7, max_round=40, core=core, **kw), gd)
    for p in m.state.players:
        p.lives = 10 ** 6
        p.cash = 100000.0
    return m


# ---------------------------------------------------------------------------------------------------------------
# reasons
# ---------------------------------------------------------------------------------------------------------------


def test_fallback_reason_is_a_structured_string():
    from bloonsim.fast import FallbackReason, NativeRequired, Unsupported

    r = FallbackReason("tower_type", "BombTower: not native", 17)
    assert r == "BombTower: not native" and r.startswith("BombTower")
    assert (r.kind, r.detail, r.tower_id) == ("tower_type", "BombTower: not native", 17)
    assert r.label == "tower_type: BombTower: not native (tower 17)"
    r2 = pickle.loads(pickle.dumps(r))
    assert type(r2) is FallbackReason and (r2.kind, r2.detail, r2.tower_id) == (r.kind, r.detail, r.tower_id)
    e = pickle.loads(pickle.dumps(NativeRequired(r, tick=99)))
    assert isinstance(e.reason, FallbackReason) and e.reason.kind == "tower_type" and e.tick == 99
    assert "tick 99" in str(e) and "tower_type" in str(e)
    u = Unsupported("plain text")
    assert u.reason.kind == "import" and str(u) == "plain text"


def test_native_set_env_override(no_env):
    from bloonsim.fast import bridge

    assert bridge.native_tower_types() == bridge.NATIVE_TOWER_TYPES
    no_env.setenv(bridge.NATIVE_TOWERS_ENV, "all")
    assert bridge.native_tower_types() is None and bridge.tower_type_native("BombTower") and bridge.NATIVE_TOWERS
    no_env.setenv(bridge.NATIVE_TOWERS_ENV, "none")
    assert bridge.native_tower_types() == frozenset() and not bridge.NATIVE_TOWERS
    no_env.setenv(bridge.NATIVE_TOWERS_ENV, " DartMonkey, TackTower ")
    assert bridge.native_tower_types() == {"DartMonkey", "TackTower"}
    assert bridge.tower_type_native("TackTower") and not bridge.tower_type_native("SuperMonkey")
    no_env.setattr(bridge, "NATIVE_TOWER_TYPES", frozenset({"BombTower"}))
    no_env.delenv(bridge.NATIVE_TOWERS_ENV)
    assert bridge.native_tower_types() == {"BombTower"} and bridge.NATIVE_TOWERS


# ---------------------------------------------------------------------------------------------------------------
# per-tower gating in check_supported
# ---------------------------------------------------------------------------------------------------------------


def test_tower_outside_the_set_is_refused_per_tower(gd, cfull, no_env):
    from bloonsim.fast import bridge

    ms = zoo_state(gd, "py", STAGE2A, tiers=2)
    no_env.setattr(bridge, "NATIVE_TOWER_TYPES", frozenset())
    why = bridge.check_supported(ms, gd)
    assert why.kind == "tower_type" and why.startswith(bridge._TOWERS_ROUTED)
    assert ms.sides[0].towers[why.tower_id].type_name == "DartMonkey"
    # SuperMonkey alone left out: the first SuperMonkey tower is named
    no_env.setattr(bridge, "NATIVE_TOWER_TYPES", frozenset({"DartMonkey", "TackTower"}))
    why = bridge.check_supported(ms, gd)
    assert why.kind == "tower_type" and why.startswith("SuperMonkey")
    assert ms.sides[0].towers[why.tower_id].type_name == "SuperMonkey"
    # all three in the set: the field is native (low tiers compile)
    no_env.setattr(bridge, "NATIVE_TOWER_TYPES", frozenset(STAGE2A))
    assert bridge.check_supported(ms, gd) is None


def test_unported_spec_is_refused_even_when_listed(gd, cfull, no_env):
    from bloonsim.fast import bridge

    no_env.setenv(bridge.NATIVE_TOWERS_ENV, "all")
    # (NinjaMonkey 0/0 compiles since package 7: CreateTower; the Ice Tower since package 1+; [sim-cobra] the Cobra 3/1
    # and 1/3 since the Cobra port: the synthetic refusal stands in for an unported task)
    ms = zoo_state(gd, "py", ("CobraMonkey", "DartMonkey", "TackTower"), tiers=4)
    assert bridge.check_supported(ms, gd) is None or bridge.check_supported(ms, gd).kind == "spec"
    refuse_tiers(no_env)
    why = bridge.check_supported(ms, gd)
    assert why.kind == "spec" and why.startswith("CobraMonkey(") and SYNTHETIC_REFUSAL in why
    assert ms.sides[0].towers[why.tower_id].type_name == "CobraMonkey"


def test_other_reason_kinds(gd, cfull, no_env):
    from bloonsim.fast import bridge

    m = _idle(gd)
    assert bridge.check_supported(m.state, gd) is None
    ms = m.state
    ms.config = dataclasses.replace(ms.config, spectator=True)
    why = bridge.check_supported(ms, gd)
    assert why == "spectator match" and why.kind == "config"


def test_sweep_verified_type_refuses_its_unported_tiers(gd, cfull, no_env):
    """[sweep] A type made native by the coverage sweep (static.PACKAGE9_TOWER_TYPES: the Cobra) runs natively at its
    compiling tiers; a refused tier still falls back per tower with a structured spec reason. [package 3] The Glue
    Gunner's 3/x RemoveStatusEffect, [package 6+] the Sniper's x/4 Supply Drop (LaunchAircraft) and [sim-cobra] every
    Cobra tier are native: the refused tier is the synthetic one."""
    from bloonsim.fast import bridge, static

    assert {"CobraMonkey", "SniperMonkey"} <= static.PACKAGE9_TOWER_TYPES <= bridge.NATIVE_TOWER_TYPES
    ms = zoo_state(gd, "py", ("SniperMonkey", "GlueGunner", "CobraMonkey"), tiers=1)  # 1/0 each
    assert bridge.check_supported(ms, gd) is None
    ms = zoo_state(gd, "py", ("SniperMonkey", "GlueGunner", "CobraMonkey"), tiers=4)  # 3/1 each
    assert bridge.spec_reason(gd, "CobraMonkey", (0, 0, 0, 1)) is None  # [sim-cobra] BoostReducer, BloonAdjustment
    refuse_tiers(no_env)
    why = bridge.check_supported(ms, gd)
    assert why.kind == "spec" and why.startswith("CobraMonkey(") and SYNTHETIC_REFUSAL in why
    t = ms.sides[0].towers[why.tower_id]
    assert t.type_name == "CobraMonkey"
    assert bridge.spec_reason(gd, "SniperMonkey", (1, 1, 1, 1, 0, 0)) is None


# ---------------------------------------------------------------------------------------------------------------
# Rollout: strict mode and fallback counts
# ---------------------------------------------------------------------------------------------------------------


def test_rollout_strict_refuses_an_unported_tower(gd, cfull, no_env):
    from bloonsim.fast import NativeRequired, Rollout

    # (every zoo type is in the native set once package 3 lands, so the unported tower is a refused tier: [sim-cobra]
    # the synthetic Cobra 3/1 and 1/3; the tower_type kind is covered by test_tower_outside_the_set_is_refused_per_tower)
    refuse_tiers(no_env)
    ms = zoo_state(gd, "py", ("DartMonkey", "CobraMonkey", "TackTower"), tiers=4)
    r = Rollout(ms, gd, require_native=True)
    assert not r.is_native and r.fallback_reason.kind == "spec"
    with pytest.raises(NativeRequired) as ei:
        r.step(5)
    assert ei.value.reason.kind == "spec" and ei.value.tick == ms.tick
    assert r.tick == ms.tick and r.python_ticks == 0  # nothing ran


def test_rollout_counts_fallback_reasons(gd, cfull, no_env):
    from bloonsim import fast
    from bloonsim.fast import Rollout

    # the synthetic Cobra 3/1 refusal (spec) every tick; [sim-cobra] the flags the Python ticks give the Cobras
    # (boost_reducer, bloon_adjustment) are native state now, so no tower_state reason follows
    refuse_tiers(no_env)
    ms = zoo_state(gd, "py", ("DartMonkey", "CobraMonkey", "TackTower"), tiers=4)
    m = Match.from_state(ms, gd)
    before = {k: fast.FALLBACK_TICKS[k] for k in ("spec", "tower_state")}
    r = Rollout(ms, gd)
    r.step(12)
    m.step(12)
    assert r.digest() == m.digest()
    assert r.python_ticks == 12 and sum(r.fallback_counts.values()) == 12
    kinds: dict[str, int] = {}
    for why, n in r.fallback_counts.items():
        assert why.kind == "spec" and why.startswith("CobraMonkey(") and SYNTHETIC_REFUSAL in why, why
        kinds[why.kind] = kinds.get(why.kind, 0) + n
    assert set(kinds) == {"spec"}
    assert any(t.flags.get("boost_reducer") for t in m.state.sides[0].towers.values())
    assert {k: fast.FALLBACK_TICKS[k] - before[k] for k in kinds} == kinds
    assert f"{kinds['spec']} x spec" in fast.format_counts(r.fallback_counts)
    assert r.clone().fallback_counts == {}


def test_rollout_strict_action_tick(gd, cfull, no_env):
    """An action the C++ engine does not apply (SetLives; SetCursor is native since package 6): a strict Rollout stops
    at its tick, native until then; a [C3] PlaceTower of a native type stays native."""
    from bloonsim.fast import NativeRequired, Rollout
    from bloonsim.match.actions import PlaceTower, SendBloons, SetCursor, SetLives

    m = _idle(gd)
    m.step(600)
    r = Rollout(m.state, gd, require_native=True)
    assert r.is_native
    r.submit(1, SendBloons("RedGroup1"))
    t0 = r.tick
    r.submit(0, PlaceTower("DartMonkey", 60.0, 150.0), at_tick=t0 + 20)
    r.submit(0, SetCursor(60.0, 150.0), at_tick=t0 + 30)
    r.submit(0, SetLives(5), at_tick=t0 + 40)
    with pytest.raises(NativeRequired) as ei:
        r.step(100)
    assert ei.value.reason.kind == "action" and ei.value.reason.startswith("SetLives")
    assert r.tick == t0 + 40 == ei.value.tick and r.python_ticks == 0
    last = r.state.action_results[-1]
    assert type(last.action) is SetCursor and last.accepted and len(r.state.sides[0].towers) == 1
    # not strict: the action tick runs on Python and is counted
    r2 = Rollout(m.state, gd)
    r2.submit(0, SetLives(5), at_tick=t0 + 40)
    r2.step(100)
    assert [w.kind for w in r2.fallback_counts][:1] == ["action"]


def test_rollout_disabled_and_env_default(gd, cfull, no_env):
    from bloonsim import fast
    from bloonsim.fast import NativeRequired, Rollout

    m = _idle(gd)
    r = Rollout(m.state, gd, native=False)
    r.step(3)
    assert {w.kind for w in r.fallback_counts} == {"disabled"} and r.python_ticks == 3
    no_env.setenv(fast.REQUIRE_NATIVE_ENV, "1")
    r = Rollout(m.state, gd, native=False)
    assert r.require_native
    with pytest.raises(NativeRequired):
        r.step(1)
    assert not Rollout(m.state, gd, require_native=False).require_native


# ---------------------------------------------------------------------------------------------------------------
# Match(core="cpp_full"): strict matches
# ---------------------------------------------------------------------------------------------------------------


def test_strict_cpp_full_match(gd, cfull, no_env):
    from bloonsim.fast import NativeRequired
    from bloonsim.fast.drive import fallback_counts, make_strict

    m = make_strict(_idle(gd, "cpp_full"))
    m.step(900)
    assert m.tick == 900 and not fallback_counts(m)
    with pytest.raises(NativeRequired) as ei:
        make_strict(_idle(gd, "py"))
    assert ei.value.reason.kind == "disabled"
    refuse_tiers(no_env)  # [sim-cobra] the synthetic Cobra 3/1 refusal
    ms = zoo_state(gd, "cpp_full", ("DartMonkey", "CobraMonkey", "TackTower"), tiers=4)
    z = make_strict(Match.from_state(ms, gd))
    with pytest.raises(NativeRequired) as ei:
        z.step(10)
    assert ei.value.reason.kind == "spec"
    z2 = Match.from_state(zoo_state(gd, "cpp_full", ("DartMonkey", "CobraMonkey", "TackTower"), tiers=4), gd)
    z2.step(10)
    assert sum(fallback_counts(z2).values()) == 10


# ---------------------------------------------------------------------------------------------------------------
# training_check and parallel workers
# ---------------------------------------------------------------------------------------------------------------


def test_training_check(gd, cfull, no_env):
    from bloonsim import fast
    from bloonsim.fast import NativeRequired, bridge, training_check

    cfg = _idle(gd).state.config
    training_check(cfg, gd)  # [wave 1] the stage 2a towers are in the default native set
    no_env.setattr(bridge, "NATIVE_TOWER_TYPES", frozenset())
    with pytest.raises(NativeRequired) as ei:
        training_check(cfg, gd)
    kinds = [r.kind for r in ei.value.reasons]
    assert kinds == ["tower_type"] * 3 and ei.value.reason.startswith(bridge._TOWERS_ROUTED)
    no_env.setenv(bridge.NATIVE_TOWERS_ENV, ",".join(STAGE2A))
    training_check(cfg, gd)  # base specs compile
    probs = fast.native_problems(cfg, gd, upgrades=True)  # some upgrade orders do not compile yet
    assert {r.kind for r in probs} <= {"spec"}
    no_env.setenv(bridge.NATIVE_TOWERS_ENV, "DartMonkey,TackTower")
    with pytest.raises(NativeRequired) as ei:
        training_check(cfg, gd)
    assert [r.kind for r in ei.value.reasons] == ["tower_type"] and ei.value.reason.startswith("SuperMonkey")
    no_env.setenv(bridge.NATIVE_TOWERS_ENV, "all")
    cobra = dataclasses.replace(cfg, loadouts=tuple(
        dataclasses.replace(lo, towers=("DartMonkey", "CobraMonkey", "TackTower")) for lo in cfg.loadouts))
    training_check(cobra, gd)  # the Cobra's base spec compiles; [sim-cobra] the synthetic 3/x and x/3 refusal
    refuse_tiers(no_env)
    with pytest.raises(NativeRequired) as ei:
        training_check(cobra, gd, upgrades=True)
    assert ei.value.reason.kind == "spec" and ei.value.reason.startswith("CobraMonkey")
    with pytest.raises(NativeRequired) as ei:
        training_check(dataclasses.replace(cfg, spectator=True), gd)
    assert ei.value.reason.kind == "config"
    # a missing / stale extension fails first
    no_env.setattr(fast, "lib", None)
    no_env.setattr(fast, "LOAD_ERROR", "bloonsim._cfull ABI 2 != 3: stale build ignored")
    with pytest.raises(NativeRequired) as ei:
        training_check(cfg, gd)
    assert ei.value.reason.kind == "extension" and "stale" in ei.value.reason
    with pytest.raises(NativeRequired):
        fast.require_extension()


def test_parallel_require_native(gd, cfull, no_env):
    from bloonsim import fast
    from bloonsim.fast import NativeRequired, bridge
    from bloonsim.match.parallel import WhatIfJob, run_what_ifs
    from bloonsim.match.snapshot import to_bytes

    idle = _idle(gd)
    idle.step(300)
    job = WhatIfJob(state_bytes=to_bytes(idle.state), horizon_ticks=120, tag="idle")
    plain = run_what_ifs([job], workers=0, gd=gd)
    # loadout towers outside the native set: the job fails with the reason
    no_env.setenv(bridge.NATIVE_TOWERS_ENV, "none")
    with pytest.raises(NativeRequired) as ei:
        run_what_ifs([job], workers=0, gd=gd, require_native=True)
    assert ei.value.reason.kind == "tower_type"
    no_env.setenv(bridge.NATIVE_TOWERS_ENV, ",".join(STAGE2A))
    strict = run_what_ifs([job], workers=0, gd=gd, require_native=True)
    assert strict[0].digest == plain[0].digest and strict[0].end_tick == plain[0].end_tick
    # a state that falls back mid-job (an unported tower on the field) aborts it
    # ([sim-cobra] the synthetic Cobra 3/1 and 1/3 refusal; the Bomb Tower's TowerModifier compiles since package 4,
    # the Ice Tower since package 1+, every Cobra tier since sim-cobra)
    refuse_tiers(no_env)
    z = zoo_state(gd, "py", ("DartMonkey", "CobraMonkey", "TackTower"), tiers=4)
    zjob = WhatIfJob(state_bytes=to_bytes(z), horizon_ticks=30, tag="zoo")
    no_env.setenv(bridge.NATIVE_TOWERS_ENV, "DartMonkey,CobraMonkey,TackTower")
    with pytest.raises(NativeRequired) as ei:
        run_what_ifs([zjob], workers=0, gd=gd, require_native=True)
    assert ei.value.reason.kind == "spec" and ei.value.reason.startswith("CobraMonkey")
    # the extension is checked before any worker starts
    no_env.setattr(fast, "lib", None)
    with pytest.raises(NativeRequired) as ei:
        run_what_ifs([job], workers=2, gd=gd, require_native=True)
    assert ei.value.reason.kind == "extension"
