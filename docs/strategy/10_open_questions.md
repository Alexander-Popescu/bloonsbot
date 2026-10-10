# 10 Open questions that shape the design

Sorted by how much of the design depends on them. Most can be answered by a short Sandbox or Training test.

| # | Question | Affects | How to resolve |
|---|---|---|---|
| 1 | What does the client show about the opponent mid-match: cash, income, queued sends, boosts left? | Precision of the opponent's economy bounds (`04` §1, `05` §1) | Play a private match; inspect the UI; check the binary's opponent-info rendering |
| 2 | Screen-to-mask transform, and which mask file (`_left` / `_right`) is our side | Perception and executor accuracy | Calibrate from known waypoints (`research/maps/placement.md`) |
| 3 | Is the Tower/Bloon Boost cooldown scaled by `PowerCooldownMultiplier` 0.5556 in Boosts Only (30 s raw → 16.7 s)? Do boosts start the match half-charged? | Boost management, reaction model | Sandbox: use a boost, time the cooldown |
| 4 | Which ruleset do the Boosts Only arenas actually use (`FreePowerups_BoostsOnly` or `BoostsOnly` alone)? Are the map skip and the 2 random rolls (4th "lottery" tower) available? | Loadout model (3 vs 4 towers), pre-match choices | Check the arena lobby; check the server room data if needed |
| 5 | Which targeting modes exist per tower? | Selective popping (`07`) | In-game UI, tower data |
| 6 | Banana collection: click radius (data says `CollectionRadius` 50), farmer availability, whether bananas can be auto-collected | Micro, executor load | Sandbox test |
| 7 | Game tick rate; how sub-tick cooldowns behave | Simulator fidelity | Calibration replays |
| 8 | Bank timing: order of interest, deposit and cap; is the +30/+80 income per round cumulative? | Farm-vs-bank decisions | Sandbox over several rounds |
| 9 | Frozen-bloon and other immunity edge cases; upgrade-resolution edge cases (`research/towers/_schema_group_*.md`) | Simulator fidelity | Targeted Sandbox tests |
| 10 | Do Tower Boost and abilities affect aircraft (`ModifyMovingTowers: false`)? | Heli and Ace loadouts | Sandbox |
| 11 | Arena map pool for Boosts Only | Which playbooks to build first | Arena lobby; currently assumed: all 66 maps |
