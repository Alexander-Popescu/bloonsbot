# 03 Per-map playbooks

Each of the 66 maps gets a **playbook**: a precomputed base strategy (placements, build order, timings, micro) for each viable loadout. At runtime the planner follows the playbook by default and departs from it when the analyzers demand (`06`).

## What a playbook contains

```yaml
map: park
side_assets: { left: research/maps/masks/park_left.png, right: ... }
map_class: { length: medium, paths: 1, water: pond, chokepoints: [...] }
loadouts_ranked: [ [Bloonchipper, BananaFarm, MonkeyApprentice], ... ]
spots:                       # named, precomputed, placement-valid positions
  chipper_A:  { xy: [x, y], covers_path_units: 412, segments: [s3, s4], first_contact_s: 2.1 }
  wizard_A:   { xy: [...], ... }
  farm_1..8:  { xy: [...], safe: true, click_cost: low }     # out of the way, clustered for collection
  rhs_exit:   { path_t: 0.93 }                              # where Red Hot Spikes go
build_order:                 # baseline sequence; each step has a trigger and a deadline
  - { at: "R1 start", do: place, tower: Bloonchipper, spot: chipper_A }
  - { at: "cash>=X",  do: upgrade, spot: chipper_A, path: [1,0] }
  - { by: "R12",      do: ensure, capability: camo }
  ...
eco_plan: { sends_by_round: {...}, farm_from_round: N, bank_vs_bananas: ... }
micro: { banana_click_route: [...], farm_upgrade_timing: "T-0.3 s before round start" }
checkpoints: { R13: { must_hold: "max affordable rush (see 04)" }, ... }
```

## How playbooks are generated (offline pipeline)

1. **Geometry.** Decode the masks for both sides (`tools/decode_mask.py`). For every candidate centre, record:
   - placement validity per tower footprint and land/water;
   - the length of path inside each tower's range;
   - the number of path passes (re-entries);
   - time from bloon spawn to first contact.
2. **Candidate spots.** Pick, per tower type, the top-k spots by path coverage, weighted toward early-path coverage for MOAB killers (see selective popping in `07`). Keep spots spread so towers don't block each other (overlap rule in `research/maps/placement.md`).
3. **Farm spots.** Valid land spots away from the best defense spots. Clustered so banana collection takes the fewest, shortest cursor moves.
4. **Map class.** Short vs long (red travel time from `research/maps/_index.md`), number of routes, water share, chokepoints. This filters the loadout ranking.
5. **Build-order search.** For each loadout, search placement/upgrade sequences in the simulator against:
   - natural rounds;
   - the rush calendar at the opponent's maximum affordable rush.

   Objective: maximise economy (income + farm value) at each checkpoint while every checkpoint is held.
6. **Tuning.** Self-play and adversarial rush search (`08`) refine timings and thresholds.
7. **Storage.** `playbooks/<map>.yaml`, versioned with the game data hash. They're regenerated when `data.jet` changes.

## Map-type defaults (until trained)

| Map class | Default lean |
|---|---|
| Short paths (low red travel time) | Stronger early defense, less early eco. Short maps favour Heli–Farm–Ice and early pressure (`research/strategy/meta_loadouts.md`) |
| Long paths | Greedier eco and farms. Long maps give reaction time, so the reactive reserve can be smaller |
| Multiple routes | Defense must cover each route or a merge point; the threat analyzer runs per route |
| Water-heavy | Include water towers (Buccaneer, Sub) only when land spots with coverage are scarce |

## Dynamic layer on top of a playbook

A playbook is a default, never a script. The planner changes it when:
- the threat analyzer reports a checkpoint not held → defense steps are pulled forward;
- the opportunity analyzer finds a knockout → eco is paused and the attack is executed;
- the opponent deviates from expected play (heavy eco, early farms, selling) → the reaction table in `06` applies;
- perception detects a blocked spot (tower sold or replaced) → the next best precomputed spot is used.
