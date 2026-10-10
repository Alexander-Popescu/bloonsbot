## 5. Abilities

| Upgrade | Weapon file | Cooldown | Effect (from data) |
|---|---|---|---|
| Support Chinook (x-4) | `WeaponDefinitions/HeliPilotAircraft/Redeploy.weapon` (slot 7) | 60 s | `RedeployTower` — pick up and move a tower (range 90; wiki: "most towers"). |
| Support Chinook (x-4) | `WeaponDefinitions/HeliPilotAircraft/VitalSupplies.weapon` (slot 8) | 60 s | Drops a crate. Task 0: `Collectable` **$1750** (`MoneyRange [1750,1750]`), 10 s, collection radius 50; task 1 (lives crate, `LivesRange [50, 75]`) starts disabled. Each crate's `ChangeSubtaskEnabled` swaps which one is enabled → the drops **alternate cash / lives / cash …** (inferred). |

## 6. Special mechanics & quirks (bot-relevant)

- The placed `HeliPilot` is a helipad (38 × 38 rectangle, `UseRadiusPlacement: false`, `BaseCost 1200`, `RankToUnlock 20`); it spawns one `HeliPilotAircraft.tower`. All upgrades are `IsAircraftUpgrade`.
- Heli: `AvailableFlightModes [FollowPlayer, LockInPlace, Patrol]`, `InitialFlightMode FollowPlayer` (follows the cursor/tap), `AircraftSpeed 85` (120 with Bigger Jets), `AircraftRadius 120`, `TargetingMode First`, `RotatesToTarget: true`.
- Base weapon `HeliPilot.weapon`: range 125, cooldown 0.35 s, **forward-firing** (`ForwardFiring`), 2 darts (offsets ±10), pierce 2, 1 Piercing, speed 700, CutOffDistance 400.
- Quad Darts: 4 darts. Pursuit: tower `FlightMode = "Pursuit"` (new flight mode that chases bloons — semantics UNKNOWN).
- Razor Rotors (1-3+): slot 1 `AreaOfEffect` r90 / 4 targets, 1 **Plasma** every 0.2 s (pops lead/frozen) around the heli.
- **Apache Dartship** (4-x): main gun −0.25 s (→ 0.1 s); four rocket weapons (slots 2–5) each every 1 s, range 415, homing rocket → AoE r60 / 40 targets, 1 Explosive; machine gun (slot 6) every 0.032 s, range 200, pierce 5, **2 Piercing + MultiLayerDamage**. Quirk: the rocket *file names* don't match their `TargetMode` (`RocketArrayFirst` targets Last, `RocketArrayLast` Close, `RocketArrayClosest` First, `RocketArrayStrongest` Strong).
- Enhanced IFR (x-2): camo.
- Downdraft (x-3): slot 6, `AreaOfEffect` r80, 2 targets, status `MoveToPath` (blows bloons back; `CanHitLead: false`; Lead/MOAB-class immune), `TargetingFilter` skips bloons already under `MoveToPath`; cooldown 0 + fire delay 0.233 s.
- Support Chinook also gives Downdraft +1 target and cooldown −0.25 → `CooldownTime` becomes **−0.25** (interval −0.017 s): the engine presumably clamps to one attack per frame — UNKNOWN (shown as ∞ in section 4).

## 7. Wiki cross-check

Wiki Heli pages are stubs (only descriptions and prices); prices match `UpgradePrices` (900/250/1500/16000, 250/300/1500/7500). Enhanced IFR: camo ✓.

## 8. Raw-field glossary (tower-specific)

- `AvailableFlightModes`, `InitialFlightMode`, `DefaultFlightPath`, `FlightMode` (tower): helicopter movement modes.
- `ForwardFiring` (weapon): shoots along the aircraft's heading rather than aiming (inferred).
- `CanHitLead` (AreaOfEffect): if false, lead bloons are excluded.
- `ChangeSubtaskEnabled` (`ToEnable`, `ToDisable`): toggles sibling tasks of the parent weapon.
- `Collectable` (`MoneyRange`, `LivesRange`, `Duration`, `CollectionRadius`, `MoneyMultiplier`, `LivesMultiplier`): pickup crate.
- `RedeployTower`: pick-up-and-move ability.

## 9. Open questions

- Pursuit flight mode behaviour and heli movement speed units — UNKNOWN.
- Downdraft negative cooldown clamp with Chinook — UNKNOWN.
- Whether VitalSupplies really alternates cash/lives (inferred from `ChangeSubtaskEnabled`) — UNKNOWN in-game.
- Which towers Redeploy can move ("most towers") — not in data.
