"""Wave-1 smoke test: every module imports, and the WS0 contracts hold.  [WS0]"""

from __future__ import annotations

import importlib
import pickle
import pkgutil
import sys
from types import SimpleNamespace

import numpy as np
import pytest

import bloonsim


def _all_module_names() -> list[str]:
    return sorted(info.name for info in pkgutil.walk_packages(bloonsim.__path__, prefix="bloonsim."))


EXPECTED_MODULES = {
    "bloonsim.constants", "bloonsim.unknowns", "bloonsim.rng", "bloonsim.f32", "bloonsim.__main__",
    "bloonsim.data.locate", "bloonsim.data.jsonc", "bloonsim.data.rules", "bloonsim.data.bloons",
    "bloonsim.data.sends", "bloonsim.data.rounds", "bloonsim.data.towers", "bloonsim.data.upgrades",
    "bloonsim.data.powers", "bloonsim.data.maps", "bloonsim.data.mask", "bloonsim.data.gamedata",
    "bloonsim.engine.state", "bloonsim.engine.phases", "bloonsim.engine.paths", "bloonsim.engine.bloons",
    "bloonsim.engine.spawning", "bloonsim.engine.freeplay", "bloonsim.engine.towers", "bloonsim.engine.placement",
    "bloonsim.engine.targeting", "bloonsim.engine.weapons", "bloonsim.engine.projectiles", "bloonsim.engine.damage",
    "bloonsim.engine.tasks", "bloonsim.engine.tasks.core", "bloonsim.engine.tasks.special",
    "bloonsim.engine.tasks.powers", "bloonsim.engine.status", "bloonsim.engine.modifiers",
    "bloonsim.engine.abilities", "bloonsim.engine.subtowers", "bloonsim.engine.collectables",
    "bloonsim.match.config", "bloonsim.match.state", "bloonsim.match.actions", "bloonsim.match.events",
    "bloonsim.match.network", "bloonsim.match.rounds", "bloonsim.match.economy", "bloonsim.match.sends",
    "bloonsim.match.powers", "bloonsim.match.match", "bloonsim.match.observation", "bloonsim.match.snapshot",
    "bloonsim.match.scenario", "bloonsim.match.parallel", "bloonsim.match.runner",
    "bloonsim.players.base", "bloonsim.players.idle", "bloonsim.players.replay", "bloonsim.players.scripted",
    "bloonsim.players.bot_adapter",
    "bloonsim.ui.app", "bloonsim.ui.assets", "bloonsim.ui.render", "bloonsim.ui.hud", "bloonsim.ui.human",
    "bloonsim.ui.__main__",
}


def test_every_module_imports():
    names = _all_module_names()
    missing = EXPECTED_MODULES - set(names)
    assert not missing, f"modules missing from the package: {sorted(missing)}"
    for name in names:
        importlib.import_module(name)


def test_import_order_independent():
    """Leaf modules involved in import cycles import cleanly (a full fresh-interpreter check belongs in CI)."""
    for name in ("bloonsim.engine.collectables", "bloonsim.match.state", "bloonsim.engine.tasks.special"):
        importlib.import_module(name)


def test_ui_does_not_import_pygame_eagerly():
    for name in _all_module_names():
        importlib.import_module(name)
    assert "pygame" not in sys.modules


def test_phase_tables_complete_and_resolvable():
    from bloonsim.engine import phases

    order = phases.UPDATE_ORDER
    assert len(set(order)) == len(order)
    assert set(order) == set(phases.Phase)
    assert set(phases.PHASE_IMPL) == set(phases.Phase)
    assert order == phases.PRE_ORDER + phases.SLOT_PHASE_ORDER + phases.POST_ORDER
    # ES §2.1 order inside one slot
    assert phases.SLOT_PHASE_ORDER[:4] == (phases.Phase.BLOONS, phases.Phase.TASKS, phases.Phase.TOWERS,
                                          phases.Phase.ROUND_SPAWNING)
    assert phases.SLOT_PHASE_ORDER[-1] is phases.Phase.INCOME
    table = phases.resolve_phase_table()
    assert all(callable(fn) for _, fn in table)
    for dotted in phases.ROUND_START_HOOKS + phases.ROUND_END_HOOKS:
        assert callable(phases.resolve(dotted))


def test_timestep_constants_are_float32():
    from bloonsim import constants
    from bloonsim.f32 import f32

    assert constants.DT == f32(1 / 60) == 0.01666666753590107
    assert constants.MAX_TICKS_PER_FRAME == 6
    assert constants.BLOON_TYPE_FLAGS["Red"] == 0x2 and constants.BLOON_TYPE_FLAGS["ZOMG"] == 0x4000
    assert constants.STATUS_FLAGS["Regen"] == 0x400 and constants.STATUS_FLAGS["Freeplay"] == 0x400000
    assert constants.STATUS_FLAGS["StrongGlueBottom"] == 1 << 38
    for name in constants.PROVISIONAL:
        assert hasattr(constants, name.split()[0]), name


def test_float32_tick_boundaries():
    """Tick numbers implied by ES with float32 accumulation (used throughout WORK_BREAKDOWN.md)."""
    from bloonsim.constants import DT
    from bloonsim.f32 import f32

    def ticks_until(threshold: float, start: float = 0.0) -> int:
        t, n = f32(start), 0
        while not t >= f32(threshold):
            t, n = f32(t + DT), n + 1
        return n

    assert ticks_until(6.0) == 360  # first income payout / round 1 start
    assert ticks_until(30.0, 15.0) == 901  # first boost ready (ES expects ~900)
    assert ticks_until(12.0) == 721  # Tower Boost / Bloon Boost window


def test_rng_generators():
    from bloonsim.rng import Lehmer16807, MinStdRand, tower_reseed_states

    r = MinStdRand.seeded(1)
    assert [r.next(), r.next()] == [48271, 182605794]  # std::minstd_rand from 1
    assert MinStdRand.seeded(0).state == 1
    assert MinStdRand.seeded(2**31 - 1).state == 1
    lr = Lehmer16807()
    assert [lr.next(), lr.next()] == [16807, 282475249]
    # ReSeedTowers: towers without sub-objects get 16807, 282475249, ... (ES dynamic check #8)
    states = tower_reseed_states([0, 0, 1, 0])
    assert [s for s, _ in states][:2] == [16807, 282475249]
    assert len(states[2][1]) == 1 and states[3][0] not in (states[2][0], states[2][1][0])


def test_named_streams_are_independent_and_reproducible():
    from bloonsim.rng import RngStreams

    a, b = RngStreams(seed=7), RngStreams(seed=7)
    xa = [a.get("side0.clock_seed").next_u64() for _ in range(3)]
    b.get("side1.libc_rand").next_u64()  # touching another stream must not shift side0.clock_seed
    xb = [b.get("side0.clock_seed").next_u64() for _ in range(3)]
    assert xa == xb
    assert RngStreams(seed=8).get("side0.clock_seed").next_u64() != xa[0]
    s = RngStreams(seed=1).get("x")
    assert all(0.0 <= s.random() < 1.0 for _ in range(100))
    assert all(1 <= s.minstd_seed() <= 2**31 - 2 for _ in range(100))


def test_player_protocol():
    from bloonsim.match.actions import SendBloons
    from bloonsim.players.base import Player
    from bloonsim.players.bot_adapter import BotPlayer
    from bloonsim.players.idle import IdlePlayer
    from bloonsim.players.scripted import ScriptedPlayer
    from bloonsim.ui.human import HumanPlayer

    for p in (IdlePlayer(), HumanPlayer(), ScriptedPlayer(), BotPlayer(policy=None)):
        assert isinstance(p, Player), type(p)
    h = HumanPlayer()
    h.push(SendBloons("RedGroup1"))
    assert h.act(None) == (SendBloons("RedGroup1"),)  # type: ignore[arg-type]
    assert h.act(None) == ()  # type: ignore[arg-type]


def test_configs_construct():
    from bloonsim.match.config import Loadout, MatchConfig, Visibility, VisibilityConfig
    from bloonsim.unknowns import UnknownsConfig

    cfg = MatchConfig(map_name="park", loadouts=(Loadout(("DartMonkey",)), Loadout(("DartMonkey",))))
    assert cfg.ruleset == "FreePowerups_BoostsOnly" and cfg.mode == "Assault"
    assert cfg.unknowns == UnknownsConfig()
    assert VisibilityConfig().opponent_cash is Visibility.HIDDEN
    assert all(getattr(VisibilityConfig.full(), f) is Visibility.EXACT for f in VisibilityConfig.__dataclass_fields__)


def _tiny_state():
    from bloonsim.engine.state import SideState
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.state import MatchState, PlayerState, PowerTrackerState
    from bloonsim.rng import RngStreams

    lo = Loadout(("DartMonkey",))
    cfg = MatchConfig(map_name="park", loadouts=(lo, lo), seed=3)
    players = [PlayerState(index=i, loadout=lo, cash=650.0, income=250.0, lives=150,
                           powers=[PowerTrackerState(power="TowerPower_Boost", max_uses=3, elapsed=15.0)])
               for i in (0, 1)]
    sides = [SideState(index=i, map_name="park", map_side=s) for i, s in ((0, "left"), (1, "right"))]
    return MatchState(config=cfg, players=players, sides=sides, rng=RngStreams(seed=3))


def test_state_is_plain_picklable_data():
    ms = _tiny_state()
    ms.sides[0].bloons.health = np.array([1.0, 10.0], dtype=np.float32)
    ms.rng.get("side0.clock_seed").next_u64()
    clone = pickle.loads(pickle.dumps(ms, pickle.HIGHEST_PROTOCOL))
    assert clone is not ms
    assert np.array_equal(clone.sides[0].bloons.health, ms.sides[0].bloons.health)
    assert clone.rng.get("side0.clock_seed").next_u64() == ms.rng.get("side0.clock_seed").next_u64()
    assert ms.ids.new() == 1 and ms.ids.new() == 2


def test_live_task_loop_and_registries():
    from bloonsim.engine import tasks
    from bloonsim.engine.phases import StepContext
    from bloonsim.data.towers import TaskSpec
    from bloonsim.match.events import EventKind

    for t in ("Projectile", "MultiFire", "AreaOfEffect", "Damage", "StatusEffect", "TowerModifier",
              "Collectable", "IncomeChange", "ApplyBloonSpawnModifier"):
        assert t in tasks.HANDLERS, t
    for k in ("projectile", "aoe", "timer", "collectable", "tower_modifier"):
        assert k in tasks.LIVE_PROCESSORS, k

    ms = _tiny_state()
    ctx = StepContext(ms=ms, gd=None, tick=5, slot=0)  # type: ignore[arg-type]
    seen: list[int] = []

    def proc(side, gd, c, task):  # noqa: ANN001
        seen.append(task.id)
        if task.id == 1:  # a task created during the pass runs next tick, after the existing ones
            side.pending_tasks.append(SimpleNamespace(id=3, kind="smoke_kind", alive=True))

    tasks.LIVE_PROCESSORS["smoke_kind"] = proc
    try:
        side = ms.sides[0]
        side.tasks[1] = SimpleNamespace(id=1, kind="smoke_kind", alive=True)
        side.tasks[2] = SimpleNamespace(id=2, kind="smoke_kind", alive=False)
        side.tasks[4] = SimpleNamespace(id=4, kind="no_such_kind", alive=True)
        tasks.process_live_tasks(ms, None, ctx)  # type: ignore[arg-type]
        assert seen == [1] and list(side.tasks) == [1, 2, 4, 3]
        tasks.clean_targets(ms, None, ctx)  # type: ignore[arg-type]
        assert list(side.tasks) == [1, 4, 3]
        tasks.process_live_tasks(ms, None, ctx)  # type: ignore[arg-type]
        assert seen == [1, 1, 3]
    finally:
        del tasks.LIVE_PROCESSORS["smoke_kind"]
    tctx = tasks.TaskContext(side=ms.sides[0], gd=None, ctx=ctx, owner_player=0)  # type: ignore[arg-type]
    tasks.run_task(TaskSpec(type="Effect", params={}), tctx)
    tasks.run_task(TaskSpec(type="BrandNewTaskType", params={}), tctx)
    tasks.run_task(TaskSpec(type="BrandNewTaskType", params={}), tctx)
    unimpl = [e.data["what"] for e in ms.events.events if e.kind is EventKind.UNIMPLEMENTED]
    assert unimpl == ["live:no_such_kind", "BrandNewTaskType"]


def test_seam_defaults():
    from bloonsim.engine import modifiers, status, subtowers
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.towers import TowerState
    from bloonsim.match import economy, powers

    ms = _tiny_state()
    ctx = StepContext(ms=ms, gd=None, tick=0, slot=0)  # type: ignore[arg-type]
    b = ms.sides[0].bloons
    b.n, b.id = 1, np.array([7], dtype=np.int64)
    assert status.tick_statuses(ms.sides[0], None, ctx, 0) is status.NO_EFFECT  # type: ignore[arg-type]
    assert status.regrow_rate(ms.sides[0], 0) == 1.0
    status.on_pop(ms.sides[0], 7, [8, 9])
    subtowers.process_aircraft(ms, None, ctx)  # type: ignore[arg-type]
    t = TowerState(id=1, type_name="DartMonkey", x=0.0, y=0.0)
    assert modifiers.effective_value(t, "Cooldown", 0.75) == 0.75
    assert modifiers.has_flag(t, "CanTargetCamo", False) is False
    modifiers.recombine_if_dirty(ms.sides[0], None, ctx, t)  # type: ignore[arg-type]
    assert t.modifiers_dirty is False
    assert modifiers.price_multiplier(ms, None, 0, 0.0, 0.0) == 1.0  # type: ignore[arg-type]
    economy.lose_lives(ms, ctx, 0, 104)
    assert ms.players[0].lives == 46 and not ms.players[0].game_over
    economy.lose_lives(ms, ctx, 0, 616)
    assert ms.players[0].game_over
    # PROFILE seam: boost tracker starts half charged (15 s) and is ready after 901 ticks (float32)
    gd = SimpleNamespace(powers={"TowerPower_Boost": SimpleNamespace(max_cooldown=30.0)})
    p = ms.players[1]
    ctx1 = StepContext(ms=ms, gd=gd, tick=0, slot=1)  # type: ignore[arg-type]
    for _ in range(900):
        powers.process_profile(ms, gd, ctx1)  # type: ignore[arg-type]
    assert p.powers[0].elapsed < 30.0
    powers.process_profile(ms, gd, ctx1)  # type: ignore[arg-type]
    assert p.powers[0].elapsed >= 30.0
    assert abs(p.game_time - 901 / 60) < 1e-4


def test_strict_unknowns_raise():
    from dataclasses import replace

    from bloonsim.engine.phases import StepContext
    from bloonsim.unknowns import UnknownBehaviourError, UnknownsConfig, require

    ms = _tiny_state()
    ms.config = replace(ms.config, unknowns=UnknownsConfig(strict=True))
    ctx = StepContext(ms=ms, gd=None, tick=0)  # type: ignore[arg-type]
    with pytest.raises(UnknownBehaviourError):
        ctx.report_unknown("child_spacing_px")
    with pytest.raises(UnknownBehaviourError):
        require(ms.config.unknowns, "track_power_seed", None)
    assert require(UnknownsConfig(), "track_power_seed", None) is None


@pytest.mark.needs_game_data
def test_game_data_is_locatable(game_data_root):
    assert (game_data_root / "GameModeDefinitions" / "Modes" / "BoostsOnly.mode").is_file()
    assert (game_data_root / "GameModeDefinitions" / "RuleSets" / "FreePowerups_BoostsOnly.ruleset").is_file()
