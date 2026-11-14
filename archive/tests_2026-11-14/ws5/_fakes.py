"""Fixtures for WS5 tests while WS1/WS2/WS3/WS4 are not merged.

* :func:`make_gd` builds a real ``GameData`` object filled with a small, hand-written subset of the data. The values
  are the ones WORK_BREAKDOWN §2 lists for the acceptance tests (rules, sends, powers, DartMonkey).
* ``FAKE_PHASES`` replaces the not-yet-implemented phases with tiny stand-ins (dotted strings, so they pickle into
  worker processes):
  * ``fake_round_start_timers``: round r starts on tick ``ROUND1_TICK + (r-1) * ROUND_PERIOD`` on both fields;
  * ``fake_spawning``: the head of each field's sent queue spawns one bloon every ``Interval`` (first after one
    interval) and each spawned bloon "leaks" at once (``lose_lives`` 1), so sends change the state;
  * BLOONS / TOWERS / ROUND_END_CHECK: no-ops.
* :func:`fake_enqueue_sent_wave` stands in for ``engine.spawning.enqueue_sent_wave`` (WS2); :func:`install` patches
  it in (worker processes use it as the ``setup`` hook).
These stand-ins are not engine models; they only give the WS5 machinery something deterministic to move.
"""

from __future__ import annotations

from pathlib import Path

from bloonsim.data.bloons import BloonDef
from bloonsim.data.gamedata import GameData
from bloonsim.data.powers import PowerDef
from bloonsim.data.rules import RulesInfo
from bloonsim.data.sends import BloonSetDef
from bloonsim.data.towers import TowerDef
from bloonsim.engine.phases import Phase
from bloonsim.f32 import f32

ROUND1_TICK = 360
ROUND_PERIOD = 600

FORCED = ("TowerPower_Boost", "BloonPower_Boost", "TrackPower_RedHotSpikes")

# name, bloon, quantity, interval, cost, income change, file unlock round (research/bloon_sends.md Table 1)
SENDS = (
    ("RedGroup1", "Red", 8, 0.1, 25, 1, 0),
    ("BlueSpaced1", "Blue", 6, 0.33, 25, 1, 0),
    ("BlueGroup1", "Blue", 6, 0.1, 42, 1.7, 2),
    ("CeramicGroup1", "Ceramic", 1, 0.2, 450, -5, 16),
    ("MOABGroup1", "MOAB", 1, 0.5, 1500, -56, 18),
    ("ZOMGGroup1", "ZOMG", 1, 1, 10000, -450, 22),
)

BLOONS = ("Red", "Blue", "Green", "Yellow", "Pink", "Black", "White", "Lead", "Zebra", "Rainbow", "Ceramic", "MOAB",
          "BFB", "ZOMG")
RBE = {"Red": 1, "Blue": 2, "Green": 3, "Yellow": 4, "Pink": 5, "Black": 11, "White": 11, "Lead": 23, "Zebra": 23,
       "Rainbow": 47, "Ceramic": 104, "MOAB": 616, "BFB": 3164, "ZOMG": 16656}


def make_rules(**over) -> RulesInfo:  # noqa: ANN003
    kw = dict(start_cash=650.0, start_lives=150, give_cash_amount=250.0, give_cash_timer=6.0,
              give_cash_amount_modifier=1.0, min_give_cash_amount=0.0, max_give_cash_amount=-1.0,
              bloon_spawn_income_mul=1.0, monkey_town_income_multiplier=0.2, price_modifier=1.0,
              sell_price_modifier=0.8, initial_round_delay=6.0, pause_between_rounds=True, target_round=43,
              bloon_spawn_time_mul=0.666666, speed_modifier=0.05, can_send_bloons=True,
              bloon_unlock_round_offset=2, bloon_unlock_round_multiplier=1.0, camo_unlock_round=12,
              regen_unlock_round=8, camo_cost_mod=2.2, regen_cost_mod=1.8, power_energy_cost=0.0,
              power_global_cooldown=0.0, maximum_powers=3, forced_powers=FORCED, banned_powers=(),
              selectable_tower_count=3, can_roll_lottery=True, mode="Assault", ruleset="FreePowerups_BoostsOnly")
    kw.update(over)
    return RulesInfo(**kw)


def _tower(name: str, base: float) -> TowerDef:
    combos = frozenset((a, b) for a in range(5) for b in range(5) if min(a, b) <= 2)
    return TowerDef(
        type_name=name, base_cost=base, can_be_placed_on_land=True, can_be_placed_in_water=False,
        can_be_placed_on_path=False, can_be_placed_anywhere=False, can_be_overlapped=False,
        use_radius_placement=True, placement_radius=8.0, placement_w=0.0, placement_h=0.0, can_target_camo=False,
        targeting_mode="First", available_target_modes=(), default_weapons=(f"{name}.weapon",),
        active_weapon_slots=(True,), fires_weapons_in_sequence=False, firing_sequence=(),
        placement_firing_sequence=(), aircraft_list=(), duration=None,
        upgrade_names=(("a1", "a2", "a3", "a4"), ("b1", "b2", "b3", "b4")),
        upgrade_prices=((90.0, 160.0, 500.0, 1900.0), (140.0, 170.0, 475.0, 8000.0)), legal_combos=combos,
        sprite_upgrade_definition=None)


def make_gd(fingerprint: str = "fake-ws5", **rule_over) -> GameData:  # noqa: ANN003
    bloons = {n: BloonDef(name=n, initial_health=1.0, rbe=RBE[n], children=(), base_speed=35.0,
                          speed_multiplier=1.0, radius=10.0, hit_addon=0.0, damage_immunity=frozenset(),
                          status_immunity=frozenset(), is_moab_class=n in ("MOAB", "BFB", "ZOMG"),
                          can_go_underground=n not in ("MOAB", "BFB", "ZOMG"), rotate_to_path_direction=None,
                          draw_layer=None, scale=None) for n in BLOONS}
    sends = tuple(BloonSetDef(name=n, menu_index=i, bloon=b, quantity=q, interval=iv, cost=float(c),
                              income_change=float(e), unlock_round_file=u)
                  for i, (n, b, q, iv, c, e, u) in enumerate(SENDS))
    powers = {
        "TowerPower_Boost": PowerDef("TowerPower_Boost", "Tower", 3, 30.0, 15.0, "InstantUse", "Self", None, None,
                                     True, None, None),
        "BloonPower_Boost": PowerDef("BloonPower_Boost", "Bloon", 3, 30.0, 10.0, "InstantUse", "Opponent", None,
                                     None, True, None, None),
        "TrackPower_RedHotSpikes": PowerDef("TrackPower_RedHotSpikes", "Track", 3, 0.0, 0.0, "Tower", "Self",
                                            None, None, True, None, None),
    }
    towers = {n: _tower(n, b) for n, b in (("DartMonkey", 200.0), ("TackTower", 360.0), ("BombTower", 650.0),
                                           ("MonkeyVillage", 1000.0))}
    return GameData(root=Path("."), fingerprint=fingerprint, rules=make_rules(**rule_over), bloons=bloons,
                    bloon_order=BLOONS, sends=sends, rounds=(), towers=towers, upgrades={}, weapons={},
                    powers=powers, map_list=(("park", "Park", False), ("shipwreck", "Shipwreck", True)))


# ---- fake phases ----

def noop(ms, gd, ctx) -> None:  # noqa: ANN001
    return None


def fake_round_start_timers(ms, gd, ctx) -> None:  # noqa: ANN001
    t = ctx.tick - ROUND1_TICK
    if t >= 0 and t % ROUND_PERIOD == 0:
        r = t // ROUND_PERIOD + 1
        ms.round.current = r
        ms.round.round_started_at = ms.time
        for side in ms.sides:
            side.round.round = r
            side.round.active = True


def fake_enqueue_sent_wave(side, gd, ctx, bloonset, *, camo, regrow, sender) -> bool:  # noqa: ANN001
    from bloonsim.constants import SEND_QUEUE_SIZE
    from bloonsim.engine.spawning import WaveRuntime

    if len(side.spawner.send_queue) >= SEND_QUEUE_SIZE:
        return False
    d = next(s for s in gd.sends if s.name == bloonset)
    side.spawner.send_queue.append(WaveRuntime(bloon=d.bloon, remaining_count=d.quantity, interval=f32(d.interval),
                                               timer=0.0, camo=camo, regrow=regrow, sent=True,
                                               bloonset=bloonset, sender=sender))
    return True


def fake_spawning(ms, gd, ctx) -> None:  # noqa: ANN001
    from bloonsim.match.economy import lose_lives

    side = ms.sides[ctx.slot]
    q = side.spawner.send_queue
    if not q:
        return
    w = q[0]
    w.timer = f32(w.timer + ctx.dt)
    if w.timer >= w.interval:
        w.timer = f32(w.timer - w.interval)
        w.remaining_count -= 1
        lose_lives(ms, ctx, ctx.slot, 1)
        if w.finished:
            q.pop(0)


FAKE_PHASES = {
    Phase.ROUND_START_TIMERS: "ws5._fakes:fake_round_start_timers",
    Phase.BLOONS: "ws5._fakes:noop",
    Phase.TOWERS: "ws5._fakes:noop",
    Phase.ROUND_SPAWNING: "ws5._fakes:fake_spawning",
    Phase.ROUND_END_CHECK: "ws5._fakes:noop",
}

#: Match options using the fakes (tolerate_unimplemented off: any other NotImplementedError is a test failure).
MATCH_OPTIONS = {"phase_overrides": FAKE_PHASES, "tolerate_unimplemented": False}

#: Same, but rounds never start by themselves (tests set the round with ``conftest.set_round``).
STATIC_ROUNDS = {"phase_overrides": {**FAKE_PHASES, Phase.ROUND_START_TIMERS: "ws5._fakes:noop"},
                 "tolerate_unimplemented": False}


# ---- fake WS3 tower seams (no weapons: towers are inert) ----

def fake_create_tower(side, gd, ctx, type_name, x, y, *, owner, price_paid, kind="tower", parent_id=None):  # noqa
    from bloonsim.engine.towers import TowerState

    t = TowerState(id=ctx.new_id(), type_name=type_name, x=x, y=y, owner=owner, total_spent=price_paid, kind=kind,
                   placed_tick=ctx.tick, targeting="First", parent_id=parent_id)
    side.towers[t.id] = t
    return t


def fake_apply_upgrade(side, gd, ctx, tower, path, price_paid) -> None:  # noqa: ANN001
    tower.upgrade_seq = tower.upgrade_seq + (path,)
    tower.total_spent += price_paid


def fake_remove_tower(side, ctx, tower_id):  # noqa: ANN001, ANN201
    return side.towers.pop(tower_id)


def fake_sell_value(tower, gd, round_index) -> int:  # noqa: ANN001
    return int(tower.total_spent * gd.rules.sell_price_modifier)


def fake_can_place(side, gd, map_name, type_name, x, y):  # noqa: ANN001, ANN201
    from bloonsim.engine.placement import PlacementCheck

    ok = not any(abs(t.x - x) < 16 and abs(t.y - y) < 16 for t in side.towers.values())
    return PlacementCheck(ok=ok, reason="" if ok else "overlap")


TOWER_FAKES = (("create_tower", fake_create_tower), ("apply_upgrade", fake_apply_upgrade),
               ("remove_tower", fake_remove_tower), ("sell_value", fake_sell_value))


def install() -> None:
    """Worker ``setup`` hook: patch the WS2 seam used by network delivery."""
    from bloonsim.engine import spawning

    spawning.enqueue_sent_wave = fake_enqueue_sent_wave
