"""Generate markdown table fragments for bloons.md and bloon_sends.md from the read-only game JSON.
Writes fragments into the scratchpad (econ_frag_*.md). Values are copied verbatim; derived columns are computed here.
"""
import json, os, math

ROOT = "/Users/alex/Documents/Programming Projects/bloonsBot/game_data/Assets/JSON"
SP = "/private/tmp/claude-501/-Users-alex-Documents-Programming-Projects-bloonsBot/d68e67f9-07b1-46f2-9a94-ff41cec74d00/scratchpad"

ORDER = ["Red", "Blue", "Green", "Yellow", "Pink", "Black", "White", "Lead", "Zebra", "Rainbow", "Ceramic", "MOAB", "BFB", "ZOMG"]
MOAB_CLASS = {"MOAB", "BFB", "ZOMG"}

def load_bloon(name):
    return json.load(open(f"{ROOT}/BloonDefinitions/{name}.bloon"))

B = {n: load_bloon(n) for n in ORDER}

# ---- recursive RBE ----
memo = {}
def rbe(n):
    if n in memo: return memo[n]
    b = B[n]
    kids = [c.replace(".bloon", "") for c in b.get("ChildBloons", [])]
    v = b["InitialHealth"] + sum(rbe(k) for k in kids)
    memo[n] = v
    return v

def rbe_expr(n):
    b = B[n]
    kids = [c.replace(".bloon", "") for c in b.get("ChildBloons", [])]
    if not kids:
        return f"{b['InitialHealth']}"
    from collections import Counter
    c = Counter(kids)
    parts = " + ".join(f"{cnt}x{k}({rbe(k)})" for k, cnt in c.items())
    return f"{b['InitialHealth']} + {parts}"

def kids_str(n):
    from collections import Counter
    kids = [c.replace(".bloon", "") for c in B[n].get("ChildBloons", [])]
    if not kids: return "none"
    c = Counter(kids)
    return ", ".join(f"{cnt}x {k}" for k, cnt in c.items())

def layers(n):
    """number of pop 'layers' along the deepest chain (1 for Red)."""
    kids = [c.replace(".bloon", "") for c in B[n].get("ChildBloons", [])]
    return 1 + (max(layers(k) for k in kids) if kids else 0)

out = []
out.append("| Bloon | InitialHealth (hits per layer) | Children on pop | RBE file | RBE recursive (computed) | Recursion | Match | Deepest chain (layers) |")
out.append("|---|---|---|---|---|---|---|---|")
for n in ORDER:
    b = B[n]
    out.append(f"| {n} | {b['InitialHealth']} | {kids_str(n)} | {b['RBE']} | {rbe(n)} | {rbe_expr(n)} | {'yes' if b['RBE']==rbe(n) else 'NO'} | {layers(n)} |")
open(f"{SP}/econ_frag_bloon_rbe.md", "w").write("\n".join(out) + "\n")

# ---- speed / size ----
SPEEDMOD = 0.05  # Difficulty/Medium.mode Rules.SpeedModifier (see economy_and_rules.md)
out = []
out.append("| Bloon | BaseSpeed | SpeedMultiplier | BaseSpeed x SpeedMultiplier (raw) | Inferred in-game speed rounds <=31: BaseSpeed x (SpeedMultiplier + 0.05) | Relative to Red (raw) | Radius | Scale | HitAddon | DrawLayer | CanGoUnderground | RotateToPathDirection |")
out.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
red = B["Red"]["BaseSpeed"] * B["Red"]["SpeedMultiplier"]
for n in ORDER:
    b = B[n]
    raw = b["BaseSpeed"] * b["SpeedMultiplier"]
    inf = b["BaseSpeed"] * (b["SpeedMultiplier"] + SPEEDMOD)
    out.append(f"| {n} | {b['BaseSpeed']} | {b['SpeedMultiplier']} | {raw:g} | {inf:g} | {raw/red:g} | {b.get('Radius','(absent)')} | {b.get('Scale','(absent; default UNKNOWN)')} | {b.get('HitAddon','(absent)')} | {b.get('DrawLayer','(absent)')} | {b.get('CanGoUnderground','(absent)')} | {b.get('RotateToPathDirection','(absent)')} |")
open(f"{SP}/econ_frag_bloon_speed.md", "w").write("\n".join(out) + "\n")

# ---- immunities ----
out = []
out.append("| Bloon | DamageImmunity (verbatim) | StatusImmunity (verbatim) |")
out.append("|---|---|---|")
for n in ORDER:
    b = B[n]
    out.append(f"| {n} | {', '.join(b.get('DamageImmunity', [])) or '-'} | {', '.join(b.get('StatusImmunity', [])) or '-'} |")
open(f"{SP}/econ_frag_bloon_immune.md", "w").write("\n".join(out) + "\n")

# ---- MOAB health scaling ----
out = []
out.append("| Round index r | Health multiplier natural & sent (r>=30) | MOAB HP | BFB HP | ZOMG HP | Sent MOAB-class HP if r<30 (x0.5) MOAB/BFB/ZOMG |")
out.append("|---|---|---|---|---|---|")
for r in [1, 10, 20, 29, 30, 31, 32, 33, 35, 38, 40, 43, 45, 50]:
    m = 1.0 + max(0, r - 31) * 0.4
    sent = "%g / %g / %g" % (100, 350, 2000) if r < 30 else "n/a (full strength)"
    out.append(f"| {r} | {m:g} | {200*m:g} | {700*m:g} | {4000*m:g} | {sent} |")
open(f"{SP}/econ_frag_moab_scale.md", "w").write("\n".join(out) + "\n")

# ---- sends ----
files = json.load(open(f"{ROOT}/BloonSetDefinitions/CacheList.json"))["Files"]
sets = [json.load(open(f"{ROOT}/BloonSetDefinitions/{f}")) for f in files]
OFFSET, MULT = 2, 1.0          # Default.mode BloonUnlockRoundOffset / BloonUnlockRoundMultiplier
CAMO, REGEN = 2.2, 1.8         # Default.mode CamoCostMod / RegenCostMod
TICK = 6.0                     # Default.mode GiveCashTimer (s)

def early_rbe(n):
    # sent MOAB-class before round 30: top layer health x0.5; children assumed full (INFERRED)
    b = B[n]
    kids = [c.replace(".bloon", "") for c in b.get("ChildBloons", [])]
    return b["InitialHealth"] * 0.5 + sum(rbe(k) for k in kids)

out = []
out.append("| # (menu order = CacheList) | Type (file) | Bloon | Qty | Interval s | Send duration s (Qty x Interval) | Cost $ | IncomeChange (eco/6 s) | UnlockRound (file) | Effective unlock round index (trunc((U+2)x1.0)) | Camo cost $ (x2.2) | Regrow cost $ (x1.8) | Camo+Regrow $ (x3.96) |")
out.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
rows2 = []
rows2.append("| Type | RBE per send (natural HP) | RBE per send, sent before round 30 (MOAB-class top layer x0.5) | Lives removed if whole send leaks (= Qty x file RBE) | Eco per $ | RBE per $ | RBE per s of send | Cost per s of send | Eco per s of send | Payback time s (Cost/IncomeChange x 6 s), positive eco only |")
rows2.append("|---|---|---|---|---|---|---|---|---|---|")
for i, s in enumerate(sets, 1):
    n = s["BloonType"]; q = s["Quantity"]; iv = s["Interval"]; c = s["Cost"]; inc = s["IncomeChange"]; u = s["UnlockRound"]
    dur = q * iv
    eff = math.trunc((u + OFFSET) * MULT)
    moab = n in MOAB_CLASS
    camo = "n/a (MOAB-class)" if moab else f"{c*CAMO:g}"
    reg = "n/a (MOAB-class)" if moab else f"{c*REGEN:g}"
    both = "n/a (MOAB-class)" if moab else f"{c*CAMO*REGEN:g}"
    out.append(f"| {i} | {s['Type']} | {n} | {q} | {iv:g} | {dur:g} | {c} | {inc:g} | {u} | {eff} | {camo} | {reg} | {both} |")
    R = q * rbe(n)
    Re = q * early_rbe(n) if moab else R
    pay = f"{c/inc*TICK:.1f}" if inc > 0 else ("never (0 eco)" if inc == 0 else "never (eco loss)")
    rows2.append(f"| {s['Type']} | {R:g} | {Re:g} | {q*B[n]['RBE']} | {inc/c:.4f} | {R/c:.3f} | {R/dur:.1f} | {c/dur:.1f} | {inc/dur:.3f} | {pay} |")
open(f"{SP}/econ_frag_sends.md", "w").write("\n".join(out) + "\n")
open(f"{SP}/econ_frag_sends_derived.md", "w").write("\n".join(rows2) + "\n")

# ---- natural round timing summary ----
d = json.load(open(f"{ROOT}/GameModeDefinitions/Default/Default.rounds"))
out = []
out.append("| Round index | Hint (file) | Waves | Natural RBE | Last wave end s (max StartTime+Duration, raw file) | x BloonSpawnTimeMul 0.666666 (UNVERIFIED whether applied) |")
out.append("|---|---|---|---|---|---|")
for i, r in enumerate(d["Rounds"]):
    ws = r["Waves"]
    end = max([w["StartTime"] + w["Duration"] for w in ws], default=0)
    tot = sum(w["Count"] * rbe(w["Bloon"]) for w in ws)
    out.append(f"| {i} | {r.get('Hint','')} | {len(ws)} | {tot} | {end:.3f} | {end*0.666666:.3f} |")
open(f"{SP}/econ_frag_rounds.md", "w").write("\n".join(out) + "\n")
print("ok")
