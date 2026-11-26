"""Registries and static guarantees: WORK_BREAKDOWN §2 WS8 ("PROVISIONAL only shrinks; every UnknownsConfig field
has a reference comment"; every pending test names its knob/constant and is strict), ES constants, the task
registries against the data, and the determinism rules of ARCHITECTURE §6 (static part)."""

from __future__ import annotations

import ast
import dataclasses
import re
from pathlib import Path

import pytest

from bloonsim import constants
from bloonsim.f32 import f32
from bloonsim.unknowns import UnknownsConfig

from . import _oracle
from ._support import DYNAMIC_CHECKS, KNOWN_GAPS, LANDING_KNOBS, MISSING_KNOBS, PKG

pytestmark = pytest.mark.conformance

#: PROVISIONAL as of wave 1. The registry may only shrink (lldb results remove entries; nothing new is added
#: without an ES reference). If an entry is legitimately added, add it here in the same PR with its ES citation.
PROVISIONAL_BASELINE = {"GRID_CELL_PX", "SLOT_ORDER host=slot0"}

#: ES "UNKNOWN list" item -> where the simulator keeps the open choice.
ES_UNKNOWNS = {
    1: "knob:child_spacing_px",
    2: "knob:path_lengths_euclidean",
    3: "knob:can_target_underground",
    4: "knob:percentage_chance_other_statuses",
    5: "knob:return_to_sender_movement",
    6: "knob:boosts_affect_aircraft",
    7: "knob:farm_between_rounds",
    8: "const:GRID_CELL_PX",
    9: "knob:failsafe_uses_spawn_window",
    10: "gap:profile_0x240_timer",
    11: "knob:track_power_limited_amount_cap knob:track_power_uses_placement_radius knob:track_power_seed",
    # 12 (first boost tick): RESOLVED by trace ([sim-a-powers], CONFIRMED "ES#13" = 901), no open choice left
    13: "knob:host_slot const:SLOT_ORDER",
    14: "knob:bloon_boost_child_copy",
}


def test_missing_knobs_are_only_landing_ones():
    """Pending tests may name a knob a later workstream adds (then they skip); any other unknown name is a typo."""
    assert MISSING_KNOBS <= set(LANDING_KNOBS)
    if MISSING_KNOBS:
        pytest.skip(f"knobs not landed on this checkout: {sorted(MISSING_KNOBS)}")


def test_provisional_only_shrinks():
    assert set(constants.PROVISIONAL) <= PROVISIONAL_BASELINE
    for entry in constants.PROVISIONAL:
        assert hasattr(constants, entry.split()[0]), entry


def test_es_unknowns_all_have_a_home():
    knobs = {f.name for f in dataclasses.fields(UnknownsConfig)}
    for item, homes in ES_UNKNOWNS.items():
        for h in homes.split():
            kind, _, ident = h.partition(":")
            if kind == "knob":
                assert ident in knobs or ident in LANDING_KNOBS, (item, h)
            elif kind == "const":
                assert hasattr(constants, ident), (item, h)
            else:
                assert kind == "gap" and ident in KNOWN_GAPS, (item, h)


@pytest.mark.parametrize("gap", sorted(KNOWN_GAPS))
def test_known_gaps_are_still_gaps(gap):
    """When a knob/PROVISIONAL constant is added for a gap, move it out of KNOWN_GAPS (and ES_UNKNOWNS)."""
    knobs = {f.name for f in dataclasses.fields(UnknownsConfig)}
    candidates = {"profile_0x240_timer": ("profile_timer", "global_power_lock")}.get(gap, ())
    assert not any(c in k for k in knobs for c in candidates), f"{gap} now has a knob; update KNOWN_GAPS"


_CITATION = re.compile(r"ES|§|\.md|research|UNKNOWN|INFERRED|OQ|sim convention|CONFIRMED|open_questions", re.I)


def test_every_unknowns_field_has_a_reference_comment():
    src = (PKG / "unknowns.py").read_text().splitlines()
    fields = [f.name for f in dataclasses.fields(UnknownsConfig)]
    missing = []
    for name in fields:
        idx = next(i for i, line in enumerate(src) if re.match(rf"\s+{name}\s*:", line))
        doc = []
        j = idx - 1
        while j >= 0 and src[j].strip().startswith("#:"):
            doc.append(src[j])
            j -= 1
        header = next((src[k] for k in range(idx, -1, -1) if src[k].strip().startswith("# ----")), "")
        if not doc:
            missing.append(f"{name}: no '#:' comment")
        elif name not in ("strict", "extra") and not (_CITATION.search(" ".join(doc)) or _CITATION.search(header)):
            missing.append(f"{name}: comment cites no source")
    assert missing == []


def test_pending_tests_are_strict_and_named(request):
    """Every ``pending`` test in the suite is xfail(strict=True) and was declared through ``_support.pending``
    (which validates its knob/constant/rule/gap names and its dynamic check)."""
    here = Path(__file__).resolve().parent
    bad = []
    for item in request.session.items:
        if "pending" not in item.keywords or here not in Path(str(item.fspath)).resolve().parents:
            continue
        xf = item.get_closest_marker("xfail")
        fn = getattr(item, "function", None)
        meta = getattr(fn, "__pending__", None) or getattr(getattr(fn, "__wrapped__", None), "__pending__", None)
        if xf is None or not xf.kwargs.get("strict"):
            bad.append(f"{item.nodeid}: not xfail(strict=True)")
        if not meta or not meta.get("names") or meta.get("check") not in DYNAMIC_CHECKS:
            bad.append(f"{item.nodeid}: pending without check/names")
    assert bad == []


def test_no_plain_xfail_in_the_suite(request):
    here = Path(__file__).resolve().parent
    stray = [i.nodeid for i in request.session.items
             if i.get_closest_marker("xfail") and "pending" not in i.keywords
             and here in Path(str(i.fspath)).resolve().parents]
    assert stray == []


# ---------------------------------------------------------------------------------------------------------------
# ES-confirmed constants
# ---------------------------------------------------------------------------------------------------------------

ES_CONSTANTS = {
    "DT": f32(1 / 60),  # §1.1
    "MAX_TICKS_PER_FRAME": 6,  # §1.1
    "FRAME_REMAINDER_EPSILON": 0.001,  # §1.1
    "NEXT_ROUND_AFTER_HOST_COMPLETE_S": 4.5,  # §2.4
    "NEXT_ROUND_AFTER_GUEST_COMPLETE_S": 4.0,
    "NEXT_ROUND_BOTH_COMPLETE_HOST_LAST_S": 2.0,
    "NEXT_ROUND_GUEST_AFTER_HOST_S": 1.0,
    "FAILSAFE_EXTRA_S": 10.0,
    "GUEST_MIN_START_DELAY_S": 0.0001,
    "MIN_WAVE_DURATION_S": 0.1,  # rounds.md §2
    "MAX_SPAWNS_PER_WAVE_PER_TICK": 1,
    "FREEPLAY_BASE_ROUND": 43,  # rounds.md §6
    "FREEPLAY_GROUPS_PER_X": 0.2,
    "FREEPLAY_GROUPS_BASE": 3.0,
    "FREEPLAY_CERAMIC_HEALTH": 38.0,  # §3.6
    "SENT_MOAB_HEALTH_FACTOR": 0.5,  # §8.3
    "ZOMG_MIN_SPEED_FRACTION": 0.5,  # §3.1
    "LATE_SPEED_RAMP": (85.0, 115.0, 6.6),  # §3.1
    "CHILD_SPACING_MAX_PX": 20.0,  # §3.3
    "HIT_MEMORY_RING": 20,
    "MOAB_ANCESTOR_RING": 16,
    "REGROW_INTERVAL_S": 3.0,  # §3.5
    "REGROW_GLUED_RATE": 0.5,
    "NAPALM_RATE_EPSILON": 0.0001,  # §5.7
    "CRIPPLE_ZOMG_DURATION_MULT": 0.35,
    "SEND_QUEUE_SIZE": 5,  # §8.1
    "NET_TICK_INTERVAL_S": 2.0,  # §1.3
    "NET_CASH_INCOME_INTERVAL_S": 0.5,
    "NET_COLLECTABLES_INTERVAL_S": 0.2,
    "CLOCK_SYNC": (0.05, 0.1, 0.25, 2.0),  # §1.4
    "POWER_INITIAL_ELAPSED_FRACTION": 0.5,  # §9.1
    "POWER_COOLDOWN_MULTIPLIER_IS_READ": False,
    "MINSTD_MULTIPLIER": 48271,  # §7.1
    "MINSTD_MODULUS": 2**31 - 1,
    "LEHMER16807_MULTIPLIER": 16807,
    "LEHMER_TO_UNIT": 4.656613e-10,
    "SIDE_WIDTH": 240, "SIDE_HEIGHT": 320,  # placement.md
    "GRID_COLS": 24, "GRID_ROWS": 16,  # §5.3
    "MODE_FILE_DEFAULT": "Default/Default.mode", "MODE_FILE_DIFFICULTY": "Difficulty/Medium.mode",
    "DEFAULT_MODE": "Assault", "DEFAULT_RULESET": "FreePowerups_BoostsOnly",
}


@pytest.mark.parametrize("name", sorted(ES_CONSTANTS))
def test_es_constant(name):
    assert getattr(constants, name) == ES_CONSTANTS[name]


def test_status_and_type_flag_tables():
    """ES §0 enumerations (bit flags; ascending order is significant)."""
    assert constants.STATUS_FLAGS["Ice"] == 0x1 and constants.STATUS_FLAGS["Camo"] == 0x800
    assert constants.STATUS_FLAGS["BloonSpeedBoost"] == 0x100000
    assert constants.STATUS_FLAGS["RBEDamage"] == 0x80000000
    assert constants.STATUS_FLAGS["HoldBloon"] == 1 << 32 and constants.STATUS_FLAGS["StrongGlueBottom"] == 1 << 38
    assert constants.DAMAGE_TYPE_FLAGS == {"Piercing": 1, "Fire": 2, "Explosive": 4, "Plasma": 8, "Juggernaut": 16,
                                           "MOABMauler": 32, "Ice": 64, "IceViral": 128, "Foam": 256}
    assert constants.COLLISION_TYPES == {"Once": 1, "Continual": 2, "None": 4}
    assert constants.TARGET_MODE_FLAGS["Strong"] == 0x8 and constants.TARGET_MODE_FLAGS["Submerged"] == 0x400
    flags = list(constants.BLOON_TYPE_FLAGS.values())
    assert flags == [1 << i for i in range(15)]


def test_regrow_pause_mask():
    """ES §3.5: the regrow timer pauses under mask 0x25800001."""
    mask = 0
    for s in constants.REGROW_PAUSE_STATUSES:
        mask |= constants.STATUS_FLAGS[s]
    assert mask == 0x25800001


def test_freeplay_constant_tables():
    assert constants.FREEPLAY_TYPE_WEIGHTS == tuple(_oracle.FREEPLAY_WEIGHTS)
    assert constants.FREEPLAY_COUNT_LINEAR == {"Rainbow": (4, 40), "Ceramic": (3, 20), "ZOMG": (0, 1)}
    assert constants.FREEPLAY_INTERVAL["ZOMG"] == (0.8, 0.0)


# ---------------------------------------------------------------------------------------------------------------
# Task registries vs the data (static)
# ---------------------------------------------------------------------------------------------------------------


def _weapon_task_types(raw, folder: str) -> set[str]:
    out: set[str] = set()
    for p in sorted((raw.root / "WeaponDefinitions" / folder).glob("*.weapon")):
        out |= _oracle.task_types(_oracle.load(p))
    return out


PLAYER_WEAPON_FOLDERS = ("BananaFarm", "Bloonchipper", "BombTower", "BoomerangThrower", "CobraMonkey", "DartlingGun",
                         "DartMonkey", "GlueGunner", "HeliPilotAircraft", "IceTower", "AcePlane", "MonkeyApprentice",
                         "MonkeyBuccaneer", "MonkeyEngineer", "MonkeyEngineerSentry", "MonkeyEngineerSentryTier4",
                         "MonkeySub", "MonkeyVillage", "MortarTower", "NinjaMonkey", "SniperMonkey", "SpikeFactory",
                         "SuperMonkey", "TackTower", "PhoenixPlane", "AircraftCarrier", "SupplyDropPlane",
                         "RoadSpikes", "MonkeyFarmer", "RoboFarmer", "ExplodingPineapple")


def test_every_player_tower_task_type_is_registered(raw):
    from bloonsim.engine import tasks

    known = set(tasks.HANDLERS) | set(tasks.COSMETIC_TYPES)
    missing = {}
    for folder in PLAYER_WEAPON_FOLDERS:
        for t in _weapon_task_types(raw, folder) - known:
            missing.setdefault(t, []).append(folder)
    assert missing == {}


def test_boosts_only_power_task_types_are_registered(raw):
    from bloonsim.engine import tasks

    known = set(tasks.HANDLERS) | set(tasks.COSMETIC_TYPES)
    used = (_oracle.task_types(raw("WeaponDefinitions/TowerPower/TowerPower_Boost.weapon"))
            | _oracle.task_types(raw("WeaponDefinitions/BloonPower/BloonPower_Boost.weapon"))
            | _oracle.task_types(raw("WeaponDefinitions/TrackPower_RedHotSpikes/TrackPower_RedHotSpikes.weapon")))
    assert used - known == set()


def test_conformance_report_tool_static(gd):
    """tools/conformance_report.py: no player tower reaches a task type without a handler."""
    import importlib.util

    from ._support import REPO

    spec = importlib.util.spec_from_file_location("conformance_report", REPO / "tools" / "conformance_report.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    rep = mod.static_report(gd, list(mod.PLAYER_TOWERS), False)
    assert {t: r["missing"] for t, r in rep.items() if r["missing"]} == {}
    assert all(r["sequences"] == 21 for r in rep.values())


def test_live_kinds_registered():
    from bloonsim.engine import tasks

    for k in ("projectile", "aoe", "timer", "collectable", "tower_modifier"):
        assert k in tasks.LIVE_PROCESSORS


# ---------------------------------------------------------------------------------------------------------------
# Determinism (ARCHITECTURE §6 rule 1), static part
# ---------------------------------------------------------------------------------------------------------------

FORBIDDEN_MODULES = {"random", "time", "uuid", "datetime", "secrets"}
WALL_CLOCK_ALLOWED = {"match/runner.py", "ui/render.py", "ui/assets.py", "__main__.py",
                      # analysis only reports query latency; results never depend on the clock
                      "analysis/_core.py", "analysis/coverage.py", "analysis/weakness.py", "analysis/eco.py",
                      # the pro yardstick only reports build / score wall time (propos.wall_s); positions, scores
                      # and fidelity never read the clock
                      "trace/propos.py",
                      # the decision layer only measures/reports latency; decisions depend on work budgets, not time
                      # (decision/arena, latency, player, queries, planner: archived or gone by 2026-11-07)
                      "fork/inline.py",
                      # the finders and the fork executor report wall time per think (`wall_s`, pool stats); their
                      # budgets are forks and simulated ticks, and verdicts are identical on any worker count
                      "fork/killfinder.py", "fork/vulnfinder.py", "fork/pool.py",
                      # [pro-lines-eval] `prolines evaluate` prints the batch progress wall time and the report's wall
                      # seconds; the written evaluations are evaluate_lines' (worker-count independent)
                      "loadout/prolines.py",
                      # the decision log measures its own overhead; wall times are volatile fields the replay never
                      # compares (tests/decision/test_declog.py: equal records on 0 / 8 workers and across processes)
                      "live/declog.py",
                      # [C5] the training pool reports match wall time and enforces a run timeout; outcomes never
                      # depend on the clock
                      "match/pool.py",
                      # the batch forker (act-batch) reports forks/s and per-unit wall times; its records are the
                      # finders' verdicts, equal inline and on the pool (tests/fork/test_batch_forks.py)
                      "match/forks.py",
                      # reporting only: the econ think's and the targeting choice's wall_s / wall_ms, the position
                      # builders' build seconds (trace/position.py, trace/positions.py); no result reads them
                      "economy/ledger.py", "loadout/targeting.py", "trace/position.py", "trace/positions.py",
                      # [W10] the root (SPEC 2.9): wall_s reported per decision; the evaluator's wall budget
                      # (Budget.wall_s, 1.5 s live) flags the candidates past it "wall" -- the live loop's one
                      # clock-bound rule; harness / test runs pass budgets the forks never reach (tests/search use a
                      # pool double); search/player.py: the live wrapper's default DeadlineForks clock
                      "search/root.py", "search/evaluate.py", "search/player.py",
                      # [T4] the lab scheduler measures lab latency / rows per second and paces its thread; each row
                      # is a pure function of its base state and jobs (fork/pool.py), the tables hold whatever rows
                      # are current by design (PLAN 2026-11-07 §2.1) and replays re-run the labs from snapshots
                      "lab/scheduler.py",
                      # [T6] the DefenceLab records its measured refresh wall for the docstring / stats only
                      "lab/defence.py",
                      # [T9] the lab runner paces the headless lab budget (--lab-budget-s) and the tables player
                      # records decide / refresh walls in tables/1; the rows decided on are pure functions of the
                      # base state and jobs, the budget only bounds how many are current
                      "decision_core/runner.py", "decision_core/player.py",
                      # the network player reports think / forward wall times (think_s, t_forward); its picks are the
                      # network's argmax or its seeded generator's
                      "decision_core/net_player.py",
                      # react.defend's deadline (a time.perf_counter value) is given live only (PlanPlayer.defend_s);
                      # offline it is None and no clock is read
                      "decision_core/react.py",
                      # [T9] OffenceLab.refresh reports base / enumerate / submit timings in its return value
                      "lab/offence.py"}
# the screen I/O layer (bloonsim/screen) is outside the simulation: it times captures and input on the wall clock
# and seeds numpy RNGs for synthetic test noise; nothing in the simulator imports it
# the evaluation harness (bloonsim/eval) is outside the simulation too: it stamps reports with the date and commit,
# reports wall time, and draws every game's jitter from `numpy.random.SeedSequence([seed, i])` (deterministic given
# the seed); nothing in the simulator or the decision layer imports it
# the memory feed (bloonsim/live) is outside the simulation like screen/: it stamps snapshots and Observations with
# wall-clock times (latency, freshness log) and paces the replay feed in real time; the MatchState it imports and the
# Observation it builds are the engine's own (match.observation.build_observation), never clock-dependent
# the Battles TV auto-recorder (bloonsim/btv) is outside the simulation like live/: it paces clicks and drags on
# the wall clock, times out stalled menus and matches, randomises click spacing, and stamps its session log and
# sidecars with wall-clock times; it reads traces through bloonsim.trace and never imports the simulator
NONDETERMINISM_EXEMPT_DIRS = ("screen/", "eval/", "live/", "btv/", "league/")  # league/: the harness that replaced eval/
# `import random` only through a generator seeded from the match: decision_core/player.py's placement offset is
# random.Random(f"{map_name}/{map_side}/{step}") (a str seed is hashed by SHA-512, not PYTHONHASHSEED)
# decision_core/net_player.py's uniform moves are random.Random(self.seed) (the player's int seed)
SEEDED_RANDOM_ALLOWED = {"decision_core/player.py", "decision_core/net_player.py"}


def _py_files():
    return sorted(p for p in PKG.rglob("*.py") if "__pycache__" not in p.parts)


def test_no_nondeterministic_imports():
    bad = []
    scanned = set()
    for p in _py_files():
        rel = p.relative_to(PKG).as_posix()
        if rel.startswith(NONDETERMINISM_EXEMPT_DIRS):
            continue
        scanned.add(rel)
        tree = ast.parse(p.read_text())
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names = [node.module.split(".")[0]]
            for n in names:
                if n in FORBIDDEN_MODULES and not (n == "time" and rel in WALL_CLOCK_ALLOWED) \
                        and not (n == "random" and rel in SEEDED_RANDOM_ALLOWED):
                    bad.append(f"{rel}: import {n}")
            if isinstance(node, ast.Attribute) and node.attr == "random" and isinstance(node.value, ast.Name) \
                    and node.value.id in ("np", "numpy"):
                bad.append(f"{rel}: numpy.random")
    assert bad == []
    # the behaviour code (act-behaviour: the learnable parameter vector and its numpy score functions) is under the
    # rule like the rest of the decision layer, not exempt and not wall-clock allowed
    # (``behaviour/spec.py``: ``decision/behaviour.py`` until 2026-11-07)
    assert "behaviour/spec.py" in scanned and "behaviour/spec.py" not in WALL_CLOCK_ALLOWED


def _calls_name(node: ast.AST, names: tuple[str, ...]) -> bool:
    return any((isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in names)
               or (isinstance(n, ast.Name) and n.id in names and isinstance(n.ctx, ast.Load))
               for n in ast.walk(node))


def test_no_builtin_hash_or_id_ordering():
    """``hash()`` (salted per process for str) is banned outright. ``id()`` is allowed as an identity-cache key
    but never as an ordering: not inside a ``sorted``/``.sort``/``min``/``max`` key or argument."""
    bad = []
    for p in _py_files():
        tree = ast.parse(p.read_text())
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Name) and node.func.id == "hash":
                bad.append(f"{p.relative_to(PKG)}:{node.lineno}: hash()")
            fname = node.func.id if isinstance(node.func, ast.Name) else (
                node.func.attr if isinstance(node.func, ast.Attribute) else "")
            if fname in ("sorted", "sort", "min", "max", "heappush", "insort"):
                parts = list(node.args) + [k.value for k in node.keywords]
                if any(_calls_name(a, ("id", "hash")) for a in parts):
                    bad.append(f"{p.relative_to(PKG)}:{node.lineno}: {fname}() ordered by id/hash")
    assert bad == []


#: the loaders of the hand-built OPPONENT scripts (``bloonsim/players/opponents``)
OPPONENT_SCRIPT_LOADERS = ("strategy_line", "load_strategy", "opponent_script", "eco_greedy_line",
                           "available_strategies")
#: the bot-side modules allowed to call one, and why (owner 2026-11-05, spec §5 (f); B1); ``decision/arena.py`` and
#: ``decision/planner.py`` were readers until they were archived (archive/eval_harness, 2026-11-07)
OPPONENT_SCRIPT_READERS = {
    "loadout/lines.py": "defines strategy_line / eco_greedy_line; line_player_factory builds an opponent LinePlayer",
}
#: the bot-side packages the rule scans
BOT_SIDE_DIRS = ("behaviour/", "live/", "trace/", "opponent/", "fork/", "rush/", "loadout/", "economy/", "search/",
                 "lab/")


def test_the_bot_never_reads_a_hand_built_strategy():
    """[B1 2026-11-05] "only the newest strategy should ever work": no bot-side module (``BOT_SIDE_DIRS``) calls an
    opponent-script loader except the listed opponent-side readers; the scripts live in ``players/opponents``
    (``eval/opponents`` until 2026-11-07); the decision player's base is ``none`` (``loadout/bot_base.json``: no
    build, no rush)."""
    from bloonsim.behaviour.config import SearchConfig
    from bloonsim.loadout.lines import BOT_BASE, bot_config

    bad = []
    for p in _py_files():
        rel = p.relative_to(PKG).as_posix()
        # the bot side: the former decision/ package, dissolved 2026-11-07 into the packages below
        if not rel.startswith(BOT_SIDE_DIRS) or rel in OPPONENT_SCRIPT_READERS:
            continue
        for node in ast.walk(ast.parse(p.read_text())):
            if isinstance(node, ast.Call):
                f = node.func
                name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
                if name in OPPONENT_SCRIPT_LOADERS:
                    bad.append(f"{rel}:{node.lineno}: {name}()")
    assert bad == []
    assert not (PKG / "players" / "strategies").exists() and (PKG / "players" / "opponents" / "meta.json").is_file()
    assert SearchConfig().base == BOT_BASE and not bot_config().build and not bot_config().all_rushes()
