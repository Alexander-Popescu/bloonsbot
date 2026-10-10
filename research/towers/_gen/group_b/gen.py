"""Generate research/towers/<tower>.md for group B.
Hand-written notes are read from notes/<Tower>.head.md and notes/<Tower>.tail.md (if present)."""
import sys, os, json, math
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import engine as E

OUTDIR = "/Users/alex/Documents/Programming Projects/bloonsBot/research/towers"
NOTES = os.path.join(HERE, 'notes')
os.makedirs(OUTDIR, exist_ok=True)

TOWERS = [  # (TypeName, output file, extra sub-towers rendered in same file)
    ('SpikeFactory', 'spike_factory.md', []),
    ('GlueGunner', 'glue_gunner.md', []),
    ('IceTower', 'ice_tower.md', []),
    ('MortarTower', 'mortar_tower.md', []),
    ('DartlingGun', 'dartling_gun.md', []),
    ('SuperMonkey', 'super_monkey.md', []),
    ('MonkeyVillage', 'monkey_village.md', []),
    ('BananaFarm', 'banana_farm.md', ['MonkeyFarmer', 'RoboFarmer']),
    ('MonkeyEngineer', 'monkey_engineer.md', ['MonkeyEngineerSentry', 'MonkeyEngineerSentryTier4']),
    ('Bloonchipper', 'bloonchipper.md', []),
    ('CobraMonkey', 'cobra.md', []),
]
F = E.fmt


def num(x):
    if x == -1:
        return '∞'
    return F(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else str(x)


def ctask(t):
    ty = t.get('Type')
    if ty in ('Effect', 'TextEffect', 'AddChildSprite'):
        subs = [ctask(s) for s in t.get('Tasks') or []]
        subs = [s for s in subs if s]
        return ' '.join(subs) if subs else None
    a = []
    if ty in ('Projectile', 'RBEProjectile'):
        mv = t.get('Movement', {})
        a.append('pierce=' + num(t.get('NumPersists', 1)))
        if 'MaxRBE' in t: a.append('maxRBE=%s' % num(t['MaxRBE']))
        if mv.get('Speed') is not None: a.append('spd=' + num(mv['Speed']))
        if mv.get('ReturnSpeed') is not None: a.append('retSpd=' + num(mv['ReturnSpeed']))
        if mv.get('CutOffDistance') is not None: a.append('dist=' + num(mv['CutOffDistance']))
        if t.get('HasLimitedDuration'): a.append('life=%ss' % num(t.get('LimitedDuration')))
        if 'Radius' in t: a.append('radius=' + num(t['Radius']))
        if 'SpreadAngle' in t: a.append('spread=%s°' % num(t['SpreadAngle']))
        if t.get('CollisionType'): a.append('coll=' + t['CollisionType'])
        if t.get('RemoveOnRoundEnd') is False: a.append('persistsAcrossRounds')
        if t.get('RemoveOnRoundEnd') is True: a.append('removedAtRoundEnd')
        if 'IgnoreStatusEffect' in t: a.append('ignores=' + '/'.join(t['IgnoreStatusEffect']))
        name = 'Proj' if ty == 'Projectile' else 'RBEProj'
    elif ty == 'MultiFire':
        name = 'MultiFire'
        a.append('x' + num(t.get('FireCount', 1)))
        if t.get('AngleIncrement'): a.append('step=%s°' % num(t['AngleIncrement']))
        if t.get('Offsets'): a.append('offsets=' + json.dumps(t['Offsets'], separators=(',', ':')))
    elif ty == 'RandomFire':
        name = 'RandomFire'
        a.append('r=' + num(t.get('Range')))
        if t.get('OnlyTargetPathLocations'): a.append('onPath')
        if t.get('OnlyTargetPlacementLocations'): a.append('onPlaceable')
        if 'MinimumRange' in t: a.append('minR=' + num(t['MinimumRange']))
        if 'WaitTimeRange' in t: a.append('wait=%s' % json.dumps(t['WaitTimeRange']))
    elif ty == 'AreaOfEffect':
        name = 'AoE'
        a.append('r=' + num(t.get('Range')))
        a.append('max=' + num(t.get('MaxTargets', -1)))
        if 'Duration' in t: a.append('dur=%ss' % num(t['Duration']))
        if 'TargetingFilter' in t: a.append('filter=' + json.dumps(t['TargetingFilter'], separators=(',', ':')))
    elif ty == 'Damage':
        return '**%s %s**' % (t.get('DamageType'), num(t.get('Amount', 0)))
    elif ty == 'StatusEffect':
        st = t.get('Status') or '(empty)'
        name = 'Status:' + st
        for k, lab in (('Duration', 'dur'), ('DamageRate', 'tick'), ('SpeedScale', 'speed×'), ('NumPersists', 'layers'),
                       ('Amount', 'amt'), ('InitialTimer', 'first'), ('ApplyDelay', 'delay'), ('ViralDepth', 'viralDepth'),
                       ('MaxReapplies', 'maxReapply'), ('Kill', 'kill'), ('ShredsMultipleLayers', 'multiLayer'),
                       ('DiminishingReturnsDur', 'drDur'), ('DiminishingReturnsMult', 'drMult'), ('DiminishingReturnsMax', 'drMax'),
                       ('IgnoreImmunity', 'ignoreImmunity')):
            if k in t: a.append('%s=%s' % (lab, num(t[k]) if k != 'DamageRate' or t[k] != -1 else 'none'))
        if 'TargetingFilter' in t: a.append('filter=' + json.dumps(t['TargetingFilter'], separators=(',', ':')))
    elif ty == 'RemoveStatusEffect':
        return 'remove:' + t.get('Status', '')
    elif ty == 'Collectable':
        name = 'Collectable'
        if 'MoneyRange' in t: a.append('$=%s' % json.dumps(t['MoneyRange']))
        if 'MoneyMultiplier' in t: a.append('mult=' + num(t['MoneyMultiplier']))
        if 'LivesRange' in t: a.append('lives=%s' % json.dumps(t['LivesRange']))
        for k in ('Duration', 'CollectionRadius', 'Bank', 'AutoCollect', 'ClickOnly', 'GivesCashWhenExpired',
                  'BonusMultiplierForManualCollection', 'MoneyRangeIncreasePerRound', 'LimitHealth'):
            if k in t: a.append('%s=%s' % (k, json.dumps(t[k])))
    elif ty == 'IncomeChange':
        name = 'IncomeChange'
        a.append('$=%s' % json.dumps(t.get('MoneyRange')))
    elif ty == 'TowerModifier':
        name = 'TowerModifier'
        for k in ('Range', 'Duration', 'PriorityLevel', 'ApplyToUserTower', 'CanApplyToUserTower', 'UseRangeModifier'):
            if k in t: a.append('%s=%s' % (k, json.dumps(t[k])))
        if 'TargetingFilter' in t: a.append('filter=' + json.dumps(t['TargetingFilter'], separators=(',', ':')))
        mods = {k: v for k, v in t.get('Modifier', {}).items() if k not in ('Display', 'BaseDisplay')}
        a.append('mods=' + json.dumps(mods, separators=(',', ':')))
    elif ty == 'CreateTower':
        name = 'CreateTower'
        a.append('%s life=%ss' % (t.get('TowerType'), num(t.get('TowerLifetime'))))
    elif ty == 'CollectCollectables':
        name = 'CollectCollectables'
        for k in ('Range', 'Speed', 'CollectionDelay'):
            a.append('%s=%s' % (k, num(t.get(k))))
    else:
        name = ty
        for k, v in t.items():
            if k in ('Type', 'Tasks') or k in E.SKIPKEYS:
                continue
            a.append('%s=%s' % (k, json.dumps(v, separators=(',', ':'))))
    s = name + ('[' + ', '.join(a) + ']' if a else '')
    sub = t.get('Tasks') or []
    dis = set(t.get('DisabledTasks', []))
    kids = []
    term = set(t.get('TasksToProcessOnTerminate', []))
    coll = set(t['TasksToProcessOnCollision']) if 'TasksToProcessOnCollision' in t else None
    for i, st in enumerate(sub):
        c = ctask(st)
        if not c:
            continue
        tag = ''
        if i in dis:
            tag = '(DISABLED)'
        elif ty in ('Projectile', 'RBEProjectile'):
            if i in term:
                tag = '(on-expire)'
            elif coll is not None and i not in coll:
                tag = '(NOT processed)'
        kids.append(tag + c)
    if kids:
        s += ' → {' + '; '.join(kids) + '}'
    return s


def cweapon(w):
    cd, fd, per = E.period(w)
    head = 'range %s, interval %ss (cd %s + delay %s)' % (num(w.get('TargetRange')), F(per), F(cd), F(fd))
    flags = []
    for k in ('ManuallyFired', 'MaxShots', 'TotalAmmo', 'AllowFiringOnlyOnRoundStart', 'FiresOnRoundEnd', 'StartsOnCooldown',
              'CanSelfTargetCamo', 'CanTargetUnderground', 'TargetsIndependently', 'UseBloonStore', 'BloonStoreCap',
              'MaxMoney', 'InterestMultiplier', 'ReloadOnRoundStart', 'SelfTargetMode'):
        if k in w:
            v = w[k]
            flags.append('%s=%s' % (k, num(v) if isinstance(v, float) else json.dumps(v)))
    if 'TargetingFilter' in w:
        flags.append('filter=' + json.dumps(w['TargetingFilter'], separators=(',', ':')))
    dis = set(w.get('DisabledTasks', []))
    body = []
    for i, t in enumerate(w.get('Tasks') or []):
        c = ctask(t)
        if c:
            body.append(('(DISABLED)' if i in dis else '') + c)
    return head + ('; ' + ', '.join(flags) if flags else ''), '; '.join(body)


def ideal_rate(w):
    acc = E.weapon_damage_summary(w)
    cd, fd, per = E.period(w)
    if not acc:
        return ''
    per_attack = {}
    for typ, amt, hits in acc:
        per_attack[typ] = per_attack.get(typ, 0) + amt * hits
    parts = []
    for typ, v in per_attack.items():
        if v == 0:
            continue
        if math.isinf(v):
            parts.append('%s ∞/attack' % typ)
        elif w.get('ManuallyFired'):
            parts.append('%s %s/use' % (typ, F(v)))
        elif per <= 0:
            parts.append('%s %s per game tick (interval ≤ 0)' % (typ, F(v)))
        else:
            parts.append('%s %s/s' % (typ, F(v / per)))
    return ', '.join(parts)


def tower_section(name, level=2):
    td = E.tower(name)
    h = '#' * level
    L = []
    L.append('%s Base stats — `%s` (TowerDefinitions/%s.tower)\n' % (h, name, name))
    L.append('| Field | Value |')
    L.append('|---|---|')
    skip = {'UpgradeAvatars', 'UpgradeIcons', 'ShortUpgradeDescriptions', 'UpgradeDescriptions', 'Upgrades', 'UpgradePrices',
            'UpgradeGateway', 'Icon', 'SpriteUpgradeDefinition', 'DefaultSprite'}
    for k, v in td.items():
        if k in skip:
            continue
        L.append('| %s | %s |' % (k, json.dumps(v, ensure_ascii=False).replace('|', '\\|')))
    L.append('')
    return L


def upgrade_section(name):
    td = E.tower(name)
    ups = E.upgrades(name)
    L = ['## Upgrades (UpgradeDefinitions/%s.upgrades; prices & gateways from TowerDefinitions/%s.tower)\n' % (name, name)]
    L.append('| Path | Tier | Name | Price | Path cum. | Gateway Rank | Gateway XP | In-game description |')
    L.append('|---|---|---|---|---|---|---|---|')
    for p in range(2):
        cum = 0
        for t in range(len(td['Upgrades'][p])):
            nm = td['Upgrades'][p][t]
            pr = td['UpgradePrices'][p][t]
            cum += pr
            g = td.get('UpgradeGateway', [[{}] * 4, [{}] * 4])[p][t]
            dsc = td.get('UpgradeDescriptions', [[''] * 4, [''] * 4])[p][t]
            L.append('| %d | %d | %s | %s | %s | %s | %s | %s |' % (p + 1, t + 1, nm, pr, cum, g.get('Rank', ''), g.get('XP', ''), dsc))
    L.append('\n### Raw upgrade operations (verbatim, sprite-only fields omitted)\n')
    for u in ups:
        u2 = json.loads(json.dumps(u))
        L.append('- **%s**: `%s`' % (u['Name'], json.dumps({k: v for k, v in u2.items() if k != 'Name'}, separators=(',', ':'))))
    L.append('')
    return L


def weapon_files_section(name):
    import glob
    L = ['## Weapon files (WeaponDefinitions/%s/), un-upgraded\n' % name]
    L.append('Notation: `interval` = CooldownTime + FireDelayTime (seconds); `pierce` = NumPersists (∞ = -1); `**Type N**` = Damage task (layers per hit); `layers` on a status = NumPersists of the status (how many bloon layers it survives); `tick` = DamageRate (seconds between DoT pops); `(on-expire)` = runs when the projectile is used up/expires; `(NOT processed)` = sub-task not listed in TasksToProcessOnCollision.\n')
    for p in sorted(glob.glob(E.ROOT + 'WeaponDefinitions/%s/*.weapon' % name)):
        w = E.load(p)
        head, body = cweapon(w)
        L.append('- `%s` — %s<br>%s' % (os.path.basename(p), head, body))
    L.append('')
    return L


def combo_section(name):
    td = E.tower(name)
    combos = E.allowed_combos(name)
    L = ['## Every allowed upgrade combination (generated by applying the upgrade files)\n']
    L.append('Allowed combinations come from `TowerSpriteUpgradeDefinitions/%s.json` → `UpgradeLevels` keys. '
             'Cost = BaseCost + Σ purchased tier prices (no Village discount). Sell = 0.8 × cost (`SellPriceModifier` 0.8 in GameModeDefinitions/Default/Default.mode). '
             '"Ideal dmg/s" = Σ(Damage.Amount × hits per attack) / interval, assuming every pierce/AoE target slot is filled; it ignores travel time, immunities and DoT ticks. Abilities are listed per use.\n' % name)
    L.append('| Combo | Total cost | Sell | Active weapons after upgrades (slot: file — stats) | Ideal dmg/s |')
    L.append('|---|---|---|---|---|')
    for a, b in combos:
        cost = td['BaseCost'] + sum(td['UpgradePrices'][0][:a]) + sum(td['UpgradePrices'][1][:b])
        r = E.build(name, a, b)
        cells = []
        rates = []
        for i, w in sorted(r['weapons'].items()):
            act = r['active'][i] if i < len(r['active']) else True
            raw = E.weapon(td['TypeName'], r['slots'][i])
            if not act:
                cells.append('(inactive slot) %d: `%s` range %s' % (i, r['slots'][i], num(w.get('TargetRange'))))
                continue
            if raw == w:
                cells.append('%s%d: `%s` (unchanged from file)' % ('' if act else '(inactive slot) ', i, r['slots'][i]))
            else:
                head, body = cweapon(w)
                cells.append('%s%d: `%s` — %s; %s' % ('' if act else '(inactive slot) ', i, r['slots'][i], head, body))
            ir = ideal_rate(w) if act else ''
            if ir:
                rates.append('%d: %s' % (i, ir))
        tf = r['tower_fields']
        if tf:
            cells.append('tower fields changed: ' + json.dumps(tf, separators=(',', ':')))
        L.append('| %d/%d | %d | %s | %s | %s |' % (a, b, cost, F(cost * 0.8), '<br>'.join(cells).replace('|', '\\|'), '<br>'.join(rates)))
    L.append('')
    return L


def farm_econ():
    name = 'BananaFarm'
    td = E.tower(name)
    L = ['## Income per upgrade combination (generated)\n',
         'Formulas: banana $/round = MaxShots × MoneyRange × MoneyMultiplier (slot 0 `BananaFarm.weapon`). '
         'Bank deposit/round = MaxShots × 15 (slot 1 `MonkeyBank.weapon`, `Bank:true` collectables go into the bank balance, not your cash). '
         '"Payback" = total tower cost ÷ cash generated per round (bananas, or bank deposit for x/3+ ignoring interest and the IncomeChange). '
         'Bank "rounds to cap" simulates: balance += deposit during the round, then balance ×= InterestMultiplier at round end, capped at MaxMoney, starting from 0 on the round the bank is bought (ORDER ASSUMED, see open questions).\n',
         '| Combo | Total cost | Bananas or deposits /round | $ each | $/round generated | Banana lifetime (s) | Bank cap | Interest ×/round | IncomeChange at round end | Payback (rounds) | Bank rounds to cap |',
         '|---|---|---|---|---|---|---|---|---|---|---|']
    for a, b in E.allowed_combos(name):
        cost = td['BaseCost'] + sum(td['UpgradePrices'][0][:a]) + sum(td['UpgradePrices'][1][:b])
        r = E.build(name, a, b)
        w = r['weapons']
        if 0 in w:
            ww = w[0]
            col = [t for t in E.walk(ww['Tasks']) if t['Type'] == 'Collectable'][0]
            each = col['MoneyRange'][0] * col['MoneyMultiplier']
            n = ww['MaxShots']
            per = n * each
            L.append('| %d/%d | %d | %d bunches/boxes | %s | **%s** | %s | – | – | – | %s | – |' % (
                a, b, cost, n, F(each), F(per), F(col['Duration']), F(cost / per)))
        else:
            bank = w[1]
            col = [t for t in E.walk(bank['Tasks']) if t['Type'] == 'Collectable'][0]
            each = col['MoneyRange'][0] * col['MoneyMultiplier']
            n = bank['MaxShots']
            dep = n * each
            inc = [t for t in E.walk(w[2]['Tasks']) if t['Type'] == 'IncomeChange'][0]['MoneyRange'][0]
            cap = bank['MaxMoney']; im = bank['InterestMultiplier']
            bal = 0; k = 0
            while bal < cap and k < 200:
                bal = min(cap, (min(cap, bal + dep)) * im); k += 1
            L.append('| %d/%d | %d | %d deposits | %s | **%s** into bank (+interest) | – | %s | %s | +%s income | %s | %d |' % (
                a, b, cost, n, F(each), F(dep), F(cap), F(round(im, 6)), inc, F(cost / dep), k))
    L.append('')
    return L


def village_buffs():
    name = 'MonkeyVillage'
    td = E.tower(name)
    L = ['## Buffs per upgrade combination (generated from slot-0 `TowerModifier` after upgrades)\n',
         'Modifier values are `[a, b]` pairs; inferred meaning: stat → stat × a + b (see glossary). Radius = TowerModifier `Range` (affected by range modifiers because `UseRangeModifier: true`).\n',
         '| Combo | Total cost | Buff radius | Modifier map | Tower-level fields changed | Extra weapons |',
         '|---|---|---|---|---|---|']
    for a, b in E.allowed_combos(name):
        cost = td['BaseCost'] + sum(td['UpgradePrices'][0][:a]) + sum(td['UpgradePrices'][1][:b])
        r = E.build(name, a, b)
        tm = [t for t in E.walk(r['weapons'][0]['Tasks']) if t['Type'] == 'TowerModifier'][0]
        extra = ', '.join('slot %d `%s`' % (i, r['slots'][i]) for i in sorted(r['weapons']) if i != 0)
        L.append('| %d/%d | %d | %s | `%s` | `%s` | %s |' % (a, b, cost, F(tm['Range']),
                 json.dumps(tm['Modifier'], separators=(',', ':')), json.dumps(r['tower_fields'], separators=(',', ':')), extra or '–'))
    L.append('')
    return L


def engineer_sentries():
    name = 'MonkeyEngineer'
    td = E.tower(name)
    L = ['## Sentry production per combination (generated)\n',
         'Sentries are created by slot 0 `SpawnTurret.weapon` (inactive until Sentry Gun enables slot 0). `CreateTower` uses `UseParentTowerUpgradeLevel: true`, so the sentry is built with the parent\'s upgrade counters and its own `.upgrades` file (only Sprockets changes anything). Task [1] (Tier-4 red sentry) is in `DisabledTasks` and no upgrade in the data enables it.\n',
         '| Combo | Spawn every (s) | Spawn ring (min–max r) | Sentry lifetime (s) | Sentry gun interval (s) | Sentry pierce | Sentry range | Sentry dmg/s ideal | Nail gun interval (s) | Nail pierce / type | Nail range |',
         '|---|---|---|---|---|---|---|---|---|---|---|']
    for a, b in E.allowed_combos(name):
        r = E.build(name, a, b)
        sp = r['weapons'][0]
        act = r['active'][0]
        rf = sp['Tasks'][0]
        ct = [t for t in E.walk(rf['Tasks']) if t['Type'] == 'CreateTower'][0]
        s = E.build('MonkeyEngineerSentry', a, b)['weapons'][0]
        sproj = [t for t in E.walk(s['Tasks']) if t['Type'] == 'Projectile'][0]
        ng = r['weapons'][1]
        nproj = [t for t in E.walk(ng['Tasks']) if t['Type'] == 'Projectile'][0]
        ndmg = [t for t in E.walk(ng['Tasks']) if t['Type'] == 'Damage'][0]
        L.append('| %d/%d | %s | %s–%s | %s | %s | %s | %s | %s | %s | %s %s | %s |' % (
            a, b, F(E.period(sp)[2]) if act else '– (slot inactive)', F(rf.get('MinimumRange', 0)), F(rf['Range']),
            F(ct['TowerLifetime']) if act else '–', F(E.period(s)[2]) if act else '–', sproj['NumPersists'] if act else '–',
            F(s['TargetRange']) if act else '–', ideal_rate(s) if act else '–',
            F(E.period(ng)[2]), nproj['NumPersists'], ndmg['DamageType'], F(ng['TargetRange'])))
    L.append('')
    return L


SPECIAL = {'BananaFarm': farm_econ, 'MonkeyVillage': village_buffs, 'MonkeyEngineer': engineer_sentries}


def note(name, part):
    p = os.path.join(NOTES, '%s.%s.md' % (name, part))
    return open(p).read().rstrip('\n') + '\n' if os.path.exists(p) else ''


for name, fn, subs in TOWERS:
    L = [note(name, 'head')]
    L += tower_section(name)
    L += weapon_files_section(name)
    L += upgrade_section(name)
    mid = note(name, 'mid')
    if mid:
        L.append(mid)
    if name in SPECIAL:
        L += SPECIAL[name]()
    L += combo_section(name)
    for s in subs:
        L.append('---\n# Sub-tower `%s`\n' % s)
        L.append(note(s, 'head'))
        L += tower_section(s, 2)
        L += weapon_files_section(s)
        if E.upgrades(s):
            L.append('### Upgrades file UpgradeDefinitions/%s.upgrades\n' % s)
            for u in E.upgrades(s):
                L.append('- **%s**: `%s`' % (u['Name'], json.dumps({k: v for k, v in u.items() if k != 'Name'}, separators=(',', ':'))))
            L.append('')
    L.append(note(name, 'tail'))
    with open(os.path.join(OUTDIR, fn), 'w') as f:
        f.write('\n'.join(L))
print('written')
