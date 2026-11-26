# Before self-play restarts: the list (audit of 2026-11-26)

Self-play is stopped. It restarts only when every row is closed (a fix that has run and whose output was read).

| # | Item | Who | State |
|---|---|---|---|
| 1 | The bot's powers are Tower Boost, Bloon Boost, Red Hot Spikes: set in the game, read back in a practice match, then `league.game.BOT_POWERS` | `wt/powers` + coordinator | open |
| 2 | Old self-play state cannot be resumed (a restart read `state.pkl` and ignored `--weights`) | `wt/train` | open |
| 3 | Weights and data carry the move list, input layout and powers; a mismatch refuses to load | `wt/train` | open |
| 4 | Copy data re-collected and the copy retrained with the new powers; it must pass its gate | after 1, `wt/train` | open |
| 5 | A decision's orders land one after another at the live rate (about 0.85 s each), with the live slow tail in the delay | `wt/train` | open |
| 6 | No draw at round 30: games run to round 45; the round input scaled to it | `wt/train` | open |
| 7 | Opponents with real loadouts (Super Monkey, Ninja, Sub, Village, Boomerang, Engineer, Sniper, Ice ...), not only copies of ours | `wt/opps` | open |
| 8 | The game's random fourth tower: ours is ignored (decision: the bot plays its three); opponents get theirs | `wt/opps` | open |
| 9 | Training rules equal the real room's (mode, ruleset, start cash, income, lives), checked against the 2026-11-26 traces | `wt/opps` | open |
| 10 | Bloon Boost, Tower Boost, Red Hot Spikes read against the game's code and a real cast | `wt/simpow` | open |
| 11 | Red Hot Spikes has a drop point and every tower a spot on every plan map side (nothing masked silently) | `wt/train` | open |
| 12 | A live player for the network with the two checks of stage 5; a practice game with a power cast | `wt/livenet` | open |
| 13 | The passive late-game opponent is in self-play | `wt/train` | open |
| 14 | Training's legal spots exclude the HUD rectangles | `wt/train` | open |
| 15 | Held out by recording, not by seat; the three `pro_*` scripts are not held-out seats | `wt/train` | open |
| 16 | The input check covers tiers, cost, income, queue room, powers ready on a real trace | `wt/train` | open |
| 17 | Banana pick-up at live speed and loss rate | `wt/train` | open |
| 18 | One `env.py`: self-play code on `main`; the status file corrected | `wt/train` + coordinator | open |
| 19 | Stage A's own gate: recorded games without a hand-steered tower replay to the recorded result | open: 42 of 65 over all games | open |
