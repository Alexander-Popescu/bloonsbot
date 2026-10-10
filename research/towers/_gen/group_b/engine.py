"""Group B tower upgrade engine.
Loads tower/upgrade/weapon JSON (lenient parser), applies upgrades for a given (path1, path2) combination
and produces flattened weapon summaries.

Model (inferred, see _schema_group_b.md):
  1. Start from TowerDefinitions DefaultWeapons slots.
  2. Apply TowerUpgrade weapon-slot replacements of all purchased upgrades in order
     (path-1 tiers 1..a, then path-2 tiers 1..b).
  3. Load fresh weapon files for the final slots.
  4. Apply every purchased upgrade's WeaponUpgrade(s) in the same order; entries targeting empty slots are skipped;
     dicts carrying RequiresMinUpgradeCounters [p1,p2] are skipped unless counters >= those values.
"""
import json, re, os, copy, glob
DIAG = set()
ROOT = "/Users/alex/Documents/Programming Projects/bloonsBot/game_data/Assets/JSON/"


def _strip(s):
    out = []; i = 0; n = len(s); ins = False
    while i < n:
        c = s[i]
        if ins:
            out.append(c)
            if c == '\\':
                out.append(s[i + 1]); i += 2; continue
            if c == '"':
                ins = False
            i += 1; continue
        if c == '"':
            ins = True; out.append(c); i += 1; continue
        if s.startswith('//', i):
            j = s.find('\n', i); i = n if j < 0 else j; continue
        if s.startswith('/*', i):
            j = s.find('*/', i); i = n if j < 0 else j + 2; continue
        out.append(c); i += 1
    return re.sub(r',(\s*[}\]])', r'\1', ''.join(out))


def load(rel):
    p = rel if rel.startswith('/') else ROOT + rel
    with open(p, encoding='utf-8-sig') as f:
        s = f.read()
    try:
        return json.loads(s)
    except Exception:
        return json.loads(_strip(s))


def tower(name):
    return load('TowerDefinitions/%s.tower' % name)


def upgrades(name):
    p = ROOT + 'UpgradeDefinitions/%s.upgrades' % name
    return load(p)['Upgrades'] if os.path.exists(p) else []


def weapon(tname, wfile):
    return load('WeaponDefinitions/%s/%s' % (tname, wfile))


def allowed_combos(name):
    p = ROOT + 'TowerSpriteUpgradeDefinitions/%s.json' % name
    if not os.path.exists(p):
        return None
    lv = load(p).get('UpgradeLevels', {})
    return sorted((int(k[0]), int(k[1])) for k in lv)


def req_ok(d, counters):
    if isinstance(d, dict) and 'RequiresMinUpgradeCounters' in d:
        r = d['RequiresMinUpgradeCounters']
        return counters[0] >= r[0] and counters[1] >= r[1]
    return True


def purchased(tdef, a, b):
    ups = upgrades(tdef['TypeName'])
    names = tdef['Upgrades']
    out = []
    for path, lvl in ((0, a), (1, b)):
        for t in range(lvl):
            nm = names[path][t]
            u = next((x for x in ups if x['Name'] == nm), None)
            out.append((path, t, nm, u))
    return out


def adjust_value(old, new):
    if isinstance(new, bool) or isinstance(new, str):
        return new
    if isinstance(new, (int, float)):
        return (old or 0) + new
    if isinstance(new, dict):
        o = copy.deepcopy(old) if isinstance(old, dict) else {}
        for k, v in new.items():
            if k == 'Type':
                o.setdefault(k, v); continue
            o[k] = adjust_value(o.get(k), v)
        return o
    if isinstance(new, list):
        if old is None:
            return list(new)
        if isinstance(old, list) and len(old) == 2 and len(new) == 2 and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in old + new) and old and isinstance(old[0], (int, float)):
            # modifier pair: only reached if key already existed -> elementwise add (flagged in notes)
            return [x + y for x, y in zip(old, new)]
        return list(old) + [x for x in new if x not in old]
    return new


def apply_fields(target, fields, mode, counters):
    if not req_ok(fields, counters):
        return
    for k, v in fields.items():
        if k == 'RequiresMinUpgradeCounters':
            continue
        if mode == 'Replace':
            target[k] = copy.deepcopy(v)
        else:
            target[k] = adjust_value(target.get(k), v)


def walk(tasks):
    for t in tasks or []:
        yield t
        yield from walk(t.get('Tasks'))


def select_by_location(w, loc):
    cur = None; lst = w.get('Tasks')
    for i in loc:
        if not lst or i >= len(lst):
            return []
        cur = lst[i]; lst = cur.get('Tasks')
    return [cur] if cur is not None else []


def apply_task_upgrade(w, ops, counters):
    sel = []
    for op in ops:
        o = op.get('Operation')
        if not req_ok(op, counters):
            continue
        if o == 'SelectByType':
            # group-A-consistent rule: all matches at the shallowest depth where any match exists
            sel = []
            level = list(w.get('Tasks') or [])
            while level and not sel:
                sel = [t for t in level if t.get('Type') == op['Type']]
                level = [c for t in level for c in (t.get('Tasks') or [])]
            if len(sel) > 1:
                DIAG.add((w.get('Type'), op['Type'], len(sel), json.dumps(ops[ops.index(op) + 1] if ops.index(op) + 1 < len(ops) else None)))
        elif o == 'SelectByLocation':
            sel = select_by_location(w, op['Location'])
        elif o in ('Adjust', 'Replace'):
            f = {k: v for k, v in op.items() if k not in ('Operation',)}
            for t in sel:
                apply_fields(t, f, o, counters)
        else:
            raise ValueError('unknown op ' + str(o))


def build(name, a, b):
    tdef = copy.deepcopy(tower(name))
    tname = tdef['TypeName']
    slots = list(tdef.get('DefaultWeapons', []))
    active = list(tdef.get('ActiveWeaponSlots', [True] * len(slots)))
    counters = (a, b)
    pur = purchased(tdef, a, b)
    log = []
    tower_fields = {}

    def setslot(i, f):
        while len(slots) <= i:
            slots.append('')
        while len(active) <= i:
            active.append(True)  # ASSUMPTION: slots beyond ActiveWeaponSlots are active
        slots[i] = f

    for path, t, nm, u in pur:
        if not u:
            log.append('missing upgrade ' + nm); continue
        tus = []
        if 'TowerUpgrade' in u:
            tus.append(u['TowerUpgrade'])
        tus += u.get('TowerUpgrades', [])
        for tu in tus:
            if not req_ok(tu, counters):
                continue
            for k, f in tu.get('Weapons', {}).items():
                setslot(int(k), f)
            if 'EnableSlot' in tu:
                i = tu['EnableSlot']
                while len(active) <= i:
                    active.append(True)
                active[i] = True
            if 'Replace' in tu:
                apply_fields(tower_fields, tu['Replace'], 'Replace', counters)
                apply_fields(tdef, tu['Replace'], 'Replace', counters)
            if 'Adjust' in tu:
                apply_fields(tower_fields, tu['Adjust'], 'Adjust', counters)
    weapons = {}
    for i, f in enumerate(slots):
        if f:
            weapons[i] = weapon(tname, f)
    for path, t, nm, u in pur:
        if not u:
            continue
        wus = []
        if 'WeaponUpgrade' in u:
            wus.append(u['WeaponUpgrade'])
        wus += u.get('WeaponUpgrades', [])
        for wu in wus:
            if 'SlotIndices' in wu:
                idx = wu['SlotIndices']
            elif 'SlotIndex' in wu:
                idx = [wu['SlotIndex']]
            else:
                idx = [0]  # ASSUMPTION: no slot given -> slot 0
            for i in idx:
                w = weapons.get(i)
                if w is None:
                    continue
                if 'Adjust' in wu:
                    apply_fields(w, wu['Adjust'], 'Adjust', counters)
                if 'Replace' in wu:
                    apply_fields(w, wu['Replace'], 'Replace', counters)
                if 'TaskUpgrade' in wu:
                    apply_task_upgrade(w, wu['TaskUpgrade'], counters)
    return dict(tdef=tdef, slots=slots, active=active, weapons=weapons, tower_fields=tower_fields, log=log)


def fmt(x):
    if isinstance(x, float):
        return ('%.4f' % x).rstrip('0').rstrip('.')
    return str(x)


SKIPKEYS = {'Type', 'Tasks', 'GraphicName', 'SpriteFile', 'Font', 'Colour', 'Text', 'Audio', 'Scale', 'DrawLayer',
            'LoopForever', 'LoopAnimation', 'GraphicsAtPierceLevels', 'TerminateOnZeroPersists', 'HasRandomOrientation',
            'Position', 'UseDirection', 'LoopCount', 'AnimateOnCollection', 'TowerColour', 'SpriteName', 'Curves'}


def desc_task(t, depth=0):
    if t.get('Type') in ('Effect', 'TextEffect', 'AddChildSprite'):
        return None
    parts = []
    for k, v in t.items():
        if k in SKIPKEYS:
            continue
        if k == 'Movement' and isinstance(v, dict):
            mv = {kk: vv for kk, vv in v.items() if kk not in ('Curves',)}
            parts.append('Movement=' + json.dumps(mv, separators=(',', ':')))
            continue
        parts.append('%s=%s' % (k, json.dumps(v, separators=(',', ':')) if not isinstance(v, float) else fmt(v)))
    s = t.get('Type', '?') + ('(' + ', '.join(parts) + ')' if parts else '')
    subs = []
    dis = set(t.get('DisabledTasks', []))
    for i, st in enumerate(t.get('Tasks') or []):
        d = desc_task(st, depth + 1)
        if d is not None:
            subs.append(('[%d%s] ' % (i, ' DISABLED' if i in dis else '')) + d)
    if subs:
        s += ' -> { ' + ' ; '.join(subs) + ' }'
    return s


def desc_weapon(w):
    head = {k: v for k, v in w.items() if k not in ('Tasks', 'DefaultSprite')}
    dis = set(w.get('DisabledTasks', []))
    subs = []
    for i, st in enumerate(w.get('Tasks') or []):
        d = desc_task(st)
        if d is not None:
            subs.append(('[%d%s] ' % (i, ' DISABLED' if i in dis else '')) + d)
    return head, subs


def period(w):
    cd = w.get('CooldownTime', 0) * w.get('CooldownTimeMultiplier', 1)
    fd = w.get('FireDelayTime', 0) * w.get('FireDelayTimeMultiplier', 1)
    return cd, fd, cd + fd


def damages(t, acc, mult=1, dis=()):
    """Collect (DamageType, Amount, hitsPerAttack) reachable from task t. hits = product of counts."""
    typ = t.get('Type')
    m = mult
    sub = t.get('Tasks') or []
    d = set(t.get('DisabledTasks', []))
    if typ in ('Projectile', 'RBEProjectile'):
        p = t.get('NumPersists', 1)
        mp = mult * (float('inf') if p == -1 else p)
        term = set(t.get('TasksToProcessOnTerminate', []))
        if 'TasksToProcessOnCollision' in t:
            coll = set(t['TasksToProcessOnCollision'])
        else:
            coll = set(range(len(sub))) - term
        for i, st in enumerate(sub):
            if i in d:
                continue
            if i in coll:
                damages(st, acc, mp)
            if i in term:
                damages(st, acc, mult)
        return
    if typ == 'MultiFire':
        m = mult * t.get('FireCount', 1)
    elif typ == 'ChainTasks':
        m = mult * t.get('NumPersists', 1) * (t.get('NumJumps', 0) + 1)
    elif typ == 'AreaOfEffect':
        mt = t.get('MaxTargets', -1)
        m = mult * (float('inf') if mt == -1 else mt)
    elif typ == 'Damage':
        acc.append((t.get('DamageType'), t.get('Amount', 0), mult))
        return
    for i, st in enumerate(sub):
        if i in d:
            continue
        damages(st, acc, m)


def weapon_damage_summary(w):
    acc = []
    d = set(w.get('DisabledTasks', []))
    for i, t in enumerate(w.get('Tasks') or []):
        if i in d:
            continue
        damages(t, acc, 1)
    return acc
