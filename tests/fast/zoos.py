"""Named scenarios ("zoos") for engine-vs-engine diffs: ``tools/diff_engines.py --zoo NAME`` and tests.  [C2/C6]

A zoo is a scenario state built with ``match.scenario`` (towers along the first route of each field, natural round
``round`` plus a full send queue on both fields, lives 10**6) and the actions submitted at its first tick (Bloon
Boost for ``boost`` zoos). Names:

* ``idle`` / ``idle_boost``: no towers (the stage 1 native path: bloons, spawning, rounds, cash, sends);
* ``stage2a_park`` / ``stage2a_rift`` / ``stage2a_hydro`` / ``stage2a_mine``: the stage 2a native zoos (as in
  ``tests/fast/test_full_tick.py``);
* ``meta``: the meta strategy's loadout towers;
* ``groupN``: the tower zoo groups of ``test_core_diff.py`` (every loadout tower, three per group);
* ``tower:<TypeName>``: four copies of one tower type (two per upgrade path), loadout filled with other towers;
* package 4 (modifiers): ``village`` / ``village_mix`` (Village auras over native towers), ``village_cta`` (Call To
  Arms used), ``tower_boost`` / ``village_boost`` (Tower Boost used on both fields), ``bucc_aura`` (Buccaneer x/2
  x/3 Crow's Nest), ``dart_fanclub`` (Super Monkey Fan Club used).
* package 7 (sub-towers): ``ninja`` / ``ninja_mix`` with the ``begin_shadow`` prelude (every inactive ability slot,
  the Ninja's Shadow Double, wound up in the state: no Python tick; its first TOWERS phase builds the shadows).
* C8-1: ``temple_crosspath`` (``layout="cluster"`` + ``upgrades``): the Temple sacrifice by UpgradeTower, then the
  crosspath upgrades of the Temple whose sacrifice removed weapon slots.
* sim-cobra: ``cobra`` (``layout="cluster"``, prelude ``no_sends`` = no queued sends, ``abilities``): the Cobra's
  BloonAdjustment / BoostReducer / PlayerDamage / TransferGame.
* C8-5: ``heli_chinook`` (preludes ``chinook`` = the aircraft's Support Chinook begun in the start state and
  ``chinook_lives@a/b`` = a planted runtime disabled-task set, ``collects``, ``rebuys``, ``upgrades``): the Heli x/4
  crates and ChangeSubtaskEnabled.
* sim-chinook-ability: ``chinook_ability`` (prelude ``chinook_cooldown@a/b:S`` = the aircraft's Chinook planted S s into
  its cooldown; ``abilities`` naming the parent Heli / Ace; a ``rebuys`` entry's fifth part = a UseAbility on the
  re-bought tower): aircraft abilities used through the action.

A tower entry ``Type@a/b`` places that crosspath (``a`` tiers on path 1, ``b`` on path 2, the higher path bought
first) instead of the ``tiers`` combo. A zoo's ``prelude`` runs one tick on the Python engine before the zoo starts
(the actions the C++ engine does not apply natively): ``tower_boost`` = ActivatePower(TowerPower_Boost) for both
players, ``abilities`` = UseAbility on every tower with an ability. ``--tiers`` / ``--round`` / ``--map`` override a
zoo's values.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from bloonsim.match.config import Loadout, MatchConfig

BLOON_BOOST = "BloonPower_Boost"
SENDS = ("CeramicGroup1", "RainbowGroup1", "MOABSpaced1", "ZebraGroup1", "LeadGroup1")
_FILLERS = ("DartMonkey", "TackTower", "SuperMonkey", "BombTower")


@dataclass(frozen=True)
class Zoo:
    towers: tuple[str, ...]  # placed tower types (each placed twice per field, two upgrade paths)
    tiers: int = 2
    round: int = 25
    map: str = "park"
    boost: bool = False
    loadout: tuple[str, ...] | None = None  # None = ``towers`` (three distinct types)
    ticks: int = 600  # default length of a diff run
    prelude: tuple[str, ...] = ()  # "tower_boost" / "abilities": one Python tick before the zoo starts
    # [package 8] "Power@offset[@frac]": ActivatePower by both players at the zoo's tick + offset (natively applied);
    # the powers' trackers are added and ready; a placed (PlacementMode Tower) power drops at the point ``frac``
    # (default 0.3) along the field's first route
    powers: tuple[str, ...] = ()
    # [package 8] "Bloonset@offset[@flags]": SendBloons by both players at the zoo's tick + offset (flags: "c" camo,
    # "r" regrow); ``cash`` is each player's start cash
    sends: tuple[str, ...] = ()
    cash: float = 0.0
    # [C8-1] "route" = each entry placed twice per field along the first route (the default); "cluster" = each entry
    # placed once per field, the first at 35 % of the first route (+30 px x) and the others at fixed offsets around it
    # (the Temple victims of tests/fast/test_tasks_native.py _temple_state)
    layout: str = "route"
    # [C8-1] "Type@offset@path": UpgradeTower(path) by both players, at the zoo's tick + offset, of every tower of that
    # type on their field (ids read from the zoo's start state)
    upgrades: tuple[str, ...] = ()
    # [sim-cobra] "Type@offset": UseAbility by both players, at the zoo's tick + offset, of every tower of that type on
    # their field that has an ability slot (an ability that starts on cooldown cannot be begun in the start state)
    abilities: tuple[str, ...] = ()
    # [C8-5] each player's start lives (the default keeps every zoo far from a loss; the Chinook zoo uses 1,000 so the
    # lives crates' 50-75 show in the lives and the sends' leaks do not end the match)
    lives: int = 10**6
    # [C8-5] "offset[@player]": CollectAt clicks by that player (default both) at the zoo's tick + offset on a grid
    # covering the whole field (every pickup of the player within the 50 px click radius of some point is collected)
    collects: tuple[str, ...] = ()
    # [C8-5] "Type@a/b@offset@player": SellTower at the zoo's tick + offset of that player's towers of that crosspath
    # (ids from the start state); "rebuys" entries also place the same type at the same spots 2 ticks later and buy the
    # crosspath back one tier per tick (the new ids come from a Python run of the zoo up to the placement:
    # :func:`rebuy_actions`)
    sells: tuple[str, ...] = ()
    rebuys: tuple[str, ...] = ()


TOWER_BOOST = "TowerPower_Boost"
_MODS_LOADOUT = ("MonkeyVillage", "DartMonkey", "TackTower")
#: [C8-1] the ``cluster`` layout's offsets of the second and later entries from the first (px)
_CLUSTER_OFFS = ((24.0, 0.0), (-24.0, 0.0), (0.0, 26.0), (0.0, -26.0), (18.0, 18.0), (-18.0, -18.0))

FIXED: dict[str, Zoo] = {
    "idle": Zoo((), loadout=("DartMonkey", "TackTower", "BombTower"), round=28, ticks=3000),
    "idle_boost": Zoo((), loadout=("DartMonkey", "TackTower", "BombTower"), round=28, boost=True, ticks=3000),
    "stage2a_park": Zoo(("DartMonkey", "TackTower", "SuperMonkey"), 2, 25, "park"),
    "stage2a_rift": Zoo(("DartlingGun", "MonkeyBuccaneer", "DartMonkey"), 2, 20, "the_rift"),
    "stage2a_hydro": Zoo(("DartMonkey", "TackTower", "SuperMonkey"), 3, 32, "hydro_dam"),
    "stage2a_mine": Zoo(("TackTower", "SuperMonkey", "DartlingGun"), 3, 28, "mine"),
    # package 4 (fs_modifiers.cpp)
    "village": Zoo(("MonkeyVillage", "DartMonkey", "TackTower"), 2, 25, "park"),
    "village_mix": Zoo(("MonkeyVillage@2/2", "DartMonkey", "SuperMonkey", "MonkeyVillage@0/3", "DartMonkey@0/2"), 3,
                       28, "mine", loadout=("MonkeyVillage", "DartMonkey", "SuperMonkey")),
    "village_cta": Zoo(("MonkeyVillage@2/4", "DartMonkey", "TackTower"), 2, 25, "park", prelude=("abilities",)),
    "tower_boost": Zoo(("DartMonkey", "TackTower", "SuperMonkey"), 2, 25, "park", prelude=("tower_boost",)),
    "village_boost": Zoo(("MonkeyVillage@2/2", "DartMonkey", "TackTower"), 2, 26, "interchange",
                         prelude=("tower_boost",), loadout=_MODS_LOADOUT),
    # Buccaneer x/2+ (Crow's Nest: a TowerModifier slot whose root task is in DisabledTasks, so it compiles and never
    # fires) next to Villages
    "bucc_aura": Zoo(("MonkeyBuccaneer@2/2", "MonkeyBuccaneer@0/3", "MonkeyVillage@2/2", "MonkeyBuccaneer@1/2"), 3,
                     26, "park", loadout=("MonkeyBuccaneer", "MonkeyVillage", "DartMonkey")),
    "dart_fanclub": Zoo(("DartMonkey@2/4", "DartMonkey@4/2", "TackTower"), 2, 25, "park", prelude=("abilities",),
                        loadout=("DartMonkey", "TackTower", "SuperMonkey")),
    # Villages over Banana Farms and Monkey Farmers (package 5): RandomFire snapshots, the farmer's CollectCollectables
    # range through Mod.TargetRange on its snapshot
    "village_farm": Zoo(("MonkeyVillage@2/2", "BananaFarm@2/2", "MonkeyFarmer", "MonkeyVillage@1/2"), 2, 24, "park",
                        loadout=("MonkeyVillage", "BananaFarm", "MonkeyFarmer")),
    # the abilities only begin (WINDUP) in the start state: the TowerModifier tasks fire in the zoo's first tick, on
    # each engine (the native fire-time handler)
    "ability_fire": Zoo(("DartMonkey@2/4", "MonkeyVillage@2/4", "TackTower"), 2, 27, "mine",
                        prelude=("begin_abilities",)),
    # package 2 (non-Forward movements, fs_projectiles.cpp): MOAB Takedown harpoons (Harpoon task, ReturnToSender
    # without StartOnTarget, CHarpoon::OnCutOffEnd) begun in the start state; Glaive ricochets (GoToTarget) next to
    # MotionCurve boomerangs; Subs (Target homing, the bloon events) and Bloonchipper grabs (ReturnToSender + the store)
    "bucc_harpoon": Zoo(("MonkeyBuccaneer@2/4", "MonkeyBuccaneer@0/4", "DartMonkey"), 2, 30, "park",
                        prelude=("begin_abilities",), loadout=("MonkeyBuccaneer", "DartMonkey", "TackTower")),
    "boomer_glaive": Zoo(("BoomerangThrower@3/2", "BoomerangThrower@3/0", "BoomerangThrower@1/3"), 2, 26, "mine",
                         loadout=("BoomerangThrower", "DartMonkey", "TackTower")),
    "sub_chipper": Zoo(("MonkeySub@2/2", "Bloonchipper@3/2", "MonkeySub@0/3", "Bloonchipper@4/2"), 2, 27,
                       "interchange", loadout=("MonkeySub", "Bloonchipper", "DartMonkey")),
    # package 6 (fs_aircraft.cpp): Monkey Ace FollowPath planes (figure-8 / circle paths; 4/0 Spectre fires in
    # sequence), Heli Pilot list aircraft in FollowPlayer (fixed movement target), Villages over aircraft
    "ace": Zoo(("MonkeyAce", "MonkeyAce@2/0", "MonkeyAce@1/0", "MonkeyAce@4/0"), 0, 25, "park",
               loadout=("MonkeyAce", "DartMonkey", "TackTower")),
    "heli": Zoo(("HeliPilot", "HeliPilot@2/0", "HeliPilot@3/2", "HeliPilot@1/3"), 0, 25, "park",
                loadout=("HeliPilot", "DartMonkey", "TackTower")),
    "ace_paths": Zoo(("MonkeyAce", "MonkeyAce@2/0", "MonkeyAce@1/0", "MonkeyAce@4/0"), 0, 25, "park",
                     loadout=("MonkeyAce", "DartMonkey", "TackTower"), prelude=("warm:90", "ace_path")),
    "heli_cursor": Zoo(("HeliPilot", "HeliPilot@2/0", "HeliPilot@3/2", "HeliPilot@1/3"), 0, 25, "park",
                       loadout=("HeliPilot", "DartMonkey", "TackTower"), prelude=("cursor",)),
    "heli_pursuit": Zoo(("HeliPilot@2/0", "HeliPilot@2/1", "HeliPilot@3/2", "HeliPilot@0/2"), 0, 25, "park",
                        loadout=("HeliPilot", "DartMonkey", "TackTower"), prelude=("pursuit",)),
    "heli_lock": Zoo(("HeliPilot", "HeliPilot@2/0", "HeliPilot@3/2", "HeliPilot@1/3"), 0, 25, "park",
                     loadout=("HeliPilot", "DartMonkey", "TackTower"), prelude=("lock",)),
    "heli_patrol": Zoo(("HeliPilot", "HeliPilot@2/0", "HeliPilot@3/2", "HeliPilot@1/3"), 0, 25, "park",
                       loadout=("HeliPilot", "DartMonkey", "TackTower"), prelude=("patrol",)),
    "air_village": Zoo(("MonkeyAce@2/0", "HeliPilot@2/1", "MonkeyVillage@2/2", "HeliPilot@0/2"), 0, 26, "mine",
                       loadout=("MonkeyAce", "HeliPilot", "MonkeyVillage")),
    # package 2 x 6: aircraft Target projectiles (Ace 3/0 Neva-Miss darts, Heli 4/x Apache missiles)
    "air_target": Zoo(("MonkeyAce@3/0", "HeliPilot@4/0", "MonkeyAce@3/0", "HeliPilot@4/2"), 0, 27, "park",
                      loadout=("MonkeyAce", "HeliPilot", "DartMonkey")),
    # package 8 (fs_powers.cpp): powers activated inside the run (ready trackers, both players); the meta loadout's
    # Tower Boost + Red Hot Spikes (a second boost before the cooldown is rejected, the third after it is accepted)
    "power_meta": Zoo(("DartMonkey", "TackTower", "SuperMonkey"), 2, 25, "park", ticks=2400,
                      powers=("TowerPower_Boost@0", "TrackPower_RedHotSpikes@3@0.25", "TrackPower_RedHotSpikes@60@0.45",
                              "TowerPower_Boost@600", "TrackPower_RedHotSpikes@900@0.6", "TowerPower_Boost@1810")),
    "power_tower": Zoo(("MonkeyVillage@2/2", "DartMonkey", "TackTower"), 2, 26, "mine", ticks=1800,
                       loadout=_MODS_LOADOUT,
                       powers=("TowerPower_ImprovedBoost@0", "TowerPower_IntenseBoost@30", "TowerPower_LongBoost@60",
                               "TowerPower_Empowered@90", "TowerPower_PopBoost@120", "TowerPower_RangeBoost@150")),
    "power_track": Zoo(("DartMonkey", "TackTower", "SuperMonkey"), 2, 27, "park", ticks=1800,
                       powers=("TrackPower_BetterBundles@0@0.2", "TrackPower_EvenBetterBundles@20@0.3",
                               "TrackPower_BestBundles@40@0.4", "TrackPower_MonkeyGlue@60@0.5",
                               "TrackPower_LotsOfGlue@80@0.6", "TrackPower_MonkeyAcid@100@0.7")),
    # Tower Mega Boost (B-145): the seeded free upgrade pass over every tower (a 3/x Super Monkey skipped before the
    # draw, 4/x and 3/2 towers on their fixed path, x/3 at the cap), twice
    "power_mega": Zoo(("DartMonkey@2/2", "SuperMonkey@3/0", "DartMonkey@0/3", "DartMonkey@1/0", "SuperMonkey@2/1",
                       "TackTower@3/2"), 2, 26, "park", ticks=2400,
                      powers=("TowerPower_MegaBoost@0", "TowerPower_MegaBoost@1850")),
    # [B-147] InstantUse track powers (the power tower at powers_track.instant_use_position: Glue Storm's AoE over
    # time, Spike Storm's 200 RandomFire spikes at the PlacementPosition corner) and the placed Exploding Mega
    # Pineapples (TimerFire > AoE); [B-144] Bloon Snipe (GetStrongestBloon, the Effect sub-tasks, HoldBloon)
    "power_instant": Zoo(("DartMonkey", "TackTower", "SuperMonkey"), 2, 28, "park", ticks=2400, cash=50000.0,
                         powers=("TrackPower_GlueStorm@0", "TrackPower_SpikeStorm@30",
                                 "TrackPower_ExplodingMegaPineapples@60@0.35", "TowerPower_Snipe@90",
                                 "TrackPower_ExplodingMegaPineapples@200@0.5", "TowerPower_Snipe@700",
                                 "TrackPower_GlueStorm@1300", "TowerPower_Snipe@1310"),
                         sends=("MOABSpaced1@80", "CeramicGroup1@85@cr", "MOABSpaced1@690")),
    # [B-147] the live track tasks: Lightning Bolts (FireOverTime > ChainTasks, placed), Juggerlanche (ScreenWipe:
    # the shuffled offsets, one juggernaut per tick), Shield (CreateAtPathPoint: an RBEProjectile at each exit)
    "power_live": Zoo(("DartMonkey", "TackTower", "SuperMonkey"), 2, 28, "mine", ticks=2400, cash=50000.0,
                      powers=("TrackPower_LightningBolts@0@0.3", "TrackPower_Juggerlanche@30", "TrackPower_Shield@60",
                              "TrackPower_LightningBolts@300@0.6", "TrackPower_Juggerlanche@600",
                              "TrackPower_LightningBolts@1200@0.45"),
                      sends=("MOABSpaced1@40", "CeramicGroup1@45@cr", "ZebraGroup1@500@r")),
    # sabotage: "sabotage_power" messages, the tasks on the victim's field, profile tasks (cash multipliers, UI locks)
    "power_sabotage": Zoo(("MonkeyVillage@2/2", "DartMonkey", "TackTower"), 2, 26, "park", ticks=1800,
                          loadout=_MODS_LOADOUT,
                          powers=("SabotagePower_Slow@0", "SabotagePower_TeamTowerStun@30",
                                  "SabotagePower_PriceGouge@60", "SabotagePower_EcoNerf@90",
                                  "SabotagePower_SellFreeze@120", "SabotagePower_DeactivatedAbilities@150",
                                  "SabotagePower_EcoChoke@180")),
    "power_sabotage2": Zoo(("DartMonkey", "TackTower", "SuperMonkey"), 2, 27, "mine", ticks=1800,
                           powers=("SabotagePower_ExtraSlow@0", "SabotagePower_LongSlow@30",
                                   "SabotagePower_TowerBlindness@60", "SabotagePower_Cripple@90",
                                   "SabotagePower_PowerLock@120")),
    # broadcast statuses (TargetAll now, ApplyOnSpawn for the duration: MOABs from the send queue, camo children)
    "power_status": Zoo(("DartMonkey", "TackTower", "SuperMonkey"), 2, 28, "park", ticks=2400,
                        powers=("TowerPower_BigBloonBeatdown@0", "TowerPower_CamoShred@30",
                                "TowerPower_DamageBoost@60")),
    "power_status2": Zoo(("DartMonkey", "TackTower", "SuperMonkey"), 2, 30, "mine", ticks=2400,
                         powers=("TowerPower_BigBloonBuster@0", "TowerPower_BigBloonSlow@30")),
    # economy: income / cash changes, Eco Amplifier, Rubber to Gold pops, round-duration farm modifiers, burst fire
    "power_eco": Zoo(("BananaFarm@2/2", "BananaFarm", "DartMonkey"), 2, 26, "park", ticks=2400,
                     loadout=("BananaFarm", "DartMonkey", "TackTower"),
                     powers=("EconomyPower_EcoBoost@0", "EconomyPower_BetterSoil@30", "EconomyPower_CashInjection@60",
                             "EconomyPower_GeneticallyEnhancedCrops@90", "EconomyPower_EcoAmplifier@120",
                             "EconomyPower_RubberToGold@150", "EconomyPower_CopyEco@180")),
    # Salted Wounds (leaks on weak fields, "power_effect" / "opponent_bloon_leaks"), Budget Bloons, Dual / Fertile
    "power_eco2": Zoo(("BananaFarm", "DartMonkey", "TackTower"), 1, 30, "mine", ticks=2400,
                      loadout=("BananaFarm", "DartMonkey", "TackTower"),
                      powers=("EconomyPower_SaltedWounds@0", "EconomyPower_BudgetBloons@30",
                              "EconomyPower_DualEcoBoost@60", "EconomyPower_FertileSoil@90",
                              "EconomyPower_ImprovedEcoBoost@120", "EconomyPower_SuperEcoBoost@150")),
    # Bloon powers (fs_powers.cpp pw_apply_at_spawn): filters, persists, rank-ups (Upgrade Bloons up to Rainbow, Mega
    # Boost on natural and sent bloons: Ceramics into sent MOABs halved before round 30), health multipliers, the
    # first speed status, the MOAB trail status, interval modifiers on queued waves (Jam Packed / Crowded Bloons),
    # Camo Regrow Efficiency on the caster's own field; sends (regrow: an upgraded bloon's empty regrow history)
    "power_bloon": Zoo(("DartMonkey", "TackTower", "SuperMonkey"), 2, 26, "park", ticks=2400, cash=50000.0,
                       powers=("BloonPower_UpgradeBloons@0", "BloonPower_MegaBoost@40", "BloonPower_MoabBoost@80",
                               "BloonPower_BeefyMoabs@120", "BloonPower_JamPacked@160", "BloonPower_QuickShot@200",
                               "BloonPower_CamoRegrowEfficiency@240", "BloonPower_TurboMoabs@280",
                               "BloonPower_EmpoweredMoabs@320", "BloonPower_CrowdedBloons@360",
                               "BloonPower_Boost@400", "BloonPower_MegaBoost@1000", "BloonPower_UpgradeBloons@1250",
                               "BloonPower_JamPacked@1290", "BloonPower_CrowdedBloons@1330",
                               "BloonPower_CamoRegrowEfficiency@1370", "BloonPower_MegaBoost@1850"),
                       sends=("ZebraGroup1@50@r", "CeramicGroup1@100@r", "MOABSpaced1@500", "LeadGroup1@560@cr",
                              "CeramicGroup1@620@cr", "RainbowGroup1@700@r", "MOABSpaced1@1010", "CeramicGroup1@1260@r",
                              "ZebraGroup1@1300@cr", "LeadGroup1@1420@r", "CeramicGroup1@1860@r", "MOABSpaced1@1900")),
    "power_bloon2": Zoo(("DartMonkey", "TackTower", "SuperMonkey"), 3, 32, "mine", ticks=2400, cash=50000.0,
                        powers=("BloonPower_MegaBoost@0", "BloonPower_SuperBoost@40", "BloonPower_ImprovedBoost@80",
                                "BloonPower_LongBoost@120", "BloonPower_TurboMoabs@160", "BloonPower_UpgradeBloons@200",
                                "BloonPower_EmpoweredMoabs@240", "BloonPower_JamPacked@280"),
                        sends=("CeramicGroup1@10@r", "MOABSpaced1@60", "ZebraGroup1@130@cr", "CeramicGroup1@210@cr",
                               "LeadGroup1@300@r", "MOABSpaced1@500")),

    # package 6+ (fs_aircraft.cpp): LaunchAircraft planes. Phoenix (Apprentice x/4 ability, begun in the start state:
    # PathOrigin centre, circle path, Duration 23 s), Supply Drop (Sniper x/4 ability: custom path from two RNG draws per
    # node, RandomFire crates, TerminateAtEndOfPath), Aircraft Carrier (Buccaneer 4/x, launched on its own: curve
    # flight to the parent mode's target, MaxAircraft 3, removal without a target)
    "phoenix": Zoo(("MonkeyApprentice@0/4", "MonkeyApprentice@1/4", "DartMonkey"), 0, 25, "park",
                   loadout=("MonkeyApprentice", "DartMonkey", "TackTower"), prelude=("begin_abilities",), ticks=1800),
    "supply_drop": Zoo(("SniperMonkey@0/4", "SniperMonkey@2/4", "DartMonkey"), 0, 25, "park",
                       loadout=("SniperMonkey", "DartMonkey", "TackTower"), prelude=("begin_abilities",), ticks=1200),
    "carrier": Zoo(("MonkeyBuccaneer@4/0", "MonkeyBuccaneer@4/2", "DartMonkey"), 0, 25, "park",
                   loadout=("MonkeyBuccaneer", "DartMonkey", "TackTower"), ticks=1800),
    # status-applying aircraft whose towers the sale tests sell (GoneTower shared by statuses and projectiles): Heli
    # x/3 Downdraft (MoveToPath), Ace 4/0 Spectre, carriers (MultiLayerDamage strafes)
    "air_sale": Zoo(("HeliPilot@1/3", "MonkeyAce@4/0", "MonkeyBuccaneer@4/0"), 0, 26, "park",
                    loadout=("HeliPilot", "MonkeyAce", "MonkeyBuccaneer"), ticks=900),
    # [C8-5] Heli x/4 Support Chinook (the list aircraft's ManuallyFired slot 8, begun in the start state: prelude
    # "chinook"; the action route is zoo chinook_ability, see _begin_chinook). Root task 0 is a cash crate (1,750)
    # whose collect sub-task ChangeSubtaskEnabled flips the weapon's runtime disabled set [1] -> [0]; root task 1 a
    # lives crate (50-75) flipping it back. "chinook_lives@1/4": the 1/4 aircraft start with the runtime set [0] (as
    # after a collected cash crate), so they drop lives crates. Player 0 collects at +60 (cash and lives, both flips),
    # sells its 0/4 Helis (runtime set [0]) at +120 and buys them back (fresh aircraft: the spec's DisabledTasks);
    # player 1 sells its 2/4 Helis at +120 with their crates pending, buys them back, and collects at +240 (crates of a
    # removed aircraft: paid, no flip; its 1/4 lives crates: flip). At +300 every start-state Heli is upgraded on
    # path 1 (0/4 -> 1/4 and 1/4 -> 2/4 carry their aircraft's runtime set through the weapon sync; 2/4 -> 3/4 and the
    # sold ids are rejected). Round 25 bloons and the zoo sends to the end
    "heli_chinook": Zoo(("HeliPilot@0/4", "HeliPilot@2/4", "HeliPilot@1/4"), 0, 25, "park",
                        loadout=("HeliPilot", "DartMonkey", "TackTower"), prelude=("chinook", "chinook_lives@1/4"),
                        ticks=1800, lives=1000, cash=50000.0, collects=("60@0", "240@1"),
                        rebuys=("HeliPilot@0/4@120@0", "HeliPilot@2/4@120@1"), upgrades=("HeliPilot@300@0",)),
    # [sim-chinook-ability] the aircraft abilities used through the action (UseAbility(parent): the aircraft route of
    # engine.abilities.use_ability / fs_actions.cpp do_ability, docs/simulator/CHINOOK_ABILITY_2026-10-23.md): Heli 0/4
    # and 2/4 Vital Supplies (aircraft slot 8) and Ace x/4 Ground Zero (aircraft slot 5), two of each per field.
    # Prelude "chinook_cooldown@2/4:55": the 2/4 aircraft start 55 s into their 60 s cooldown. +5: every 0/4 and Ace
    # accepted (a fresh aircraft's ability is ready), every 2/4 ability_not_ready; +60 both players collect (cash
    # crates, sets [1] -> [0]); +90 every Heli ability_not_ready (cooldown); +120 player 0 sells its 0/4s in cooldown
    # with their crates collected, buys them back (+122 .. +126) and uses the fresh aircraft at +146 (accepted: the
    # buy / use / sell loop of the swamp trace); +300 player 0 collects; +420 the 2/4s accepted (cooldown over), player
    # 1's 0/4s not ready, player 0's sold ids no_such_tower; +500 both collect; +600 the Aces not ready (45 s)
    "chinook_ability": Zoo(("HeliPilot@0/4", "HeliPilot@2/4", "MonkeyAce@2/4"), 0, 25, "park",
                           loadout=("HeliPilot", "MonkeyAce", "DartMonkey"), prelude=("chinook_cooldown@2/4:55",),
                           ticks=1800, lives=1000, cash=50000.0, collects=("60", "300@0", "500"),
                           rebuys=("HeliPilot@0/4@120@0@20",),
                           abilities=("HeliPilot@5", "MonkeyAce@5", "HeliPilot@90", "HeliPilot@420",
                                      "MonkeyAce@600")),
    # package 7 (fs_subtowers.cpp): Ninjas whose inactive Shadow Double slot is wound up (begin_shadow): the first
    # TOWERS phase fires it (RandomFire placement search, CreateTower), the shadow Ninjas join after the loop
    # (pending_add, draw sort), shoot, and leave when their round-time TowerLifetime (10 s) runs out
    "ninja": Zoo(("NinjaMonkey@2/0", "NinjaMonkey@4/0", "NinjaMonkey@0/3", "NinjaMonkey@3/2"), 0, 25, "park",
                 loadout=("NinjaMonkey", "DartMonkey", "TackTower"), prelude=("begin_shadow",)),
    "ninja_mix": Zoo(("NinjaMonkey", "DartMonkey@2/2", "NinjaMonkey@3/0", "MonkeyVillage@2/2"), 0, 27, "mine",
                     loadout=("NinjaMonkey", "DartMonkey", "MonkeyVillage"), prelude=("begin_shadow",)),
    # package 1+ (fs_status.cpp weapon status fire, RemoveStatusEffect): Ice Towers of every path (Snap Freeze
    # layers, Arctic Wind, Viral Frost spreading through GetLastBloon, Ice Shards fired from frozen bloons as they
    # pop, Absolute Zero begun), Glue 3/x and x/3 (RemoveStatusEffect Glue + Strong Glue), Sub 3/x (decamo / degrow
    # aura); camo / regrow sent waves and MOABs behind the zoo sends
    "ice": Zoo(("IceTower@2/0", "IceTower@0/2", "IceTower@3/0", "IceTower@1/2"), 0, 25, "park",
               loadout=("IceTower", "DartMonkey", "TackTower"), prelude=("camo_regrow",)),
    "ice_viral": Zoo(("IceTower@4/0", "IceTower@4/2", "DartMonkey@2/2", "IceTower@4/1"), 0, 27, "mine",
                     loadout=("IceTower", "DartMonkey", "TackTower"), prelude=("camo_regrow",)),
    "ice_shards": Zoo(("IceTower@0/3", "IceTower@2/3", "TackTower@2/2", "IceTower@1/3"), 0, 28, "park",
                      loadout=("IceTower", "TackTower", "DartMonkey"), prelude=("camo_regrow",)),
    "ice_abs": Zoo(("IceTower@0/4", "IceTower@2/4", "SuperMonkey@2/2", "IceTower@4/2"), 0, 30, "interchange",
                   loadout=("IceTower", "SuperMonkey", "DartMonkey"), prelude=("begin_abilities", "camo_regrow")),
    "glue_rs": Zoo(("GlueGunner@3/0", "GlueGunner@4/2", "GlueGunner@0/3", "GlueGunner@2/3", "DartMonkey@2/2"), 0, 26,
                   "park", loadout=("GlueGunner", "DartMonkey", "TackTower"), prelude=("camo_regrow",)),
    "sub_rs": Zoo(("MonkeySub@3/0", "MonkeySub@4/2", "MonkeySub@3/2", "DartMonkey@2/2"), 0, 26, "mine",
                  loadout=("MonkeySub", "DartMonkey", "TackTower"), prelude=("camo_regrow",)),
    "ice_glue_sub": Zoo(("IceTower@4/0", "GlueGunner@3/2", "MonkeySub@3/0", "IceTower@0/3"), 0, 29, "hydro_dam",
                        loadout=("IceTower", "GlueGunner", "MonkeySub"), prelude=("camo_regrow",)),
    # package 3 (fs_tasks.cpp), abilities begun in the start state: MultiFire ShotDelay timers (Blade Maelstrom),
    # TimerFire (MOAB Assassin, Bloonchipper x/4), AoE Duration
    "tasks_timers": Zoo(("TackTower@2/4", "BombTower@2/4", "Bloonchipper@2/4", "BombTower@4/2"), 0, 27, "park",
                        loadout=("TackTower", "BombTower", "Bloonchipper"), prelude=("begin_abilities",)),
    # ChainTasks (Apprentice lightning, Energy Beacon), Effect with sub-tasks (Engineer sentries, 3/x foam
    # RandomFire path search)
    "tasks_chain": Zoo(("MonkeyApprentice@2/2", "MonkeyVillage@4/1", "MonkeyEngineer@3/2", "MonkeyApprentice@3/0"),
                       0, 26, "mine", loadout=("MonkeyApprentice", "MonkeyVillage", "MonkeyEngineer")),
    # weapon control (Rocket Storm EnableWeaponSlot, Boomerang 4/x RestoreAmmo), RayIntersect (Ray of Doom), Sub
    # RemoveStatusEffect (decamo); Sub x/4 First Strike (DamageSpread) needs a target to begin: tests/fast/
    # test_tasks_native.py fires it through UseAbility
    "tasks_weapons": Zoo(("DartlingGun@2/4", "BoomerangThrower@4/2", "MonkeySub@2/3", "DartlingGun@4/1"), 0, 28,
                         "interchange", loadout=("DartlingGun", "BoomerangThrower", "MonkeySub"),
                         prelude=("begin_abilities",)),
    # BloonSpawnedEvent (Sabotage Supply Lines), RandomFire OnlyTargetPathLocations (Spike Storm, spikes), Mortar
    "tasks_spawn": Zoo(("NinjaMonkey@2/4", "SpikeFactory@2/4", "MortarTower@2/4", "SpikeFactory@4/2"), 0, 25, "park",
                       loadout=("NinjaMonkey", "SpikeFactory", "MortarTower"), prelude=("begin_abilities",),
                       ticks=1200),
    # [C8-4] Engineer 4/x Bloon Trap: RBEProjectile fills to MaxRBE (MultiLayerDamage Kill + TrapBloon), terminates
    # into a Collectable worth rbe_cur (TCtx.rbe_money); ClickOnly, GivesCashWhenExpired after 15 s; the camo /
    # regrow Ceramics fill it
    "engineer_trap": Zoo(("MonkeyEngineer@4/0", "MonkeyEngineer@4/2", "MonkeyEngineer@2/4", "DartMonkey@2/2"), 0, 27,
                         "park", loadout=("MonkeyEngineer", "DartMonkey", "TackTower"), prelude=("camo_regrow",),
                         ticks=1800),
    # [C8-1] the Temple crosspath after a sacrifice: Super 3/0 -> 4/0 (Sacrifice of the three Dart 2/2 victims in
    # range; the unused bonus slots 9+ are removed, flags["removed_slots"]), then 4/1 and 4/2 after the 1.5 s
    # animation: the removed slots stay None through both upgrades (towers._sync_weapons, fs_actions.cpp apply_upgrade)
    "temple_crosspath": Zoo(("SuperMonkey@3/0", "DartMonkey@2/2", "DartMonkey@2/2", "DartMonkey@2/2"), 0, 30,
                            "interchange", loadout=("SuperMonkey", "DartMonkey", "TackTower"), ticks=900,
                            cash=300000.0, layout="cluster",
                            upgrades=("SuperMonkey@5@0", "SuperMonkey@150@1", "SuperMonkey@300@1")),
    # [sim-cobra] the Cobra's player-level tasks (fs_tasks.cpp), one of each crosspath per field (cluster): 2/x
    # BloonAdjustment (the opponent's natural spawns rank up / turn camo / regrow on the adjusted counters: Ninja camo
    # detection keeps the round-21 field from leaking), 3/x and x/3 BoostReducer (Tower Boost 30 -> 20: 5 + 5, Bloon
    # Boost 30 -> 20: 10; 4/x BloonRound: send_unlock_reducers 1), x/2 PlayerDamage (every 15 s from placement: the
    # owner's LimitHealth lives crate, 10**6 -> 150, and the "player_damage" message, -2 a tick later), x/4 Misdirection
    # used after its 15 s start cooldown (TransferGame: a bloon flown to the other field; accepted for player 0 at +950,
    # the other attempts are ability_not_ready: player 1's weapon finds no target in range). No queued sends (their
    # MOABs leak once the crate has capped the lives at 150)
    "cobra": Zoo(("CobraMonkey@3/2", "CobraMonkey@2/4", "CobraMonkey@4/1", "NinjaMonkey@3/2", "NinjaMonkey@2/3",
                  "SuperMonkey@3/2"), 0, 21, "park", loadout=("CobraMonkey", "NinjaMonkey", "SuperMonkey"), ticks=1800,
                 layout="cluster", prelude=("no_sends",), abilities=("CobraMonkey@950", "CobraMonkey@1200")),
}


def zoo_names(gd: Any = None) -> list[str]:
    names = list(FIXED) + ["meta"]
    if gd is not None:
        names += [f"group{i}" for i in range(len(_groups(gd)))]
    return names + ["tower:<TypeName>"]


def _groups(gd: Any) -> list[tuple[str, ...]]:
    from .helpers import zoo_towers

    names = zoo_towers(gd)
    out = [tuple(names[i:i + 3]) for i in range(0, len(names), 3)]
    out[-1] = tuple((list(out[-1]) + names)[:3])
    return out


def get_zoo(gd: Any, name: str, **override: Any) -> Zoo:
    """The zoo called ``name`` (KeyError with the known names otherwise), with ``override`` fields applied."""
    if name in FIXED:
        z = FIXED[name]
    elif name == "meta":
        from .helpers import strategy

        z = Zoo(tuple(strategy("meta").towers), tiers=3, round=25)
    elif name.startswith("group") and name[5:].isdigit():
        z = Zoo(_groups(gd)[int(name[5:])], tiers=4, round=25)
    elif name.startswith("tower:"):
        t = name.split(":", 1)[1]
        if t not in gd.towers:
            raise KeyError(f"unknown tower type {t!r}")
        z = Zoo((t,), loadout=(t,) + tuple(f for f in _FILLERS if f != t)[:2])
    else:
        raise KeyError(f"unknown zoo {name!r}; known: {', '.join(zoo_names(gd))}")
    return replace(z, **{k: v for k, v in override.items() if v is not None})


def zoo_state(gd: Any, zoo: Zoo, core: str = "py", seed: int = 5) -> Any:
    """The zoo's start state (towers placed as ``tests/fast/helpers.zoo_state`` places them)."""
    from bloonsim.engine.paths import side_routes
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state
    from bloonsim.unknowns import UnknownsConfig

    from .helpers import _combo

    def seq_of(name: str, k: int, n: int) -> tuple[str, tuple[int, ...]]:
        if "@" not in name:
            return name, _combo(gd, name, (k * 2 // n) % 2, zoo.tiers)
        base, ab = name.split("@", 1)
        a, b = (int(x) for x in ab.split("/"))
        hi, lo_ = (0, 1) if a >= b else (1, 0)
        return base, (hi,) * max(a, b) + (lo_,) * min(a, b)

    lo = Loadout(tuple(dict.fromkeys(x.split("@")[0] for x in (zoo.loadout or zoo.towers))))
    cfg = MatchConfig(map_name=zoo.map, loadouts=(lo, lo), seed=seed, core=core)
    placed = zoo.towers + zoo.towers if len(zoo.towers) > 1 else zoo.towers * 4
    if zoo.layout not in ("route", "cluster"):
        raise ValueError(f"unknown zoo layout {zoo.layout!r}")
    specs = []
    for side in cfg.map_sides:
        routes = side_routes(gd, zoo.map, side, UnknownsConfig().link_flag_underground_bit)
        r = routes[min(routes)]
        n = len(r.xs)
        out = []
        if zoo.layout == "cluster":
            j = int(0.35 * (n - 1))
            cx = min(max(float(r.xs[j]) + 30.0, 30.0), 210.0)
            cy = min(max(float(r.ys[j]), 30.0), 290.0)
            for k, name in enumerate(zoo.towers):
                dx, dy = (0.0, 0.0) if k == 0 else _CLUSTER_OFFS[(k - 1) % len(_CLUSTER_OFFS)]
                tname, seq = seq_of(name, k, len(zoo.towers))
                out.append(TowerSpec(tname, cx + dx, cy + dy, seq))
            specs.append(tuple(out))
            continue
        for k, name in enumerate(placed):
            j = int((k + 1) * (n - 1) / (len(placed) + 1))
            j2 = min(j + 1, n - 1)
            dx, dy = float(r.xs[j2] - r.xs[j]), float(r.ys[j2] - r.ys[j])
            norm = max((dx * dx + dy * dy) ** 0.5, 1e-6)
            off = 22.0 if k % 2 == 0 else -22.0
            x = min(max(float(r.xs[j]) - dy / norm * off, 5.0), 235.0)
            y = min(max(float(r.ys[j]) + dx / norm * off, 5.0), 315.0)
            tname, seq = seq_of(name, k, len(placed))
            out.append(TowerSpec(tname, x, y, seq))
        specs.append(tuple(out))
    elapsed = {BLOON_BOOST: 1000.0} if zoo.boost else {}
    if "tower_boost" in zoo.prelude:
        elapsed[TOWER_BOOST] = 1000.0
    sc = Scenario(config=cfg, round=zoo.round, time_into_round=0.0,
                  players=tuple(PlayerSpec(cash=float(zoo.cash), income=250.0, lives=int(zoo.lives), towers=specs[i],
                                           power_elapsed=dict(elapsed)) for i in (0, 1)),
                  incoming_sends=((), ()) if {"camo_regrow", "no_sends"} & set(zoo.prelude) else (SENDS, SENDS),
                  trust_positions=True)
    st = build_state(sc, gd)
    if zoo.powers:
        _ready_powers(gd, st, zoo.powers)
    if "begin_abilities" in zoo.prelude:
        _begin_abilities(gd, st)
    if "begin_shadow" in zoo.prelude:
        _begin_abilities(gd, st, inactive=True)
    if "camo_regrow" in zoo.prelude:
        _camo_regrow_sends(gd, st)
    lives_combos = [x.split("@", 1)[1] for x in zoo.prelude if x.startswith("chinook_lives@")]
    if lives_combos:
        _chinook_lives(gd, st, lives_combos)
    cool = [x.split("@", 1)[1] for x in zoo.prelude if x.startswith("chinook_cooldown@")]
    if cool:
        _chinook_cooldown(gd, st, cool)
    if "chinook" in zoo.prelude:
        _begin_chinook(gd, st)
    state_only = {"begin_abilities", "begin_shadow", "camo_regrow", "no_sends", "chinook"}
    rest = {x for x in zoo.prelude if not x.startswith(("chinook_lives@", "chinook_cooldown@"))} - state_only
    return run_prelude(gd, st, zoo.prelude) if rest else st


def _combo_seq(combo: str) -> tuple[int, ...]:
    """"a/b" -> the purchase order zoo_state uses (the higher path bought first)."""
    a, b = (int(x) for x in combo.split("/"))
    hi, lo_ = (0, 1) if a >= b else (1, 0)
    return (hi,) * max(a, b) + (lo_,) * min(a, b)


def _chinook_slots(gd: Any, plane: Any) -> list[int]:
    """[C8-5] The Support Chinook slots of a list aircraft: ManuallyFired weapons with a Collectable root task."""
    from bloonsim.engine.towers import spec as tower_spec

    ws = tower_spec(gd, plane).weapons
    return [i for i, w in enumerate(ws) if w is not None and w.params.get("ManuallyFired")
            and any(t.type == "Collectable" for t in w.tasks)]


def _begin_chinook(gd: Any, state: Any) -> None:
    """[C8-5] BeginFiring on every list aircraft's Support Chinook slot (what the ability button does: the first
    TOWERS phase fires it), as a start state. [sim-chinook-ability] UseAbility on the parent Heli does the same
    through the aircraft route since then (zoo ``chinook_ability``)."""
    from bloonsim.engine.towers import spec as tower_spec
    from bloonsim.engine.weapons import begin_firing

    for side in state.sides:
        for t in side.towers.values():
            if t.kind != "aircraft":
                continue
            specs = tower_spec(gd, t).weapons
            for slot in _chinook_slots(gd, t):
                assert begin_firing(side, t, t.weapons[slot], specs[slot])


def _chinook_lives(gd: Any, state: Any, combos: list[str]) -> None:
    """[C8-5] The Chinook slot of the aircraft of every tower of these crosspaths gets the runtime disabled set [0]
    (``WeaponState.private["disabled_tasks"]``, as ChangeSubtaskEnabled leaves it after a collected cash crate)."""
    seqs = {_combo_seq(c) for c in combos}
    for side in state.sides:
        for t in side.towers.values():
            if t.kind != "tower" or tuple(t.upgrade_seq) not in seqs:
                continue
            for cid in t.children:
                plane = side.towers.get(cid)
                if plane is not None and plane.kind == "aircraft":
                    for slot in _chinook_slots(gd, plane):
                        plane.weapons[slot].private["disabled_tasks"] = [0]


def _chinook_cooldown(gd: Any, state: Any, entries: list[str]) -> None:
    """[sim-chinook-ability] ``"a/b:S"``: the Chinook slot of the aircraft of every tower of crosspath ``a/b`` is in
    COOLDOWN with ``S`` seconds already elapsed (as S seconds after a use), so it is ready ``60 - S`` s into the zoo."""
    from bloonsim.engine.towers import WeaponPhase
    from bloonsim.f32 import f32

    for e in entries:
        combo, secs = e.split(":")
        seq = _combo_seq(combo)
        for side in state.sides:
            for t in side.towers.values():
                if t.kind != "tower" or tuple(t.upgrade_seq) != seq:
                    continue
                for cid in t.children:
                    plane = side.towers.get(cid)
                    if plane is not None and plane.kind == "aircraft":
                        for slot in _chinook_slots(gd, plane):
                            plane.weapons[slot].phase = WeaponPhase.COOLDOWN
                            plane.weapons[slot].timer = f32(float(secs))


#: [pkg1+] camo / regrow sent waves queued on both fields by the ``camo_regrow`` prelude (state only, no Python tick)
#: in place of the zoo sends (the same bloonsets, with the SendBloons camo / regrow modifiers)
CAMO_REGROW_SENDS = (("CeramicGroup1", True, True), ("RainbowGroup1", True, False), ("ZebraGroup1", False, True),
                     ("MOABSpaced1", True, False), ("LeadGroup1", True, True))


def _camo_regrow_sends(gd: Any, state: Any) -> None:
    """Queue :data:`CAMO_REGROW_SENDS` behind the zoo's sends (``spawning.enqueue_sent_wave`` as a SendBloons with
    the camo / regrow modifiers; a full queue keeps what fits)."""
    from bloonsim.engine import spawning
    from bloonsim.engine.phases import StepContext

    ctx = StepContext(ms=state, gd=gd, tick=state.tick)
    for i, side in enumerate(state.sides):
        ctx.slot = i
        for name, camo, regrow in CAMO_REGROW_SENDS:
            if spawning.is_send_queue_full(side):
                break
            spawning.enqueue_sent_wave(side, gd, ctx, name, camo=camo, regrow=regrow, sender=1 - i)


def _ready_powers(gd: Any, state: Any, entries: tuple[str, ...]) -> None:
    """[package 8] Both players get a ready tracker (elapsed 1000) for every power named in ``entries``."""
    from bloonsim.match.powers import init_trackers

    names = list(dict.fromkeys(e.split("@")[0] for e in entries))
    for p in state.players:
        have = {t.power for t in p.powers}
        p.powers = list(p.powers) + init_trackers(gd, tuple(n for n in names if n not in have))
        for t in p.powers:
            if t.power in names:
                t.elapsed = 1000.0


def power_point(gd: Any, map_name: str, player: int, frac: float) -> tuple[float, float]:
    """[package 8] A drop point on field ``player``'s first route (the route vertex at ``frac`` of its length)."""
    from bloonsim.engine.paths import side_routes
    from bloonsim.unknowns import UnknownsConfig

    side = MatchConfig(map_name=map_name, loadouts=(Loadout(()), Loadout(()))).map_sides[player]
    routes = side_routes(gd, map_name, side, UnknownsConfig().link_flag_underground_bit)
    r = routes[min(routes)]
    j = int(frac * (len(r.xs) - 1))
    return float(r.xs[j]), float(r.ys[j])


def power_actions(gd: Any, zoo: Zoo, tick: int) -> list[tuple[int, Any]]:
    """[package 8] ``(submit tick, StampedAction)`` of the zoo's ``powers`` entries (both players)."""
    from bloonsim.match.actions import ActivatePower, StampedAction

    out = []
    for e in zoo.powers:
        parts = e.split("@")
        name, off = parts[0], int(parts[1]) if len(parts) > 1 else 0
        frac = float(parts[2]) if len(parts) > 2 else 0.3
        pd = gd.powers[name]
        for p in (0, 1):
            x = y = None
            if pd.placement_mode == "Tower":
                x, y = power_point(gd, zoo.map, p, frac)
            out.append((tick + off, StampedAction(tick=tick + off, player=p, seq=-1, action=ActivatePower(name, x, y))))
    return sorted(out, key=lambda a: a[0])


def send_actions(zoo: Zoo, tick: int) -> list[tuple[int, Any]]:
    """[package 8] ``(submit tick, StampedAction)`` of the zoo's ``sends`` entries (both players)."""
    from bloonsim.match.actions import SendBloons, StampedAction

    out = []
    for e in zoo.sends:
        parts = e.split("@")
        name, off = parts[0], int(parts[1]) if len(parts) > 1 else 0
        fl = parts[2] if len(parts) > 2 else ""
        for p in (0, 1):
            a = SendBloons(name, camo="c" in fl, regrow="r" in fl)
            out.append((tick + off, StampedAction(tick=tick + off, player=p, seq=-1, action=a)))
    return out


def _begin_abilities(gd: Any, state: Any, inactive: bool = False) -> None:
    """What the UseAbility action does (engine.abilities.use_ability, ``begin=True``): BeginFiring on every ability
    slot, so the TOWERS phase of the next tick fires it. ``inactive``: only the slots that are not active (a Ninja's
    Shadow Double: a committed wind-up fires whatever the slot enable, engine.weapons._process_weapon)."""
    from bloonsim.engine.weapons import begin_firing

    for side in state.sides:
        for t in side.towers.values():
            rt = gd.resolved(t.type_name, tuple(t.upgrade_seq))
            for slot, w in enumerate(rt.weapons):
                ws = t.weapons[slot] if slot < len(t.weapons) else None
                if w is None or not w.params.get("ManuallyFired") or ws is None or (inactive and ws.enabled):
                    continue
                assert begin_firing(side, t, ws, w)


def prelude_actions(gd: Any, state: Any, prelude: tuple[str, ...]) -> list[tuple[int, Any]]:
    """(player, action) of a zoo prelude (see the module docstring)."""
    from bloonsim.match.actions import ActivatePower, UseAbility

    acts: list[tuple[int, Any]] = []
    if "tower_boost" in prelude:
        acts += [(p, ActivatePower(TOWER_BOOST)) for p in (0, 1)]
    if "abilities" in prelude:
        for p, side in enumerate(state.sides):
            for t in side.towers.values():
                rt = gd.resolved(t.type_name, tuple(t.upgrade_seq))
                if any(w is not None and w.params.get("ManuallyFired") for w in rt.weapons):
                    acts.append((p, UseAbility(t.id)))
    acts += _flight_actions(gd, state, prelude)
    return acts


def _flight_actions(gd: Any, state: Any, prelude: tuple[str, ...]) -> list[tuple[int, Any]]:
    """[package 6] Flight preludes (engine.aircraft.command through TowerCommand, match.apply_cursor via SetCursor):

    * ``cursor``: SetCursor(120, 100) for both players (FollowPlayer aircraft fly to it);
    * ``pursuit``: flight mode Pursuit on every aircraft that has it (Heli x/2+ path 1), LockInPlace on the others;
    * ``lock``: flight mode LockInPlace and a movement target per aircraft;
    * ``patrol``: a two-point patrol per aircraft (Heli);
    * ``ace_path``: flight_path +1 / +2 on Ace planes (they leave their path: UpdateMotionOffPath, then rejoin)."""
    from bloonsim.engine import aircraft as air
    from bloonsim.match.actions import SetCursor, TowerCommand

    acts: list[tuple[int, Any]] = []
    if "cursor" in prelude:
        acts += [(p, SetCursor(120.0, 100.0)) for p in (0, 1)]
    for p, side in enumerate(state.sides):
        k = 0
        for t in side.towers.values():
            if t.kind != "tower" or not t.children:
                continue
            plane = side.towers.get(t.children[0])
            st = air.state(plane) if plane is not None else None
            if st is None:
                continue
            modes = air.available_modes(gd, plane)
            if "pursuit" in prelude and air.LOCK_IN_PLACE in modes:
                mode = "Pursuit" if air.PURSUIT in modes else "LockInPlace"
                acts.append((p, TowerCommand(t.id, "flight_mode", (mode,))))
            if "lock" in prelude and air.LOCK_IN_PLACE in modes:
                acts.append((p, TowerCommand(t.id, "flight_mode", ("LockInPlace",))))
                acts.append((p, TowerCommand(t.id, "move_target", (40.0 + 50.0 * k, 80.0 + 40.0 * k))))
            if "patrol" in prelude and air.PATROL in modes:
                acts.append((p, TowerCommand(t.id, "patrol", (30.0 + 20.0 * k, 50.0, 210.0 - 20.0 * k, 280.0))))
            if "ace_path" in prelude and st.mode == air.FOLLOW_PATH:
                acts.append((p, TowerCommand(t.id, "flight_path", (1 + k % 2,))))
            k += 1
    return acts


def run_prelude(gd: Any, state: Any, prelude: tuple[str, ...]) -> Any:
    """One tick on the Python engine with the prelude's actions (every one must be accepted)."""
    from bloonsim.match.match import Match

    m = Match.from_state(state, gd)
    # "warm:N": N Python ticks before the prelude's actions (aircraft already in flight)
    warm = sum(int(x.split(":", 1)[1]) for x in prelude if x.startswith("warm:"))
    if warm:
        m.step(warm)
        state = m.state
    acts = prelude_actions(gd, state, prelude)
    for p, a in acts:
        m.submit(p, [a])
    n0 = len(m.state.action_results)
    m.step(1)
    res = m.state.action_results[n0:]
    bad = [r for r in res if not r.accepted]
    assert len(res) == len(acts) and not bad, f"prelude {prelude}: rejected {bad}"
    return m.state


def upgrade_actions(gd: Any, zoo: Zoo, tick: int) -> list[tuple[int, Any]]:
    """[C8-1] ``(submit tick, StampedAction)`` of the zoo's ``upgrades`` entries (both players; the tower ids of the
    named type in the zoo's start state, in id order)."""
    from bloonsim.match.actions import StampedAction, UpgradeTower

    st = zoo_state(gd, zoo)
    out = []
    for e in zoo.upgrades:
        name, off, path = e.split("@")
        for p in (0, 1):
            for tid in sorted(t.id for t in st.sides[p].towers.values() if t.type_name == name):
                at = tick + int(off)
                out.append((at, StampedAction(tick=at, player=p, seq=-1, action=UpgradeTower(tid, int(path)))))
    return out


def ability_actions(gd: Any, zoo: Zoo, tick: int) -> list[tuple[int, Any]]:
    """[sim-cobra] ``(submit tick, StampedAction)`` of the zoo's ``abilities`` entries (both players; the towers of the
    named type with an ability slot in the zoo's start state, in id order; [sim-chinook-ability] an aircraft's
    ability counts: ``abilities.usable_ability_slots``)."""
    from bloonsim.engine.abilities import usable_ability_slots
    from bloonsim.match.actions import StampedAction, UseAbility

    st = zoo_state(gd, zoo)
    out = []
    for e in zoo.abilities:
        name, off = e.split("@")
        at = tick + int(off)
        for p in (0, 1):
            for t in sorted(st.sides[p].towers.values(), key=lambda t: t.id):
                if t.type_name == name and t.kind == "tower" and usable_ability_slots(st.sides[p], gd, t):
                    out.append((at, StampedAction(tick=at, player=p, seq=-1, action=UseAbility(t.id))))
    return out


#: [C8-5] the ``collects`` click grid (side-local; 60 x 50 px cells, so every point of the 240 x 320 field is within
#: sqrt(30**2 + 25**2) < 50 = CLICK_COLLECT_RADIUS of one of them)
COLLECT_GRID = tuple((float(x), float(y)) for y in range(25, 345, 50) for x in range(30, 240, 60))


def _players(spec: str | None) -> tuple[int, ...]:
    return (0, 1) if spec in (None, "", "*") else (int(spec),)


def collect_actions(zoo: Zoo, tick: int) -> list[tuple[int, Any]]:
    """[C8-5] ``(submit tick, StampedAction)`` of the zoo's ``collects`` entries (CollectAt on :data:`COLLECT_GRID`)."""
    from bloonsim.match.actions import CollectAt, StampedAction

    out = []
    for e in zoo.collects:
        parts = e.split("@")
        at = tick + int(parts[0])
        for p in _players(parts[1] if len(parts) > 1 else None):
            out += [(at, StampedAction(tick=at, player=p, seq=-1, action=CollectAt(x, y))) for x, y in COLLECT_GRID]
    return out


def _sold(st: Any, entry: str) -> tuple[str, tuple[int, ...], int, tuple[int, ...], list[Any]]:
    """A ``sells`` / ``rebuys`` entry: (type, purchase order, offset, players, the start state's towers to sell)."""
    name, combo, off, who = (entry.split("@") + [""])[:4]
    seq = _combo_seq(combo)
    players = _players(who)
    towers = [t for p in players for t in sorted(st.sides[p].towers.values(), key=lambda t: t.id)
              if t.type_name == name and t.kind == "tower" and tuple(t.upgrade_seq) == seq]
    return name, seq, int(off), players, towers


def sell_actions(gd: Any, zoo: Zoo, tick: int) -> list[tuple[int, Any]]:
    """[C8-5] SellTower of the ``sells`` and ``rebuys`` towers, and the ``rebuys`` placements 2 ticks later (same type,
    :func:`rebuy_spots`)."""
    from bloonsim.match.actions import PlaceTower, SellTower, StampedAction

    if not (zoo.sells or zoo.rebuys):
        return []
    st = zoo_state(gd, zoo)
    out = []
    for e in zoo.sells + zoo.rebuys:
        name, _seq, off, _players_, towers = _sold(st, e)
        at = tick + off
        out += [(at, StampedAction(tick=at, player=t.owner, seq=-1, action=SellTower(t.id))) for t in towers]
        if e in zoo.rebuys:
            out += [(at + 2, StampedAction(tick=at + 2, player=t.owner, seq=-1, action=PlaceTower(name, x, y)))
                    for t, (x, y) in zip(towers, rebuy_spots(gd, zoo, e))]
    return out


def rebuy_spots(gd: Any, zoo: Zoo, entry: str) -> list[tuple[float, float]]:
    """[C8-5] Where a ``rebuys`` entry places its towers again: the sold tower's spot when it is a legal placement
    (zoo towers are planted with ``trust_positions``), else the nearest legal point of a 4 px grid over the field,
    with every sold tower of the zoo gone and the entry's earlier re-placements standing (two entries of one player
    are not checked against each other)."""
    from bloonsim import constants as C
    from bloonsim.engine.placement import can_place

    grid = [(float(x), float(y)) for y in range(2, int(C.SIDE_HEIGHT), 4) for x in range(2, int(C.SIDE_WIDTH), 4)]
    st = zoo_state(gd, zoo)
    gone = {t.id for e in zoo.sells + zoo.rebuys for t in _sold(st, e)[4]}
    for side in st.sides:
        for t in list(side.towers.values()):
            if t.id in gone or t.parent_id in gone:
                del side.towers[t.id]
    out = []
    for t in _sold(zoo_state(gd, zoo), entry)[4]:
        side = st.sides[t.owner]
        pts = [(t.x, t.y)] + sorted(grid, key=lambda p: ((p[0] - t.x) ** 2 + (p[1] - t.y) ** 2, p))
        x, y = next(p for p in pts if can_place(side, gd, zoo.map, t.type_name, *p).ok)
        t.x, t.y = x, y  # (a scratch state: the re-placed tower blocks the later ones)
        side.towers[t.id] = t
        out.append((float(x), float(y)))
    return out


def rebuy_actions(gd: Any, zoo: Zoo, tick: int, base: list[tuple[int, Any]]) -> list[tuple[int, Any]]:
    """[C8-5] The UpgradeTower steps of the ``rebuys`` towers (one tier per tick from 3 ticks after the sale, in the
    crosspath's purchase order). The placed towers' ids are read from a Python run of the zoo with the ``base``
    actions up to the last placement (ids are shared by every task, so they are known only by running).
    [sim-chinook-ability] A fifth entry part ``N``: UseAbility on each re-bought tower N ticks after its last upgrade."""
    from bloonsim.match.actions import PlaceTower, StampedAction, UpgradeTower, UseAbility
    from bloonsim.match.match import Match

    if not zoo.rebuys:
        return []
    m = Match.from_state(zoo_state(gd, zoo), gd)
    last = max(tick + _sold(m.state, e)[2] + 2 for e in zoo.rebuys)
    acts = sorted(base, key=lambda a: a[0])
    i = 0
    n0 = len(m.state.action_results)
    while m.tick <= last:
        while i < len(acts) and acts[i][0] <= m.tick:
            sa = acts[i][1]
            m.submit(sa.player, [sa.action], at_tick=sa.tick)
            i += 1
        nxt = acts[i][0] if i < len(acts) else last + 1
        m.step(max(1, min(last + 1, nxt) - m.tick))
    placed = {(r.player, float(r.action.x), float(r.action.y)): r.info.get("tower_id")
              for r in m.state.action_results[n0:] if isinstance(r.action, PlaceTower) and r.accepted}
    st = zoo_state(gd, zoo)
    out = []
    for e in zoo.rebuys:
        _name, seq, off, _players_, towers = _sold(st, e)
        for t, (x, y) in zip(towers, rebuy_spots(gd, zoo, e)):
            tid = placed.get((t.owner, x, y))
            assert tid is not None, f"rebuy {e}: the placement at ({x}, {y}) was rejected: " + str(
                [(r.tick, r.action, r.reason) for r in m.state.action_results[n0:] if isinstance(r.action, PlaceTower)])
            for k, path in enumerate(seq):
                at = tick + off + 3 + k
                out.append((at, StampedAction(tick=at, player=t.owner, seq=-1, action=UpgradeTower(int(tid), path))))
            parts = e.split("@")
            if len(parts) > 4 and parts[4]:
                at = tick + off + 2 + len(seq) + int(parts[4])
                out.append((at, StampedAction(tick=at, player=t.owner, seq=-1, action=UseAbility(int(tid)))))
    return out


def zoo_actions(zoo: Zoo, tick: int, gd: Any = None) -> list[tuple[int, Any]]:
    """``(submit tick, StampedAction)`` of the zoo's opening actions (Bloon Boost on both fields; [package 8] the
    ``powers`` entries, which need ``gd``; [C8-1] the ``upgrades`` and [sim-cobra] ``abilities`` entries, which need
    ``gd``; [C8-5] ``collects``, ``sells`` and ``rebuys``)."""
    from bloonsim.match.actions import ActivatePower, StampedAction

    out = []
    if zoo.boost:
        out = [(tick, StampedAction(tick=tick, player=p, seq=-1, action=ActivatePower(BLOON_BOOST))) for p in (0, 1)]
    if zoo.powers:
        out = sorted(out + power_actions(gd, zoo, tick), key=lambda a: a[0])
    if zoo.sends:
        out = sorted(out + send_actions(zoo, tick), key=lambda a: a[0])
    if zoo.upgrades:
        out = sorted(out + upgrade_actions(gd, zoo, tick), key=lambda a: a[0])
    if zoo.abilities:
        out = sorted(out + ability_actions(gd, zoo, tick), key=lambda a: a[0])
    if zoo.collects:
        out = sorted(out + collect_actions(zoo, tick), key=lambda a: a[0])
    if zoo.sells or zoo.rebuys:
        out = sorted(out + sell_actions(gd, zoo, tick), key=lambda a: a[0])
    if zoo.rebuys:
        out = sorted(out + rebuy_actions(gd, zoo, tick, out), key=lambda a: a[0])
    return out
