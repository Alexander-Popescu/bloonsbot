#!/usr/bin/env python3
"""Generate research/towers/<tower>.md for BTD Battles (multiplatform 6.24) group-A towers.

Reads (read-only) game_data/Assets/JSON and writes markdown.  Hand-written per-tower notes
are spliced in from scratchpad/notes/<TypeName>.md if present.

Upgrade-resolution model implemented here ("rebuild model", see _schema_group_a.md for evidence):
  1. start from base tower + DefaultWeapons (slot list)
  2. for every OWNED upgrade (file order: path1 t1..t4 then path2 t1..t4):
        apply TowerUpgrade.Weapons (slot swaps) and TowerUpgrade.Replace
  3. for every OWNED upgrade in the same order: apply WeaponUpgrade / WeaponUpgrades
        - target slots: SlotIndices | [SlotIndex] | default [0]
        - weapon-level Adjust (+=) / Replace (=)
        - TaskUpgrade ops: SelectByType (shallowest depth, breadth-first), SelectByLocation (index path),
          Adjust (+=, recursive into dicts), Replace (=, dicts deep-merged)
        - RequiresMinUpgradeCounters [p1,p2] evaluated against the FINAL combo counters
"""
import copy, json, math, os, re, sys

ROOT = "/Users/alex/Documents/Programming Projects/bloonsBot/game_data/Assets/JSON"
OUTDIR = "/Users/alex/Documents/Programming Projects/bloonsBot/research/towers"
HERE = os.path.dirname(os.path.abspath(__file__))
NOTES = os.path.join(HERE, "notes")
SELL_MOD = None  # filled from Default.mode

TOWERS = [
    ("DartMonkey", "dart_monkey", "Dart Monkey"),
    ("TackTower", "tack_shooter", "Tack Shooter"),
    ("BoomerangThrower", "boomerang_thrower", "Boomerang Thrower"),
    ("BombTower", "bomb_tower", "Bomb Tower"),
    ("SniperMonkey", "sniper_monkey", "Sniper Monkey"),
    ("NinjaMonkey", "ninja_monkey", "Ninja Monkey"),
    ("MonkeyApprentice", "monkey_apprentice", "Monkey Apprentice"),
    ("MonkeyBuccaneer", "monkey_buccaneer", "Monkey Buccaneer"),
    ("MonkeySub", "monkey_sub", "Monkey Sub"),
    ("MonkeyAce", "monkey_ace", "Monkey Ace"),
    ("HeliPilot", "heli_pilot", "Heli Pilot"),
]
# extra sub-towers (aircraft launched by weapons) documented inside the parent file
SUBTOWERS = {
    "MonkeyBuccaneer": ["AircraftCarrier"],
    "MonkeyApprentice": ["PhoenixPlane"],
    "SniperMonkey": ["SupplyDropPlane"],
    "MonkeyAce": ["AcePlane"],
    "HeliPilot": ["HeliPilotAircraft"],
}

INF = float("inf")


# ----------------------------------------------------------------------------- loading
def load(path):
    s = open(path, encoding="utf-8").read()
    s = re.sub(r"/\*.*?\*/", "", s, flags=re.S)
    s = re.sub(r"(?m)^\s*//[^\n]*", "", s)
    s = re.sub(r",(\s*[}\]])", r"\1", s)
    return json.loads(s)


def rel(p):
    return os.path.relpath(p, ROOT)


def tower_path(t):
    return os.path.join(ROOT, "TowerDefinitions", t + ".tower")


def weapon_path(wdir, name):
    return os.path.join(ROOT, "WeaponDefinitions", wdir, name)


def fmt(x):
    if isinstance(x, bool):
        return str(x).lower()
    if isinstance(x, float):
        if x == INF:
            return "∞"
        if abs(x - round(x)) < 1e-9:
            return str(int(round(x)))
        return ("%.4f" % x).rstrip("0").rstrip(".")
    return str(x)


# ----------------------------------------------------------------------------- upgrade engine
class Log:
    def __init__(self):
        self.items = []

    def add(self, s):
        if s not in self.items:
            self.items.append(s)


def children(task):
    return task.get("Tasks", []) if isinstance(task, dict) else []


def select_by_type(weapon, typ):
    """Breadth-first: return all tasks of `typ` at the shallowest depth where any exists."""
    level = list(weapon.get("Tasks", []))
    while level:
        hits = [t for t in level if isinstance(t, dict) and t.get("Type") == typ]
        if hits:
            return hits
        nxt = []
        for t in level:
            nxt.extend(children(t))
        level = nxt
    return []


def select_by_location(weapon, loc):
    node = {"Tasks": weapon.get("Tasks", [])}
    for i in loc:
        ch = children(node)
        if i >= len(ch):
            return []
        node = ch[i]
    return [node]


def adjust(target, delta, log, where):
    for k, v in delta.items():
        if k in ("Operation", "RequiresMinUpgradeCounters"):
            continue
        if isinstance(v, dict):
            if k not in target or not isinstance(target[k], dict):
                log.add("Adjust of absent dict field `%s` on %s (no-op in this model)" % (k, where))
                continue
            adjust(target[k], v, log, where + "." + k)
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            if k not in target:
                log.add("Adjust of absent field `%s` on %s (no-op in this model)" % (k, where))
                continue
            target[k] = target[k] + v
        else:
            # strings (e.g. Movement.Type) inside Adjust: identical to existing in all group-A data
            if target.get(k) != v:
                log.add("Adjust carries non-numeric `%s`=%r differing from current %r on %s (ignored)" % (k, v, target.get(k), where))


def replace(target, vals):
    for k, v in vals.items():
        if k in ("Operation", "RequiresMinUpgradeCounters"):
            continue
        if isinstance(v, dict) and isinstance(target.get(k), dict):
            replace(target[k], v)  # deep merge (assumption)
        else:
            target[k] = copy.deepcopy(v)


def cond_ok(d, counters):
    req = d.get("RequiresMinUpgradeCounters")
    if not req:
        return True
    return counters[0] >= req[0] and counters[1] >= req[1]


def apply_weapon_upgrade(wu, slots, counters, log, upname):
    idx = wu.get("SlotIndices")
    if idx is None:
        idx = [wu["SlotIndex"]] if "SlotIndex" in wu else [0]
    for si in idx:
        w = slots[si] if si < len(slots) else None
        if w is None:
            log.add("`%s` targets slot %d which is empty for this combo (skipped)" % (upname, si))
            continue
        if "Adjust" in wu:
            adjust(w, wu["Adjust"], log, "slot%d weapon" % si)
        if "Replace" in wu and cond_ok(wu["Replace"], counters):
            replace(w, wu["Replace"])
        sel = []
        for op in wu.get("TaskUpgrade", []):
            o = op.get("Operation")
            if o == "SelectByType":
                sel = select_by_type(w, op["Type"])
                if not sel:
                    log.add("`%s`: SelectByType %s found nothing in slot %d (%s)" % (upname, op["Type"], si, w.get("Type")))
            elif o == "SelectByLocation":
                sel = select_by_location(w, op["Location"])
                if not sel:
                    log.add("`%s`: SelectByLocation %s invalid in slot %d (%s)" % (upname, op["Location"], si, w.get("Type")))
            elif o == "Adjust":
                if cond_ok(op, counters):
                    for t in sel:
                        adjust(t, op, log, "%s task in slot%d" % (t.get("Type"), si))
            elif o == "Replace":
                if cond_ok(op, counters):
                    for t in sel:
                        replace(t, op)
            else:
                log.add("unknown TaskUpgrade op %r" % o)


def weapon_upgrades_of(up):
    out = []
    if "WeaponUpgrade" in up:
        out.append(up["WeaponUpgrade"])
    out.extend(up.get("WeaponUpgrades", []))
    return out


class Built:
    pass


def build(tname, combo):
    """Return Built with tower dict (the entity that fights), slots, active flags, log."""
    td = load(tower_path(tname))
    ups = load(os.path.join(ROOT, "UpgradeDefinitions", tname + ".upgrades"))["Upgrades"]
    is_air = any(u.get("IsAircraftUpgrade") for u in ups)
    if is_air:
        body_name = td["AircraftList"][0].replace(".tower", "")
    else:
        body_name = tname
    body = load(tower_path(body_name))
    wdir = body_name
    slots = []
    for wn in body.get("DefaultWeapons", []):
        slots.append(load(weapon_path(wdir, wn)) if wn else None)
    act = list(body.get("ActiveWeaponSlots", [True] * len(slots)))
    owned = [ups[i] for i in range(combo[0])] + [ups[4 + i] for i in range(combo[1])]
    log = Log()
    tower_fields = copy.deepcopy(body)
    if is_air:
        tower_fields["_parent"] = td
    for u in owned:
        tu = u.get("TowerUpgrade", {})
        for k, wn in tu.get("Weapons", {}).items():
            k = int(k)
            while len(slots) <= k:
                slots.append(None)
            slots[k] = load(weapon_path(wdir, wn)) if wn else None
            while len(act) <= k:
                act.append(True)
            act[k] = True if wn else False
        for k, v in tu.get("Replace", {}).items():
            tower_fields[k] = copy.deepcopy(v)
    for u in owned:
        for wu in weapon_upgrades_of(u):
            apply_weapon_upgrade(wu, slots, combo, log, u["Name"])
    b = Built()
    b.td, b.body, b.tower, b.slots, b.active, b.log, b.owned, b.wdir = td, body, tower_fields, slots, act, log, owned, wdir
    return b


# ----------------------------------------------------------------------------- description / metrics
SKIP_TYPES = {"Effect", "TextEffect"}


def task_children_parts(t):
    ch = children(t)
    dis = set(t.get("DisabledTasks", []))
    coll = t.get("TasksToProcessOnCollision")
    term = t.get("TasksToProcessOnTerminate")
    return ch, dis, coll, term


def compact(t):
    typ = t.get("Type")
    if typ in SKIP_TYPES:
        return None
    ch, dis, coll, term = task_children_parts(t)

    def sub(indices=None):
        parts = []
        for i, c in enumerate(ch):
            if indices is not None and i not in indices:
                continue
            if i in dis:
                if c.get("Type") not in SKIP_TYPES:
                    parts.append("~~%s~~(disabled)" % c.get("Type"))
                continue
            s = compact(c)
            if s:
                parts.append(s)
        return ", ".join(parts)

    def kids():
        if typ in ("Projectile", "Harpoon") and (coll is not None or term is not None):
            a = sub(coll if coll is not None else [i for i in range(len(ch)) if not term or i not in term])
            b = sub(term) if term else ""
            s = ""
            if a:
                s += " hit→[" + a + "]"
            if b:
                s += " end→[" + b + "]"
            return s
        s = sub()
        if not s:
            return ""
        if typ in ("Projectile", "Harpoon") and t.get("CollisionType") == "None":
            return " end→[" + s + "]"
        return " →[" + s + "]"

    if typ in ("Projectile", "Harpoon"):
        m = t.get("Movement", {})
        bits = ["p%s" % ("∞" if t.get("NumPersists") == -1 else fmt(t.get("NumPersists")))]
        if t.get("ForcePersists"):
            bits[-1] += "(force)"
        if "Radius" in t:
            bits.append("r%s" % fmt(t["Radius"]))
        mt = m.get("Type", "?")
        if mt != "Forward":
            bits.append(mt)
        if "Speed" in m:
            bits.append("v%s" % fmt(m["Speed"]))
        if "CutOffDistance" in m:
            bits.append("d%s" % fmt(m["CutOffDistance"]))
        if mt in ("Target", "GoToTarget") and "TargetRange" in m:
            bits.append("seekR%s" % fmt(m["TargetRange"]))
        if "NextTargetRange" in m:
            bits.append("bounceR%s" % fmt(m["NextTargetRange"]))
        if t.get("HasLimitedDuration"):
            bits.append("life%ss" % fmt(t.get("LimitedDuration")))
        if t.get("CollisionType") not in (None, "Once"):
            bits.append("coll=%s" % t.get("CollisionType"))
        if "SpreadAngle" in t:
            bits.append("spread%s°" % fmt(t["SpreadAngle"]))
        name = "Harpoon" if typ == "Harpoon" else "Proj"
        return "%s(%s)%s" % (name, ",".join(bits), kids())
    if typ == "MultiFire":
        bits = ["%s×" % fmt(t.get("FireCount", 1))]
        bits.append("step%s°" % fmt(t.get("AngleIncrement", 0)))
        if t.get("InitialOffset"):
            bits.append("off%s°" % fmt(t["InitialOffset"]))
        if t.get("AimAtTarget") is False:
            bits.append("unaimed")
        if t.get("ShotDelay"):
            bits.append("shotDelay%ss" % fmt(t["ShotDelay"]))
        return "Multi(%s)%s" % (",".join(bits), kids())
    if typ == "AreaOfEffect":
        mx = t.get("MaxTargets")
        return "AoE(r%s,max%s)%s" % (fmt(t.get("Range")), "∞" if mx == -1 else fmt(mx), kids())
    if typ == "Damage":
        return "%s %s" % (fmt(t.get("Amount")), t.get("DamageType"))
    if typ == "DamageSpread":
        return "DamageSpread(%s %s, r%s)" % (fmt(t.get("Amount")), t.get("DamageType"), fmt(t.get("Range")))
    if typ == "StatusEffect":
        st = t.get("Status") or "∅"
        bits = [st]
        for k, lab in (("Duration", "dur"), ("PercentageChance", "chance"), ("SpeedScale", "speed×"), ("DamageRate", "every"), ("Kill", "kill")):
            if k in t:
                bits.append("%s%s" % (lab, fmt(t[k])))
        return "status(%s)" % ",".join(bits)
    if typ == "ChainTasks":
        return "Chain(p%s,jumps%s,d%s)%s" % (fmt(t.get("NumPersists")), fmt(t.get("NumJumps")), fmt(t.get("CutOffDistance")), kids())
    if typ == "TimerFire":
        return "after %ss%s" % (fmt(t.get("TimeDelay")), kids())
    if typ == "TowerModifier":
        return "TowerModifier(r%s,dur%s,max%s,%s)" % (fmt(t.get("Range")), fmt(t.get("Duration", "-")), fmt(t.get("NumPersists", "-")),
                                                    json.dumps({k: v for k, v in t.get("Modifier", {}).items() if k != "Display"}))
    if typ == "LaunchAircraft":
        return "LaunchAircraft(%s%s)" % (t.get("Aircraft"), ",max%s" % t["MaxAircraft"] if "MaxAircraft" in t else "")
    if typ == "Collectable":
        if "MoneyRange" in t:
            return "Crate($%s, %ss)" % ("–".join(map(fmt, t["MoneyRange"])), fmt(t.get("Duration")))
        return "Crate(lives %s, %ss)" % ("–".join(map(fmt, t.get("LivesRange", []))), fmt(t.get("Duration")))
    scal = ",".join("%s=%s" % (k, fmt(v)) for k, v in t.items() if k not in ("Type", "Tasks") and not isinstance(v, (dict, list)))
    return "%s(%s)%s" % (typ, scal, kids())


def dmg_instances(t):
    """Return list of (count, amount, dtype) damage instances per firing, crowd assumption
    (each projectile uses its full pierce, each AoE hits MaxTargets)."""
    typ = t.get("Type")
    if typ in SKIP_TYPES:
        return []
    ch, dis, coll, term = task_children_parts(t)

    def subs(indices):
        out = []
        for i, c in enumerate(ch):
            if i in dis or (indices is not None and i not in indices):
                continue
            out.extend(dmg_instances(c))
        return out

    if typ == "Damage":
        return [(1.0, t.get("Amount", 0), t.get("DamageType"))]
    if typ == "DamageSpread":
        return [(1.0, t.get("Amount", 0), t.get("DamageType") + "(spread)")]
    if typ in ("Projectile", "Harpoon"):
        n = t.get("NumPersists", 1)
        cap = INF if n == -1 else float(n)
        if t.get("CollisionType") == "None":
            return subs(None)  # payload on termination
        if coll is not None or term is not None:
            hit_idx = coll if coll is not None else [i for i in range(len(ch)) if i not in (term or [])]
            out = [(c * cap, a, d) for c, a, d in subs(hit_idx)]
            if term:
                out += subs(term)
            return out
        if t.get("ForcePersists") and n == 1:
            return subs(None)
        return [(c * cap, a, d) for c, a, d in subs(None)]
    if typ == "AreaOfEffect":
        mx = t.get("MaxTargets", 1)
        cap = INF if mx == -1 else float(mx)
        return [(c * cap, a, d) for c, a, d in subs(None)]
    if typ == "MultiFire":
        k = float(t.get("FireCount", 1))
        return [(c * k, a, d) for c, a, d in subs(None)]
    if typ == "ChainTasks":
        k = float(t.get("NumPersists", 1))
        return [(c * k, a, d) for c, a, d in subs(None)]
    if typ == "TimerFire":
        return subs(None)
    return []


def single_target(t, immune, depth=0):
    """Damage dealt to ONE big bloon per firing (each projectile/AoE hits it at most once;
    top-level aimed multi-shots all hit = upper bound; unaimed radial bursts and secondary
    (nested) multi-shots such as frags count at most 1)."""
    typ = t.get("Type")
    if typ in SKIP_TYPES:
        return 0.0
    ch, dis, coll, term = task_children_parts(t)

    def subs(indices=None):
        return sum(single_target(c, immune, depth + 1) for i, c in enumerate(ch) if i not in dis and (indices is None or i in indices))

    if typ == "Damage":
        return 0.0 if t.get("DamageType") in immune else float(t.get("Amount", 0))
    if typ == "DamageSpread":
        return 0.0 if t.get("DamageType") in immune else float(t.get("Amount", 0))
    if typ in ("Projectile", "Harpoon"):
        if coll is not None or term is not None:
            hit_idx = coll if coll is not None else [i for i in range(len(ch)) if i not in (term or [])]
            v = subs(hit_idx)
            if term:
                v += subs(term)
            return v
        return subs()
    if typ == "MultiFire":
        n = float(t.get("FireCount", 1))
        k = min(1.0, n) if (t.get("AimAtTarget") is False or depth > 0) else n
        return k * subs()
    if typ in ("AreaOfEffect", "TimerFire", "ChainTasks"):
        return subs()
    return 0.0


def weapon_interval(w):
    cd = w.get("CooldownTime", 0) * w.get("CooldownTimeMultiplier", 1)
    fd = w.get("FireDelayTime", 0) * w.get("FireDelayTimeMultiplier", 1)
    return cd, fd, cd + fd


def weapon_compact(w):
    parts = [compact(t) for i, t in enumerate(w.get("Tasks", [])) if i not in set(w.get("DisabledTasks", []))]
    parts = [p for p in parts if p]
    dis = [w["Tasks"][i].get("Type") for i in w.get("DisabledTasks", []) if i < len(w.get("Tasks", []))]
    s = "; ".join(parts) if parts else "(no active tasks)"
    if dis:
        s += " [weapon-level disabled: %s]" % ",".join(dis)
    return s


def weapon_metrics(w):
    dis = set(w.get("DisabledTasks", []))
    inst = []
    stc = stm = 0.0
    for i, t in enumerate(w.get("Tasks", [])):
        if i in dis:
            continue
        inst += dmg_instances(t)
        stc += single_target(t, CERAMIC_IMMUNE)
        stm += single_target(t, MOAB_IMMUNE)
    # crowd metrics count only damage types that can hurt ordinary bloons
    # (Juggernaut-type only hurts Ceramic, MOABMauler-type only MOAB-class, per BloonDefinitions immunities)
    gen_ = [(c, a, d) for c, a, d in inst if d not in ("Juggernaut", "MOABMauler") and not d.endswith("(spread)")]
    hits = sum(c for c, a, d in gen_)
    layer_dmg = sum(c * a for c, a, d in gen_)
    types = sorted({d for c, a, d in inst})
    return hits, layer_dmg, stc, stm, types


CERAMIC_IMMUNE = set()
MOAB_IMMUNE = set()
DMG_MATRIX = {}


def load_bloons():
    global CERAMIC_IMMUNE, MOAB_IMMUNE
    bd = os.path.join(ROOT, "BloonDefinitions")
    for f in sorted(os.listdir(bd)):
        if f.endswith(".bloon") and not f.startswith("Test"):
            b = load(os.path.join(bd, f))
            DMG_MATRIX[b["Type"]] = (b.get("DamageImmunity", []), b.get("StatusImmunity", []), b.get("InitialHealth"))
    CERAMIC_IMMUNE = set(DMG_MATRIX["Ceramic"][0])
    MOAB_IMMUNE = set(DMG_MATRIX["MOAB"][0])


# ----------------------------------------------------------------------------- firing groups
def mode_disabled(w, mode):
    return mode in w.get("DisabledOnTargetModes", [])


def firing_rates(b, mode=None):
    """Return {slot: shots_per_second} for automatically-firing active weapons, honouring
    FiresWeaponsInSequence/FiringSequence and DisabledOnTargetModes. Uses interval = Cooldown+FireDelay."""
    if mode is None:
        mode = b.tower.get("TargetingMode")
    rates = {}
    auto = {}
    for i, w in enumerate(b.slots):
        if w is None or not (i < len(b.active) and b.active[i]) or w.get("ManuallyFired"):
            continue
        if mode_disabled(w, mode):
            continue
        if "TotalAmmo" in w:  # ammo-gated persistent weapon (Glaive Lord): rate not cooldown-driven
            continue
        auto[i] = w
    seq = b.tower.get("FiresWeaponsInSequence") and b.tower.get("FiringSequence")
    grouped = set()
    if seq:
        for grp in b.tower["FiringSequence"]:
            steps = [s for s in grp if s in auto]
            if not steps:
                continue
            cyc = sum(weapon_interval(auto[s])[2] for s in steps)
            for s in steps:
                grouped.add(s)
                rates[s] = rates.get(s, 0) + (1.0 / cyc if cyc > 0 else INF)
    for i, w in auto.items():
        if i in grouped:
            continue
        iv = weapon_interval(w)[2]
        rates[i] = 1.0 / iv if iv > 0 else INF
    return rates


# ----------------------------------------------------------------------------- crosspaths
def allowed_combos(tname):
    td = load(tower_path(tname))
    sud = td.get("SpriteUpgradeDefinition")
    if not sud:
        ups = load(os.path.join(ROOT, "UpgradeDefinitions", tname + ".upgrades"))["Upgrades"]
        if any(u.get("IsAircraftUpgrade") for u in ups):
            body = load(tower_path(td["AircraftList"][0].replace(".tower", "")))
            sud = body.get("SpriteUpgradeDefinition")
    p = os.path.join(ROOT, "TowerSpriteUpgradeDefinitions", sud)
    d = load(p)
    keys = sorted(d["UpgradeLevels"].keys())
    return [(int(k[0]), int(k[1])) for k in keys], rel(p)


# ----------------------------------------------------------------------------- rendering helpers
def render_upgrade_ops(up, slotnames):
    fmt = lambda v: repr(v) if isinstance(v, float) else str(v)  # exact values in upgrade ops
    lines = []
    tu = up.get("TowerUpgrade")
    if tu:
        for k, wn in tu.get("Weapons", {}).items():
            lines.append("TowerUpgrade: slot %s ← %s" % (k, ("`%s`" % wn) if wn else "(emptied)"))
        for k, v in tu.get("Replace", {}).items():
            lines.append("TowerUpgrade: tower.%s = %s" % (k, json.dumps(v)))
    for wu in weapon_upgrades_of(up):
        idx = wu.get("SlotIndices") or ([wu["SlotIndex"]] if "SlotIndex" in wu else None)
        sl = "slots %s" % idx if idx else "slot 0 (default)"
        for k, v in wu.get("Adjust", {}).items():
            lines.append("%s: weapon.%s += %s" % (sl, k, fmt(v)))
        if "Replace" in wu:
            r = dict(wu["Replace"])
            cond = r.pop("RequiresMinUpgradeCounters", None)
            for k, v in r.items():
                lines.append("%s: weapon.%s = %s%s" % (sl, k, json.dumps(v), (" (only if counters ≥ %s)" % cond) if cond else ""))
        sel = None
        for op in wu.get("TaskUpgrade", []):
            o = op["Operation"]
            if o == "SelectByType":
                sel = "every `%s` task (shallowest level)" % op["Type"]
            elif o == "SelectByLocation":
                sel = "task at Location %s" % op["Location"]
            else:
                body = {k: v for k, v in op.items() if k not in ("Operation", "RequiresMinUpgradeCounters")}
                cond = op.get("RequiresMinUpgradeCounters")
                sym = "+=" if o == "Adjust" else "="
                desc = ", ".join("%s %s %s" % (k, sym, json.dumps(v) if not isinstance(v, (int, float)) or isinstance(v, bool) else fmt(v)) for k, v in body.items())
                lines.append("%s: on %s: %s%s" % (sl, sel, desc, (" (only if counters ≥ %s)" % cond) if cond else ""))
    return lines


def md_escape(s):
    return s.replace("|", "\\|")


def sec(x):
    return fmt(round(x, 4)) if isinstance(x, (int, float)) else str(x)


def rate_str(x):
    if x != x:
        return "?"
    if x == INF:
        return "∞"
    return fmt(round(x, 2))


# ----------------------------------------------------------------------------- main per tower
def gen(tname, fname, title):
    td = load(tower_path(tname))
    upf = os.path.join(ROOT, "UpgradeDefinitions", tname + ".upgrades")
    ups = load(upf)["Upgrades"]
    combos, sprite_src = allowed_combos(tname)
    base = build(tname, (0, 0))
    out = []
    W = out.append
    W("# %s (`%s`) — BTD Battles multiplatform 6.24\n" % (title, tname))
    W("> Auto-generated by `research/towers/_gen/gen_towers.py` from the decrypted game JSON (read-only), plus hand-written notes. "
      "Paths below are relative to `game_data/Assets/JSON/`. See `_schema_group_a.md` for field semantics, units and the "
      "upgrade-resolution model (and its evidence). Values marked *derived* are computed by the model, not stored in the files.\n")
    srcs = [rel(tower_path(tname)), rel(upf), "WeaponDefinitions/%s/*.weapon" % base.wdir, sprite_src]
    is_air = base.wdir != tname
    if is_air:
        srcs.insert(1, rel(tower_path(base.wdir)))
    W("**Sources:** " + ", ".join("`%s`" % s for s in srcs) + "\n")

    # 1. base stats
    W("## 1. Base stats\n")
    W("| Field | Value | Meaning / note |\n|---|---|---|")
    def row(k, v, note=""):
        W("| %s | %s | %s |" % (k, md_escape(str(v)), note))
    row("BaseCost", td.get("BaseCost"), "cash cost at PriceModifier 1.0 (Default.mode; Assault/ClassicRules do not override it)")
    row("RankToUnlock", td.get("RankToUnlock"), "player rank needed to unlock the tower")
    for k in ("PopsToUnlock", "UnlocksInGame", "HideWhenLocked"):
        if k in td:
            row(k, td[k], "unlock-related raw field")
    row("CanBePlacedOnLand / InWater / OnPath", "%s / %s / %s" % (td.get("CanBePlacedOnLand"), td.get("CanBePlacedInWater"), td.get("CanBePlacedOnPath")), "placement surface")
    row("UseRadiusPlacement", td.get("UseRadiusPlacement"), "true → circular footprint of PlacementRadius; false → rectangle PlacementW × PlacementH")
    row("PlacementRadius / W / H", "%s / %s / %s" % (td.get("PlacementRadius"), td.get("PlacementW"), td.get("PlacementH")), "footprint, game units")
    row("CanTargetCamo", td.get("CanTargetCamo"), "base camo detection" + (" (of the placed tower; the aircraft has its own flag below)" if is_air else ""))
    row("TargetingMode", td.get("TargetingMode"), "default target priority")
    for k in ("RotatesToTarget", "TargetsManually", "TargetIsWeaponOrigin", "InitialAngle", "UseDefaultRangeCircle",
              "FiresWeaponsInSequence", "FiringSequence", "PlayAllAnimationsOnFire", "CanSwitchHand", "AnimationWeaponSlotIndex",
              "Specialty", "DrawWeaponsOnTop", "AircraftList"):
        if k in td:
            row(k, json.dumps(td[k]), "")
    row("DefaultWeapons", json.dumps(td.get("DefaultWeapons")), "weapon slot list (index = slot)")
    if "ActiveWeaponSlots" in td:
        row("ActiveWeaponSlots", json.dumps(td["ActiveWeaponSlots"]), "false = slot loaded but not firing")
    if is_air:
        b = base.body
        W("\n**Aircraft body `%s` (`%s`)** — all upgrades of this tower have `IsAircraftUpgrade: true` and modify this aircraft:\n" % (base.wdir, rel(tower_path(base.wdir))))
        W("| Field | Value |\n|---|---|")
        for k, v in b.items():
            if k in ("TypeName",):
                continue
            W("| %s | %s |" % (k, md_escape(json.dumps(v))))
    tr = []
    for i, w in enumerate(base.slots):
        if w is not None and base.active[i] and not w.get("ManuallyFired"):
            tr.append(w.get("TargetRange"))
    W("\n**Base range** (TargetRange of active slot-0 weapon): **%s** game units. Base camo: **%s**.\n" % (
        fmt(base.slots[0]["TargetRange"]) if base.slots and base.slots[0] else "n/a", fmt(base.tower.get("CanTargetCamo"))))

    # 2. weapons
    W("## 2. Weapons (raw definitions)\n")
    W("Compact notation (full legend in `_schema_group_a.md`): `Proj(p=pierce,r=collision radius,v=speed,d=CutOffDistance)`, "
      "`Multi(N×,step=angle between shots,off=first-shot offset)`, `AoE(r=radius,max=MaxTargets)`, `N Type` = damage Amount and DamageType, "
      "`hit→[...]`/`end→[...]` = tasks run on collision / on termination, `∞` = -1 (unlimited). Times in seconds, distances in game units.\n")
    wdir = os.path.join(ROOT, "WeaponDefinitions", base.wdir)
    used = set()
    for wn in base.body.get("DefaultWeapons", []):
        if wn:
            used.add(wn)
    for u in ups:
        for k, wn in u.get("TowerUpgrade", {}).get("Weapons", {}).items():
            if wn:
                used.add(wn)
    W("| File | Range | Cooldown | FireDelay | Ability? | Attack (compact) |\n|---|---|---|---|---|---|")
    for wn in sorted(os.listdir(wdir)):
        if not wn.endswith(".weapon"):
            continue
        w = load(os.path.join(wdir, wn))
        flag = "" if wn in used else " **(not referenced by this tower/upgrades)**"
        abil = "yes (manual, CD %ss)" % fmt(w.get("CooldownTime")) if w.get("ManuallyFired") else "no"
        W("| `%s`%s | %s | %s | %s | %s | %s |" % (wn, flag, fmt(w.get("TargetRange")), fmt(w.get("CooldownTime")), fmt(w.get("FireDelayTime")), abil, md_escape(weapon_compact(w))))
    W("")
    # weapon-level extra fields
    extra = []
    for wn in sorted(os.listdir(wdir)):
        if not wn.endswith(".weapon"):
            continue
        w = load(os.path.join(wdir, wn))
        ex = {k: v for k, v in w.items() if k not in ("Type", "TargetRange", "CooldownTime", "FireDelayTime", "Tasks", "DisabledTasks")}
        if ex:
            extra.append("- `%s`: %s" % (wn, md_escape(json.dumps(ex))))
    if extra:
        W("Other weapon-level fields:\n")
        out.extend(extra)
        W("")

    # 3. upgrades
    W("## 3. Upgrades\n")
    W("Prices from `UpgradePrices`, unlock gates from `UpgradeGateway` ({Rank, XP}) in `%s`. Ops are rendered verbatim from `%s` "
      "(`+=` = Adjust, `=` = Replace; *counters* = [path1 tier, path2 tier]).\n" % (rel(tower_path(tname)), rel(upf)))
    names = td["Upgrades"]
    for p in range(2):
        W("### Path %d\n" % (p + 1))
        W("| Tier | Name | Cost | Gate Rank | Gate XP | Description (in-game) | Exact changes |\n|---|---|---|---|---|---|---|")
        for t in range(4):
            u = ups[p * 4 + t]
            nm = names[p][t]
            if u["Name"] != nm:
                nm += " (⚠ upgrades file says %s)" % u["Name"]
            gate = td.get("UpgradeGateway", [[{}] * 4, [{}] * 4])[p][t]
            desc = td.get("UpgradeDescriptions", [[""] * 4, [""] * 4])[p][t]
            ops = render_upgrade_ops(u, None)
            W("| %d | %s | %s | %s | %s | %s | %s |" % (t + 1, nm, td["UpgradePrices"][p][t], gate.get("Rank", "?"), gate.get("XP", "?"),
                                                    md_escape(desc), md_escape("<br>".join(ops)) or "(none)"))
        W("")

    # 4. combos
    W("## 4. Upgrade combinations (derived)\n")
    W("Allowed combinations are the keys of `UpgradeLevels` in `%s` (the only crosspath table in the data; "
      "it matches the familiar rule *one path up to tier 4, the other up to tier 2*). "
      "Cost = BaseCost + Σ upgrade prices. Sell = %s × cost (`SellPriceModifier` in `GameModeDefinitions/Default/Default.mode`; assumes sell value is based on total spent — not verified).\n" % (sprite_src, fmt(SELL_MOD)))
    W("Rate/DPS columns use the rebuild model and **interval = CooldownTime×CooldownTimeMultiplier + FireDelayTime×FireDelayTimeMultiplier** (wiki-consistent, see schema doc). "
      "`hits/atk` = max damage instances per attack assuming every projectile spends its full pierce and every AoE hits MaxTargets (crowd upper bound). "
      "`layers/s` = Σ(hits×Amount)×shots/s (crowd upper bound; ignores that non-MultiLayerDamage hits on 1-HP layers can only remove 1 layer). "
      "`ST cer/s`, `ST MOAB/s` = damage per second to ONE ceramic / MOAB-class target (each projectile/AoE hits it once; aimed spreads all hit; unaimed radial bursts count once; immunities from `BloonDefinitions/*.bloon`). Abilities (`ManuallyFired`) excluded.\n")
    W("| Combo | Cost | Sell | Camo | Slot: weapon | Range | CD | Delay | Shots/s | Attack (resolved) | hits/atk | layers/s | ST cer/s | ST MOAB/s |\n|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    logs = {}
    totals = []
    for c in combos:
        b = build(tname, c)
        cost = td["BaseCost"] + sum(td["UpgradePrices"][0][:c[0]]) + sum(td["UpgradePrices"][1][:c[1]])
        m0 = b.tower.get("TargetingMode")
        modes = [m0]
        if "Submerged" in b.tower.get("AvailableTargetModes", []):
            modes.append("First" if m0 == "Submerged" else "Submerged")
        rbm = {m: firing_rates(b, m) for m in modes}
        tots = {m: [0.0, 0.0, 0.0] for m in modes}
        first = True
        rows = []
        for i, w in enumerate(b.slots):
            if w is None:
                continue
            active = i < len(b.active) and b.active[i]
            cd, fd, iv = weapon_interval(w)
            hits, ld, stc, stm, types = weapon_metrics(w)
            manual = w.get("ManuallyFired")
            if not active and manual:
                continue  # inactive default ability (listed in section 2 instead)
            en = [m for m in modes if not mode_disabled(w, m)]
            mnote = (" (only when mode=%s)" % "/".join(en)) if len(modes) > 1 and len(en) < len(modes) else ""
            if not active:
                sps = "inactive"
                manual = True
            elif manual:
                sps = "ability CD %ss" % fmt(round(cd, 4))
            elif "TotalAmmo" in w:
                sps = "ammo-gated (see notes)"
                manual = True  # exclude from totals / per-second columns
            else:
                sps = rate_str(rbm[en[0]].get(i, 0)) + mnote if en else "disabled"
            r = rbm[en[0]].get(i, 0) if (active and not manual and en) else 0
            ls = ld * r if (r and ld) else 0
            cs = stc * r if (r and stc) else 0
            ms = stm * r if (r and stm) else 0
            if active and not manual:
                for m in en:
                    rm = rbm[m].get(i, 0)
                    if rm:
                        tots[m][0] += ld * rm if ld else 0
                        tots[m][1] += stc * rm if stc else 0
                        tots[m][2] += stm * rm if stm else 0
            def f2(x):
                return "" if (manual or not active) else rate_str(x)
            rows.append("| %s | %s | %s | %s | %d: `%s`%s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
                "%d-%d" % c if first else "", cost if first else "", fmt(round(cost * SELL_MOD, 2)) if first else "",
                fmt(b.tower.get("CanTargetCamo")) if first else "", i, w.get("Type"), "" if active else " (inactive)",
                fmt(w.get("TargetRange")), sec(cd), sec(fd), sps, md_escape(weapon_compact(w)),
                "" if manual else rate_str(hits), f2(ls), f2(cs), f2(ms)))
            first = False
        out.extend(rows)
        for m in modes:
            totals.append((c, cost, m if len(modes) > 1 else "", tots[m][0], tots[m][1], tots[m][2]))
        logs[c] = b.log.items
    W("")
    W("### 4b. Totals per combo (sum over automatically-firing weapons; derived)\n")
    W("| Combo | Mode | Cost | Sell | crowd layers/s | ST ceramic dmg/s | ST MOAB dmg/s | layers/s per $1000 |\n|---|---|---|---|---|---|---|---|")
    for c, cost, m, l, cc, mm in totals:
        W("| %d-%d | %s | %d | %s | %s | %s | %s | %s |" % (c[0], c[1], m or "-", cost, fmt(round(cost * SELL_MOD, 2)), rate_str(l), rate_str(cc), rate_str(mm),
                                                  rate_str(l / cost * 1000) if cost else ""))
    W("")
    W("### 4c. Upgrade-engine warnings (ops that matched nothing in a combo)\n")
    seen = {}
    for c, items in logs.items():
        for it in items:
            seen.setdefault(it, []).append("%d-%d" % c)
    if seen:
        for it, cs in seen.items():
            W("- %s — combos: %s" % (it, ", ".join(cs)))
    else:
        W("- none")
    W("")

    # sub-towers
    for st in SUBTOWERS.get(tname, []):
        if st == base.wdir:
            continue
        sp = tower_path(st)
        sd = load(sp)
        W("## Sub-tower `%s` (`%s`)\n" % (st, rel(sp)))
        W("| Field | Value |\n|---|---|")
        for k, v in sd.items():
            if k in ("UpgradeIcons", "UpgradeAvatars"):
                continue
            W("| %s | %s |" % (k, md_escape(json.dumps(v))))
        W("")
        swd = os.path.join(ROOT, "WeaponDefinitions", st)
        W("| Weapon file | Range | Cooldown | FireDelay | Attack | hits/atk | layers/s | ST cer/s | ST MOAB/s |\n|---|---|---|---|---|---|---|---|---|")
        for wn in sorted(os.listdir(swd)):
            w = load(os.path.join(swd, wn))
            cd, fd, iv = weapon_interval(w)
            hits, ld, stc, stm, types = weapon_metrics(w)
            r = 1.0 / iv if iv > 0 else INF
            used = wn in sd.get("DefaultWeapons", [])
            mul = lambda a: rate_str(a * r) if a else "0"
            W("| `%s`%s | %s | %s | %s | %s | %s | %s | %s | %s |" % (wn, "" if used else " (not in DefaultWeapons)", fmt(w.get("TargetRange")), fmt(cd), fmt(fd),
                                                       md_escape(weapon_compact(w)), rate_str(hits), mul(ld), mul(stc), mul(stm)))
        W("")

    # notes
    npath = os.path.join(NOTES, tname + ".md")
    if os.path.exists(npath):
        W(open(npath).read().rstrip() + "\n")
    else:
        W("## Notes\n\n(TODO)\n")
    os.makedirs(OUTDIR, exist_ok=True)
    with open(os.path.join(OUTDIR, fname + ".md"), "w") as f:
        f.write("\n".join(out) + "\n")
    print("wrote", fname, len(combos), "combos")


def main():
    global SELL_MOD
    dm = load(os.path.join(ROOT, "GameModeDefinitions", "Default", "Default.mode"))
    SELL_MOD = dm["Rules"]["SellPriceModifier"]
    load_bloons()
    only = sys.argv[1:]
    for tname, fname, title in TOWERS:
        if only and tname not in only:
            continue
        gen(tname, fname, title)
    # damage matrix dump for schema doc
    with open(os.path.join(HERE, "dmg_matrix.md"), "w") as f:
        f.write("| Bloon | InitialHealth | DamageImmunity | StatusImmunity |\n|---|---|---|---|\n")
        for k, (d, s, h) in DMG_MATRIX.items():
            f.write("| %s | %s | %s | %s |\n" % (k, h, ", ".join(d), ", ".join(s)))


if __name__ == "__main__":
    main()
