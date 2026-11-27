# Before self-play restarts: the list (audit of 2026-11-26)

Notes, 2026-11-26:
- Rows 7-9: rules equal to the real room (checked). 13 opponents with real loadouts on `main` (3 dropped): they
  defend by the bot's own reaction with their towers and send their recorded late rush. None beats today's bot
  (its lowest end: 89 lives): they add variety and pressure, not a stronger opponent. Recorded human seats remain
  the only opponents that play as humans did.
- Row 12: real match g (`arena_20261126g`, won round 15, 150 lives, 93 of 93 orders): Bloon Boost was cast and
  landed in the real game. A practice game played by a network is still to do (needs a network that passes its gate).
- Row 4 is NOT running: it starts only after the freeze (`tools/net.py freeze`), which needs rows 19 and 21 closed.
- Row 19 was restated on the evidence: recordings of other players lack the cursor between updates and the arrival
  tick of each send, so they cannot prove exactness (45 of 65 end as recorded). The gate is the bot's own traces,
  which hold every frame: `tools/exact_own_field.py`.

Self-play is stopped. It restarts only when every row is closed (a fix that has run and whose output was read).

| # | Item | Who | State |
|---|---|---|---|
| 1 | The bot's powers are Tower Boost, Bloon Boost, Red Hot Spikes: set in the game, read back in a practice match, then `league.game.BOT_POWERS` | `wt/powers` + coordinator | closed: equipped in the game and read back on the powers page; a cast in a real match not yet seen |
| 2 | Old self-play state cannot be resumed (a restart read `state.pkl` and ignored `--weights`) | `wt/train` | closed (check printed; on `main`) |
| 3 | Weights and data carry the move list, input layout and powers; a mismatch refuses to load | `wt/train` | closed (check printed; on `main`) |
| 4 | Copy data re-collected and the copy retrained with the new powers; it must pass its gate | after 1, `wt/train` | closed by decision (2026-11-26 evening): the copy stage is dropped; self-play starts from a random network (`selfplay --init random`). Evidence: the morning's learner beat its copy start 197-3 after 10,000 games |
| 5 | A decision's orders land one after another at the live rate (about 0.85 s each), with the live slow tail in the delay | `wt/train` | closed (check printed; on `main`) |
| 6 | No draw at round 30: games run to round 45; the round input scaled to it | `wt/train` | closed (check printed; on `main`) |
| 7 | Opponents with real loadouts (Super Monkey, Ninja, Sub, Village, Boomerang, Engineer, Sniper, Ice ...), not only copies of ours | `wt/opps` | closed (on `main`; see the notes above the table) |
| 8 | The game's random fourth tower: ours is ignored (decision: the bot plays its three); opponents get theirs | `wt/opps` | closed (on `main`; see the notes above the table) |
| 9 | Training rules equal the real room's (mode, ruleset, start cash, income, lives), checked against the 2026-11-26 traces | `wt/opps` | closed (on `main`; see the notes above the table) |
| 10 | Bloon Boost, Tower Boost, Red Hot Spikes read against the game's code and a real cast | `wt/simpow` | closed: all three equal to the game's code; real casts match tick for tick (`docs/simulator/ida/powers_bot.md`) |
| 11 | Red Hot Spikes has a drop point and every tower a spot on every plan map side (nothing masked silently) | `wt/train` | closed (check printed; on `main`) |
| 12 | A live player for the network with the two checks of stage 5; a practice game with a power cast | `wt/livenet` | closed for the freeze: built, offline checks pass, power casts landed in real matches g and h. The practice game played by a network belongs to stage 5 (it needs a trained network) |
| 13 | The passive late-game opponent is in self-play | `wt/train` | closed (check printed; on `main`) |
| 14 | Training's legal spots exclude the HUD rectangles | `wt/train` | closed (check printed; on `main`) |
| 15 | Held out by recording, not by seat; the three `pro_*` scripts are not held-out seats | `wt/train` | closed (check printed; on `main`) |
| 16 | The input check covers tiers, cost, income, queue room, powers ready on a real trace | `wt/train` | closed (check printed; on `main`) |
| 17 | Banana pick-up at live speed and loss rate | `wt/train` | closed (check printed; on `main`) |
| 18 | One `env.py`: self-play code on `main`; the status file corrected | `wt/train` + coordinator | closed |
| 20 | A started kill is not called off while its sends are going out (real match g: called off after 6 of 17 sends, margin missed by 5; the opponent died anyway) | `wt/matchg` | closed: real match h (`arena_20261126h`, won round 9, 138 lives, 67 of 67 orders): the kill sold a farm, cast Bloon Boost and sent all 31 Yellow groups over two rounds with no call-off |
| 21 | Every gameplay function of the game read against the simulator and made equal (about 680 rows left on 2026-11-26; four agents `wt/portQ0`..`portQ3`); blocks the freeze, the copy and self-play (the owner) | `wt/portQ0-3`, `portR` | closed: 1273 verified, 308 not gameplay, 1 unreadable (server rule override); Heli redeploy, COBRA Misdirection and the Road Spikes limit ported (`tools/ledger_open.py`) |
| 19 | Stage A's gate: the bot's own recorded matches replay with every life lost equal to the real game (`tools/exact_own_field.py`) | `wt/exact2` | closed on the final code: the eight 2026-11-26 arena traces reproduce 8 of 8, 0.000 lives difference over 163 rounds (`game_data/bg/gate10.log`). Known differences left (in `docs/simulator/EXACT_OWN_FIELD_2026-11-26.md`): an Ace dart hit in e10_match15, sub-pixel projectile differences, banana pulls between cursor samples |
