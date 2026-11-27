"""Bloon powers (category ``Bloon``): the full ``SBloonSpawnModifier`` semantics.  [pw-bloon]

Every Bloon power except Mega Boost is one ``ApplyBloonSpawnModifier`` task (``engine.tasks.powers``); this module
holds what the modifier does afterwards. All CONFIRMED from the 6.24 binary unless marked INFERRED.

**Parse** (``CWeaponFactory::ReadTask`` 0x1000b4050-0x1000b4600; task ctor @0x10018ea5a): task +0x1d8 Persists (-1),
+0x1dc Duration (12.0), +0x1e0 Affects ("Player" in the string -> 4, else "Natural" -> 2), +0x1e4 AffectsChildren
(true), +0x1e8 bloon TargetingFilter (+0x220 when its Type is "BloonWave"), +0x258 BloonCostMultiplier, +0x25c
CamoCostMultiplier, +0x260 RegrowCostMultiplier, +0x264 IntervalMultiplier, +0x268 IncomeNegativeMultiplier, +0x26c
IncomePositiveMultiplier, +0x270 SpeedMultiplier, +0x274 HealthMultiplier (all 1.0, @0x100b10b60), +0x278
UpgradeBloon (0), +0x27c UpgradeBloonMax (bloon-type flag, default 0x4000 ZOMG), +0x280/+0x298/+0x2b0 the
ParticleEffect / CompoundEffect / BonusHealthEffect strings. ``Apply`` @0x10018ebd8 copies them into an
``SBloonSpawnModifier`` (ctor @0x100106ece: +0x0 persists, +0x10 duration, +0x20 remaining, +0x30 affects, +0x34
affects children, +0x38 bloon filter, +0x70 wave filter, +0xa8 BCM, +0xb8 CCM, +0xc8 RCM, +0xd8 IM, +0xe8 INM,
+0xf8 IPM, +0x108 SM, +0x118 HM, +0x128 UpgradeBloon, +0x138 UpgradeBloonMax, +0x190 id). The sim keeps the extra
fields in ``SpawnModifierInstance.params`` (the verbatim weapon fields).

**At spawn** (``CBloonManager::Add`` @0x100109612, loop 0x100109656-0x100109d6b, each modifier in insertion order):
1. ``(affects & 4 and sent) or (affects & 2 and not sent)``, else skip;
2. ``TargetingFilter.Filter(bloon)`` on the bloon's *current* type (0x100109681), else skip. Unaffected bloons
   therefore never use up ``Persists``;
3. ``Persists != -1``: skip when ``<= 0``, else ``-= 1`` (0x10010968e-0x1001096b8);
4. ``UpgradeBloon > 0`` and no Misdirection status: ``apply_rank_increase_to_bloon(b, UpgradeBloon, Max)``
   @0x100106da3 (:func:`rank_increase`). Only the type changes (+0x288), never the health; a Regen status loses its
   type history (empty deque, 0x100106e97-0x100106eb3), so the upgraded bloon's lineage never regrows back to it;
5. ``HealthMultiplier != 1``: health = max health = ``f32(HM * max health)`` (0x10010970e-0x100109793);
6. ``SpeedMultiplier != 1``: ``CModifySpeedStatusEffect(BloonSpeedBoost, SM, duration = remaining, layers =
   AffectsChildren ? -1 : 1, filter = the modifier's filter)`` (0x1001097ba-0x100109838). ``AddStatusEffect`` is
   called with refresh = 0, so a second speed modifier finds the type present and its status is **discarded**
   (@0x100172b26: 0x100172c24 -> delete): the oldest speed modifier wins. ``PopBloon`` copies a status to a child
   only if the status filter accepts the child (0x10010b7bb), so a MOAB-class-only boost reaches the MOABs of a BFB
   but not a MOAB's Ceramics;
   The status's ``Process`` (@0x1001e1d54) does ``remaining -= dt`` and expires at ``remaining <= 0``; ``GetCopy``
   (@0x1001e1c90) gives a child ``remaining = duration``. [fix-sends] CONFIRMED by the swamp Battles TV trace: a
   bloon spawned 2 ticks after the cast frame carries 12 - 3 dt (the window starts before the cast tick's upkeep)
   and the whole group loses the status 720 ticks after the cast frame;
7. visual statuses (no gameplay effect, but in the bloon's status mask): ParticleEffect (any modifier that sets it)
   -> BloonSpeedBoostEffect 0x200000 (remaining, the speed status's layers and filter; expires at remaining < 0;
   a child copy keeps the parent's *remaining*); CompoundEffect on a MOAB-class bloon -> MOABSpeedBoostEffect 1<<35
   (one layer, expires at remaining <= 0). BonusHealthEffect (MOABHealthBoostEffect 1<<36) is not emitted: it ends
   when the bonus health is gone and its "_destroyed" sprite animation has played (cosmetic animation state).
After the loop, a sent MOAB-class bloon (final type) is halved while round < DifficultyMOABFullStrengthRound
(0x100109de7-0x100109e3e).

**Upkeep** (``CBloonManager::Process`` @0x10010b8d8): ``persists == 0`` -> removed at once; else ``remaining > 0``
-> ``remaining -= dt``; else removed. A removed modifier is also removed from every queued sent wave
(``CRoundManager::RemoveModifier`` @0x100156ff6 -> ``CBloonWave::RemoveModifier``).

**Send price** (``CBloonSpawningScreen::CalculateSetCost`` @0x1004b43b0): ``m = prod(BCM)``; type <= 0xfff only:
``m *= CamoCostMod * prod(CCM)`` if camo, ``m *= RegenCostMod * prod(RCM)`` if regrow; every modifier of the
**sender's own** field, alive or not, regardless of Affects (float32). Camo Regrow Efficiency (``TargetingSide:
Self``) is fired on the caster's own field by ``ActivateBloonBoost`` @0x1004d4eaa (TargetingSide 1 -> self,
0x1004d51a5), so ``CamoCostMod`` 2.2 becomes ``f32(2.2 * 0.6)``. INFERRED: the spawning screen's game (+0x1c8) is
the player's own field (Self-targeted cost powers would otherwise do nothing).

**Mega Boost** has no task: ``ActivateBloonBoost`` @0x1004d4f36 special-cases power index 0x17 (the 24th name of
the ``CPowerFactory`` ctor list, ``BloonPower_MegaBoost``) and adds a hard-coded modifier to the target field:
Persists -1, Duration = remaining = 10.0, UpgradeBloon 1 (max ZOMG, ctor default), Affects 6 (natural **and** sent),
no filter, id -1, then ``ApplyModifierToWaves``. The rule flags ``BloonBoostUpgradeSendBloons`` /
``BloonBoostUpgradeWaveBloons`` (CGameRules+0xa9/+0xaa) are never read.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from bloonsim.constants import BLOON_TYPE_FLAGS, MOAB_CLASS_MIN_FLAG, SENT_MOAB_HEALTH_FACTOR, STATUS_FLAGS
from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.rules import RulesInfo
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.state import SideState, SpawnModifierInstance

#: SBloonSpawnModifier +0x30 flags (``ReadTask`` 0x1000b4489-0x1000b44c9)
AFFECTS_NATURAL = 2
AFFECTS_PLAYER_SENT = 4

#: ``UpgradeBloonMax`` default: the ctor stores 0x4000 = ZOMG (task @0x10018eafe, SBloonSpawnModifier @0x10010706d)
UPGRADE_MAX_DEFAULT = "ZOMG"

#: ``apply_rank_increase_to_bloon::rank_increases`` @0x100b12260 (13 (from, to) pairs of bloon-type flags)
RANK_INCREASES: dict[int, int] = {
    0x2: 0x4, 0x4: 0x8, 0x8: 0x10, 0x10: 0x20, 0x20: 0x40, 0x40: 0x200, 0x80: 0x200, 0x100: 0x400, 0x200: 0x400,
    0x400: 0x800, 0x800: 0x1000, 0x1000: 0x2000, 0x2000: 0x4000,
}
_FLAG_NAMES: dict[int, str] = {v: k for k, v in BLOON_TYPE_FLAGS.items()}

#: Mega Boost (``ActivateBloonBoost`` 0x1004d4f36-0x1004d50e4): power TypeName and the hard-coded modifier
MEGA_BOOST_POWER = "BloonPower_MegaBoost"
MEGA_BOOST_DURATION = 10.0  # 0x41200000 @0x1004d4f79
MEGA_BOOST_UPGRADE = 1  # @0x1004d4fb1
MEGA_BOOST_AFFECTS = AFFECTS_NATURAL | AFFECTS_PLAYER_SENT  # orb $0x6 @0x1004d4fe4

#: weapon keys of an ApplyBloonSpawnModifier the C++ full engine reproduces exactly (pure speed boost)
_NATIVE_KEYS = frozenset({"Type", "Duration", "SpeedMultiplier", "Affects", "ParticleEffect"})

_SPEED_BOOST = STATUS_FLAGS["BloonSpeedBoost"]
_SPEED_FX = STATUS_FLAGS["BloonSpeedBoostEffect"]
_MOAB_SPEED_FX = STATUS_FLAGS["MOABSpeedBoostEffect"]


# ------------------------------------------------------------------------------------------------------------------
# rank increase
# ------------------------------------------------------------------------------------------------------------------

def rank_increase(type_name: str, n: int, max_type: str | None) -> str:
    """``apply_rank_increase_to_bloon(b, n, max)`` @0x100106da3 on a fresh bloon: unchanged when ``flag >= max``;
    else ``n`` table steps (a type missing from the table stays), then ``min(flag, max)`` (flag order)."""
    cur = BLOON_TYPE_FLAGS[type_name]
    mx = BLOON_TYPE_FLAGS[max_type or UPGRADE_MAX_DEFAULT]
    if cur >= mx:
        return type_name
    for _ in range(max(0, int(n))):
        cur = RANK_INCREASES.get(cur, cur)
    return _FLAG_NAMES[min(cur, mx)]


def _filter_ok(flt: Any, type_name: str) -> bool:
    from bloonsim.engine.status import _filter_ok as f

    return f(flt, type_name, None)


# ------------------------------------------------------------------------------------------------------------------
# CBloonManager::Add
# ------------------------------------------------------------------------------------------------------------------

def apply_at_spawn(side: "SideState", gd: "GameData", ctx: "StepContext", type_name: str, *, sent: bool,
                   health: float, round_index: int, rank_up: bool = True) -> tuple[str, float, dict[int, Any], bool]:
    """The spawn-modifier loop of ``CBloonManager::Add`` (module doc). ``health`` is the bloon's initial health
    (already halved for a sent MOAB-class type). Returns ``(type_name, health, statuses, upgraded)``; ``statuses``
    holds the speed status keyed by bit. Mutates the modifiers' ``persists``. ``rank_up`` False: the bloon carries
    the Misdirection status (a Misdirected bloon's Add, step 4 skipped)."""
    from bloonsim.engine.status import StatusInstance

    statuses: dict[int, Any] = {}
    orig = cur = type_name
    for m in side.spawn_modifiers:
        a = m.affects
        if not ((a & AFFECTS_PLAYER_SENT and sent) or (a & AFFECTS_NATURAL and not sent)):
            continue
        p = m.params
        flt = p.get("TargetingFilter")
        if flt and not _filter_ok(flt, cur):
            continue
        if m.persists != -1:
            if m.persists <= 0:
                continue
            m.persists -= 1
        up = int(p.get("UpgradeBloon", 0) or 0)
        if up > 0 and rank_up:
            cur = rank_increase(cur, up, p.get("UpgradeBloonMax"))
        if m.health_multiplier != 1.0:
            health = f32(health * f32(m.health_multiplier))
        params: dict[str, Any] = {"source": m.source, "modifier_id": m.id}
        if flt:
            params["TargetingFilter"] = flt  # PopBloon copies the status only to children the filter accepts
        layers = -1 if m.affects_children else 1
        rem = f32(m.remaining)
        if m.speed_multiplier != 1.0 and _SPEED_BOOST not in statuses:
            # duration = remaining = the modifier's remaining time (ctor @0x1001e1c34-0x1001e1c3f); GetCopy gives a
            # child this duration back (@0x1001e1d05, keep flag +0x84 = 0 here, 0x10010980a)
            statuses[_SPEED_BOOST] = StatusInstance(
                bit=_SPEED_BOOST, remaining=rem, layers_left=layers, speed_scale=f32(m.speed_multiplier),
                source_player=m.owner_player, params=dict(params), duration=rem)
        if p.get("ParticleEffect") and _SPEED_FX not in statuses:
            # [fix-sends] step 7a (0x10010983d-0x100109921): whenever the ParticleEffect string is set (not only with a
            # speed status), CParticleEffectStatusEffect(0x200000, remaining, layers, sprite, the modifier's filter);
            # AddStatusEffect refresh 0 (an existing one wins). Its Process expires it at remaining < 0 and its
            # GetCopy (@0x1001fa830) gives a child duration = remaining = the parent's remaining (engine.status)
            statuses[_SPEED_FX] = StatusInstance(bit=_SPEED_FX, remaining=rem, layers_left=layers,
                                                 source_player=m.owner_player, params=dict(params), duration=rem)
        if p.get("CompoundEffect") and BLOON_TYPE_FLAGS[cur] >= MOAB_CLASS_MIN_FLAG and _MOAB_SPEED_FX not in statuses:
            # [fix-sends] step 7b (0x100109926-0x100109a77): only when the "{type}" scene loads (BloonSprites has
            # moab/bfb/zomg_trail.json only): CVisualStatusEffect(1<<35, remaining, layers 1), +0x78 = -1, +0x7c = 1:
            # Process (@0x10059fb2c) expires it at remaining <= 0 (no second sprite); one layer, so a pop drops it
            statuses[_MOAB_SPEED_FX] = StatusInstance(bit=_MOAB_SPEED_FX, remaining=rem, layers_left=1,
                                                      source_player=m.owner_player, params=dict(params),
                                                      duration=rem)
        # step 7c BonusHealthEffect (MOABHealthBoostEffect 1<<36) is not emitted: its lifetime follows the armour
        # sprite's animation (docs/simulator/powers/bloon.md)
    upgraded = cur != orig
    if (upgraded and sent and BLOON_TYPE_FLAGS[cur] >= MOAB_CLASS_MIN_FLAG > BLOON_TYPE_FLAGS[orig]
            and round_index < gd.rules.difficulty_moab_full_strength_round):
        health = f32(health * SENT_MOAB_HEALTH_FACTOR)  # the halving tests the final type (0x100109d8a)
    return cur, health, statuses, upgraded


# ------------------------------------------------------------------------------------------------------------------
# CBloonManager::Process upkeep
# ------------------------------------------------------------------------------------------------------------------

def upkeep(side: "SideState", dt: float) -> None:
    """Spawn-modifier upkeep of ``CBloonManager::Process`` (module doc). Removal also runs
    ``CRoundManager::RemoveModifier`` on the sent queue for copies whose IntervalMult is not 1: a copy with
    IntervalMult exactly 1.0 cannot change a spawn time (``f32(mult * 1.0) == mult``) and is left to expire on its
    own, as the C++ full engine does for Bloon Boost (state digests stay identical there)."""
    keep = []
    dropped = []
    for m in side.spawn_modifiers:
        if m.persists == 0:
            dropped.append(m)
        elif m.remaining > 0:
            m.remaining = f32(m.remaining - dt)
            keep.append(m)
        else:
            dropped.append(m)
    side.spawn_modifiers = keep
    for m in dropped:
        if m.interval_multiplier != 1.0:
            for w in side.spawner.send_queue:
                if w.modifiers:
                    w.modifiers = [x for x in w.modifiers if x.modifier_id != m.id]


# ------------------------------------------------------------------------------------------------------------------
# send price
# ------------------------------------------------------------------------------------------------------------------

def send_cost_multiplier(side: "SideState", rules: "RulesInfo", *, camo: bool, regrow: bool, moab: bool) -> float:
    """``CalculateSetCost`` @0x1004b43b0 multiplier (float32) from the sender's own field's spawn modifiers."""
    mods = getattr(side, "spawn_modifiers", ())  # analysis views pass a bare side namespace
    m = 1.0
    for x in mods:
        m = f32(m * f32(float(x.params.get("BloonCostMultiplier", 1.0))))
    if not moab:
        if camo:
            c = f32(rules.camo_cost_mod)
            for x in mods:
                c = f32(c * f32(float(x.params.get("CamoCostMultiplier", 1.0))))
            m = f32(m * c)
        if regrow:
            r = f32(rules.regen_cost_mod)
            for x in mods:
                r = f32(r * f32(float(x.params.get("RegrowCostMultiplier", 1.0))))
            m = f32(m * r)
    return m


# ------------------------------------------------------------------------------------------------------------------
# Mega Boost
# ------------------------------------------------------------------------------------------------------------------

def apply_mega_boost(side: "SideState", ctx: "StepContext", caster: int) -> "SpawnModifierInstance":
    """The hard-coded Mega Boost modifier on the target field + ``ApplyModifierToWaves`` (module doc)."""
    from bloonsim.engine.spawning import apply_modifier_to_waves
    from bloonsim.engine.state import SpawnModifierInstance

    m = SpawnModifierInstance(id=ctx.new_id(), source=MEGA_BOOST_POWER, owner_player=caster,
                              remaining=f32(MEGA_BOOST_DURATION), affects=MEGA_BOOST_AFFECTS,
                              params={"UpgradeBloon": MEGA_BOOST_UPGRADE})
    side.spawn_modifiers.append(m)
    apply_modifier_to_waves(side, m)
    return m


# ------------------------------------------------------------------------------------------------------------------
# C++ routing (fast.bridge)
# ------------------------------------------------------------------------------------------------------------------

def native_bloon_power(gd: "GameData", power: str) -> bool:
    """True when the C++ full engine reproduces ``power`` exactly: an opponent-targeted pure speed boost (Boost,
    Improved, Long, Super). Everything else (filters, persists, intervals, health, upgrades, cost multipliers,
    Self targeting, Mega Boost) runs on Python."""
    hit = _NATIVE_CACHE.get(id(gd))
    if hit is None or hit[0] is not gd:
        hit = _NATIVE_CACHE[id(gd)] = (gd, {})
    res = hit[1].get(power)
    if res is None:
        res = hit[1][power] = _native_bloon_power(gd, power)
    return res


_NATIVE_CACHE: dict[int, tuple[Any, dict[str, bool]]] = {}


def _native_bloon_power(gd: "GameData", power: str) -> bool:
    from bloonsim.match.powers import power_weapon

    pd = gd.powers.get(power)
    if pd is None or pd.category != "Bloon" or pd.targeting_side != "Opponent" or power == MEGA_BOOST_POWER:
        return False
    w = power_weapon(gd, pd)
    tasks = [t for t in (w.tasks if w is not None else ()) if t.type == "ApplyBloonSpawnModifier"]
    if len(tasks) != 1:
        return False
    p = tasks[0].params
    return set(p) <= _NATIVE_KEYS and p.get("Affects", "PlayerSent") == "PlayerSent"


def native_spawn_modifier(m: "SpawnModifierInstance") -> bool:
    """A live spawn modifier the C++ engine handles exactly (pure speed, PlayerSent, unlimited)."""
    return (m.affects == AFFECTS_PLAYER_SENT and m.persists == -1 and m.interval_multiplier == 1.0
            and m.health_multiplier == 1.0 and set(m.params) <= _NATIVE_KEYS)
