"""Generate per-category base tables for research/powers/*.md from game data.
Writes scratchpad/pw_tables.md. Reads PowerDefinitions/*.power (read-only)."""
import glob, json, os, re
ROOT = '/Users/alex/Documents/Programming Projects/bloonsBot/game_data/Assets/JSON'
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'pw_tables.md')
CDMULT = 0.5555555556  # Default.mode Rules.PowerCooldownMultiplier

def load(p):
    t = open(p, encoding='utf-8-sig').read()
    try:
        return json.loads(t)
    except Exception:
        t = re.sub(r',(\s*[}\]])', r'\1', re.sub(r'//[^\n]*', '', t))
        return json.loads(t)

# Display names from bloonswiki Template:BTDB power nav (game JSON has no display names)
NAMES = {
 'TrackPower_RedHotSpikes': 'Red Hot Spikes', 'TrackPower_BetterBundles': 'Better Bundles',
 'TrackPower_EvenBetterBundles': 'Even Better Bundles', 'TrackPower_BestBundles': 'Best Bundles',
 'TrackPower_SpikeStorm': 'Spike Storm', 'TrackPower_MonkeyGlue': 'Monkey Glue', 'TrackPower_LotsOfGlue': 'Lots of Glue',
 'TrackPower_MonkeyAcid': 'Monkey Acid', 'TrackPower_GlueStorm': 'Glue Storm',
 'TrackPower_ExplodingMegaPineapples': 'Exploding Mega Pineapples', 'TrackPower_LightningBolts': 'Lightning Bolts',
 'TrackPower_Juggerlanche': 'Juggerlanche', 'TrackPower_Shield': 'Shield',
 'TowerPower_Boost': 'Tower Boost', 'TowerPower_RangeBoost': 'Range Boost', 'TowerPower_CamoShred': 'Camo Shred',
 'TowerPower_PopBoost': 'Pop Boost', 'TowerPower_DamageBoost': 'Damage Boost',
 'TowerPower_ImprovedBoost': 'Improved Towers Boost', 'TowerPower_LongBoost': 'Long Tower Boost',
 'TowerPower_IntenseBoost': 'Intense Tower Boost', 'TowerPower_Empowered': 'Empowered Towers',
 'TowerPower_BigBloonBeatdown': 'Big Bloon Beatdown', 'TowerPower_BigBloonBuster': 'Big Bloon Buster',
 'TowerPower_BigBloonSlow': 'Big Bloon Slow', 'TowerPower_Snipe': 'Bloon Snipe',
 'BloonPower_Boost': 'Bloon Boost', 'BloonPower_CrowdedBloons': 'Crowded Bloons', 'BloonPower_JamPacked': 'Jam Packed',
 'BloonPower_UpgradeBloons': 'Upgrade Bloons', 'BloonPower_CamoRegrowEfficiency': 'Camo Regrow Efficiency',
 'BloonPower_ImprovedBoost': 'Improved Bloon Boost', 'BloonPower_QuickShot': 'Quick Shot',
 'BloonPower_LongBoost': 'Long Bloon Boost', 'BloonPower_SuperBoost': 'Super Bloon Boost',
 'BloonPower_MoabBoost': 'MOAB Boost', 'BloonPower_BeefyMoabs': 'Beefy MOABs', 'BloonPower_TurboMoabs': 'Turbo MOABs',
 'BloonPower_EmpoweredMoabs': 'Empowered MOABs',
 'SabotagePower_Slow': 'Slow', 'SabotagePower_LongSlow': 'Long Slow', 'SabotagePower_ExtraSlow': 'Extra Slow',
 'SabotagePower_TowerBlindness': 'Tower Blindness', 'SabotagePower_Cripple': 'Cripple',
 'SabotagePower_SellFreeze': 'Sell Freeze', 'SabotagePower_EcoNerf': 'Eco Nerf', 'SabotagePower_EcoChoke': 'Eco Choke',
 'SabotagePower_PriceGouge': 'Price Gouge', 'SabotagePower_DeactivatedAbilities': 'Deactivated Abilities',
 'SabotagePower_KnockOut': 'Knock Out', 'SabotagePower_TeamTowerStun': 'Team Tower Stun',
 'SabotagePower_PowerLock': 'Power Lock',
 'EconomyPower_EcoBoost': 'Eco Boost', 'EconomyPower_SaltedWounds': 'Salted Wounds',
 'EconomyPower_CashInjection': 'Cash Injection', 'EconomyPower_RubberToGold': 'Rubber to Gold',
 'EconomyPower_BudgetBloons': 'Budget Bloons', 'EconomyPower_CopyEco': 'Copy Eco',
 'EconomyPower_ImprovedEcoBoost': 'Improved Eco Boost', 'EconomyPower_EcoAmplifier': 'Eco Amplifier',
 'EconomyPower_SuperEcoBoost': 'Super Eco Boost', 'EconomyPower_BetterSoil': 'Better Soil',
 'EconomyPower_FertileSoil': 'Fertile Soil', 'EconomyPower_GeneticallyEnhancedCrops': 'Genetically Enhanced Crops',
 'EconomyPower_DualEcoBoost': 'Dual Eco Boost',
 'TowerPower_MegaBoost': '(Tower Mega Boost)', 'BloonPower_MegaBoost': '(Bloon Mega Boost)',
}
P = {}
for f in sorted(glob.glob(ROOT + '/PowerDefinitions/*.power')):
    d = load(f)
    P[d['TypeName']] = d

# derive path/tier from RequiresUnlocked chains
def chain_info(name):
    tier, cur = 1, name
    while P.get(cur, {}).get('RequiresUnlocked'):
        cur = P[cur]['RequiresUnlocked'][0]
        tier += 1
    return tier, cur

cats = {'Tower': 'tower', 'Bloon': 'bloon', 'Economy': 'economy', 'Sabotage': 'sabotage', 'Track': 'track'}
out = []
for cat in cats:
    names = [n for n, d in P.items() if d.get('Category') == cat]
    # order: base, then each path by tier
    base = [n for n in names if not P[n].get('RequiresUnlocked') and 'MegaBoost' not in n]
    def path_of(n):
        t, root = chain_info(n)
        if t == 1:
            return (0, 0)
        # tier2 node of this chain
        cur, prev = n, None
        while P[cur].get('RequiresUnlocked'):
            prev, cur = cur, P[cur]['RequiresUnlocked'][0]
        return (1, prev)
    tier2 = sorted([n for n in names if chain_info(n)[0] == 2], key=lambda n: P[n].get('UnlockCost', 0))
    rows = []
    out.append(f'\n### {cat}\n')
    out.append('| Internal name (TypeName) | Display name (wiki) | Tier / path | Unlock XP (`UnlockCost`) | Requires | Uses (`Count`) | `MaxCooldown` s | `MinCooldown` s | MaxCooldown x 0.5556 s (unverified) | `PlacementMode` | `TargetingSide` |')
    out.append('|---|---|---|---|---|---|---|---|---|---|---|')
    order = base[:]
    for i, t2 in enumerate(tier2, 1):
        chain = [t2]
        while True:
            nxt = [n for n in names if P[n].get('RequiresUnlocked') == [chain[-1]]]
            nxt = [n for n in nxt if chain_info(n)[0] == len(chain) + 2]
            if not nxt:
                break
            chain.append(nxt[0])
        for c in chain:
            order.append((c, i))
    for item in order:
        if isinstance(item, tuple):
            n, path = item
        else:
            n, path = item, 0
        d = P[n]
        tier = chain_info(n)[0]
        tp = 'T1 base' if tier == 1 else f'T{tier} / path {path}'
        uc = d.get('UnlockCost', '(absent)')
        req = ', '.join(d.get('RequiresUnlocked') or []) or '-'
        mx, mn = d.get('MaxCooldown'), d.get('MinCooldown')
        eff = f'{mx * CDMULT:.2f}' if isinstance(mx, (int, float)) else '?'
        out.append(f"| `{n}` | {NAMES.get(n, '?')} | {tp} | {uc} | {req} | {d.get('Count')} | {mx} | {mn} | {eff} | {d.get('PlacementMode')} | {d.get('TargetingSide')} |")
    mega = [n for n in names if 'MegaBoost' in n]
    for n in mega:
        d = P[n]
        out.append(f"| `{n}` | {NAMES.get(n)} | special (banned) | (absent) | - | {d.get('Count')} | {d.get('MaxCooldown')} | {d.get('MinCooldown')} | {d.get('MaxCooldown') * CDMULT:.2f} | {d.get('PlacementMode')} | {d.get('TargetingSide')} |")
open(OUT, 'w').write('\n'.join(out) + '\n')
print('wrote', OUT, len(out))
