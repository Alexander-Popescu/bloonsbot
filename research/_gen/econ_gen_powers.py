"""Power usage-limit table (Count, Min/MaxCooldown, HasInitialCooldown) from PowerDefinitions/*.power (read-only)."""
import json, os
ROOT = "/Users/alex/Documents/Programming Projects/bloonsBot/game_data/Assets/JSON/PowerDefinitions"
SP = "/private/tmp/claude-501/-Users-alex-Documents-Programming-Projects-bloonsBot/d68e67f9-07b1-46f2-9a94-ff41cec74d00/scratchpad"
rows = ["| Power (file) | Category | Count (uses/match) | MinCooldown s | MaxCooldown s | MaxCooldown x 0.5556 (if PowerCooldownMultiplier applies — UNVERIFIED) | HasInitialCooldown | Banned in ClassicRules |",
        "|---|---|---|---|---|---|---|---|"]
banned = {"TowerPower_MegaBoost", "BloonPower_MegaBoost"}
for f in sorted(os.listdir(ROOT)):
    if not f.endswith(".power"): continue
    d = json.load(open(os.path.join(ROOT, f)))
    if d.get("Category") in (None, "Card"): continue
    mx = d.get("MaxCooldown")
    rows.append(f"| {d['TypeName']} | {d.get('Category')} | {d.get('Count')} | {d.get('MinCooldown')} | {mx} | {mx*0.5555555556:.2f} | {d.get('HasInitialCooldown','(absent)')} | {'yes' if d['TypeName'] in banned else ''} |")
open(f"{SP}/econ_frag_powers.md", "w").write("\n".join(rows) + "\n")
print(len(rows) - 2)
