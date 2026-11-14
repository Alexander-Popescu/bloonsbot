"""Probe (B4, 2026-11-13): for every tower type and combo, the activated-ability slots a tier adds, whether the new
weapon starts on cooldown (``StartsOnCooldown``: ``engine.towers._new_weapon`` / C++ ``fs_actions.cpp``) and its
cooldown (``CooldownTime``). Reading only.

Usage: tools/probe_new_abilities.py [TowerType ...]   (no type: every type with an ability)
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main(argv: list[str]) -> int:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.engine.abilities import ability_slots

    gd = load_game_data()
    print(f"rules: can_upgrade_towers={gd.rules.can_upgrade_towers} max_upgrade_path1={gd.rules.max_upgrade_path1} "
          f"max_upgrade_path2={gd.rules.max_upgrade_path2}")
    types = argv or sorted(gd.towers)
    for typ in types:
        td = gd.towers.get(typ)
        if td is None:
            print(f"{typ}: not a tower type")
            continue
        for combo in sorted(td.legal_combos):
            p1, p2 = int(combo[0]), int(combo[1])
            try:
                slots = ability_slots(gd, typ, p1, p2)
            except Exception as e:  # noqa: BLE001
                print(f"{typ} {p1}-{p2}: {type(e).__name__}: {e}")
                continue
            if not slots:
                continue
            spec = gd.resolved(typ, (0,) * p1 + (1,) * p2)
            for s in slots:
                w = spec.weapons[s]
                act = spec.active_slots[s] if s < len(spec.active_slots) else True
                prev = []
                for q1, q2 in ((p1 - 1, p2), (p1, p2 - 1)):
                    if q1 < 0 or q2 < 0 or (q1, q2) not in td.legal_combos:
                        continue
                    ps = gd.resolved(typ, (0,) * q1 + (1,) * q2)
                    pw = ps.weapons[s] if s < len(ps.weapons) else None
                    prev.append(f"{q1}-{q2}:" + ("none" if pw is None else
                                                 ("manual" if pw.params.get("ManuallyFired") else "weapon")))
                print(f"{typ} {p1}-{p2} slot {s}: StartsOnCooldown={bool(w.params.get('StartsOnCooldown', False))} "
                      f"CooldownTime={w.params.get('CooldownTime')} active={act} before[{' '.join(prev)}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
