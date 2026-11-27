# Copy run: the commands (2026-11-26)

Stage 2 of `docs/PLAN_2026-11-26_GENERATE.md`: today's bot plays, the network learns its moves, two correction
rounds, the gate, then self-play (stage 4). Every command below is one call; `P` stands for
`python3 -I "/Users/alex/Documents/Programming Projects/bloonsBot/tools/venv_run.py" "<worktree>"`.
`game_data/` is per worktree: every step runs in the same worktree.

## 0. Freeze

    P tools/net.py freeze --allow-open "<the open rows of docs/league/SELFPLAY_PRECHECK_2026-11-26.md>"

Refused with uncommitted changes in the training files. After it, any change to `bloonsim/`, `tools/net_lib/`,
`tools/ladder_lib/` or the league files stops every command below ("the code differs from the freeze").

## 1. Collect 1,500 games (today's bot)

The schedule (`net_lib.data.MIX`), in every block of 100 games by `g % 100`: 3 passive (to round 30), 4 real-league
economy scripts (`eco_*`, 6 of them), 18 real-league rushers (`rush_*`, 7), 75 seed scripts (9); within a kind the
opponent, then the plan map, then the arena seed (slot, side) rotate. 1,500 games: passive 45, eco 60, rush 270,
seed 1,125.

One `bg.py` run is at most 14 minutes; collect is resumable (a stored game is never played again), so the same
command is started again until 1,500 are stored. Each chunk plays the longest kinds first (passive, eco, rush,
seed); no game starts after `--minutes`, or with less than 1.3 times its kind's seconds (`data.SECONDS`) left of
the 830 s; a game cut at the limit stores nothing and is played by the next chunk. Each chunk prints first the
games still to play by kind and their estimate.

    P tools/bg.py start col1 --minutes 14 -- net.py collect --games 1500 --workers 8 --minutes 11 --dir copy
    P tools/bg.py wait col1          (repeat until "BG: exit 0"; then start col2, col3, ... with the same args)

The last line of each chunk: games stored, rows, % rows in rounds 15+, unmapped actions, labels masked of picks,
opponents by name.

## 2. Train

    P tools/net.py train --dirs copy --epochs 10 --out copy0.npz

Held out: every tenth game of each kind (`data.held_out`); train stops when no game is left to train on.

## 3. Correction rounds (twice, 250 games each, the same mix)

The network plays, the bot shadows it (its moves are the labels):

    P tools/bg.py start cor1 --minutes 14 -- net.py collect --start 1500 --games 1750 --workers 8 --minutes 11 --dir corr1 --weights copy0.npz
    P tools/net.py train --dirs copy,corr1 --epochs 10 --out copy1.npz
    P tools/bg.py start cor2 --minutes 14 -- net.py collect --start 1750 --games 2000 --workers 8 --minutes 11 --dir corr2 --weights copy1.npz
    P tools/net.py train --dirs copy,corr1,corr2 --epochs 10 --out copy2.npz

Games 1500-1749: passive 9, eco 12, rush 54, seed 175 (games 1750-1999 the same).

## 4. Gate

    P tools/bg.py start gate --minutes 14 -- net.py gate --weights copy2.npz --workers 8 --minutes 11

Resumable; repeat until the line `gate: PASS|FAIL ... games both played 120 of 120`. 120 games per player
(folders `gate6_*`): 4 passive, 26 real league (13 scripts x 2 maps), 90 seed (9 scripts x 5 maps x 2 cells), in
that order; each game is played for both players before the next.

## 5. Self-play

    P tools/bg.py start sp1 --minutes 14 -- net.py selfplay --run copy2 --weights copy2.npz --minutes 13 --workers 8

The same command again goes on from `game_data/net/runs/copy2/state.pkl` (`--weights` is then ignored). Checks
every 20 minutes of training; the first check runs at the start and needs `1.5 x` its last duration (300 s when
unknown) before the end, else the run ends at once.

## Measured (check runs, 2026-11-26, 2 processes, `--no-freeze`)

| opponent group | games | seconds per game (one process) |
|---|---|---|
| seed scripts (pro_duekucb, pink4; to rounds 7-8) | 8 | 6.6-58, mean 46 |
| real league, rush (rush_super, to round 15) | 1 | 124 |
| real league, eco (eco_super, to round 21) | 1 | 518 |
| real league, eco_sub_app | 1 | over 470 (stopped) |
| passive (to round 30) | 0 | not measured (2-minute cap); the code's note: 95-550 s on 8 processes |
| correction games (untrained network, dies in rounds 3-4) | 10 | 0.2-0.6 |

Passive, measured in the gate check: today's bot against the passive opponent to round 30, about 700 s (5
processes running).

Estimate with `data.SECONDS` (seed 46, rush 140, eco 520, passive 700 s):

| step | games | process-seconds | on 8 processes |
|---|---|---|---|
| collect | 1,500 (45 / 60 / 270 / 1,125) | 31,500 + 31,200 + 37,800 + 51,750 = 152,250 | 5.3 h |
| each correction round | 250 (9 / 12 / 54 / 175) | 28,150 | 1.0 h (less while the network dies early) |
| gate, both players | 2 x 120 | 2 x 15,140 = 30,280 | 1.05 h |

Copy stage in all: about 8.5 hours on 8 processes, plus training (seconds to minutes). The estimate is from 2-5
processes; 8 may run slower per game. A passive game starts only in the first 60 s of a chunk (770 s needed): a
passive game over 830 s on 8 processes would be cut every chunk (watch for passive games never stored).

## Stop rules

- Any `crash` line in a collect log, or `errors` in stored games above 1%: stop, fix, re-freeze, start again.
- `label masked` above 1% of picks or `unmapped actions` above 1% of rows at any chunk: stop.
- An opponent group missing from the chunk's opponent list (no real-league or no passive game where the schedule
  has them): stop.
- The code differs from the freeze: every command refuses; nothing runs on changed code.
- Train: held-out accuracy on the bot's own games under that of the train set by more than 10 points: more games
  before the correction rounds.
- Gate FAIL after the second correction round: the plan's fallback (one more round on more games).
- Self-play: `errors` in a CHECK line, or entropy at 0 / KL above 0.05 for 10 updates in a row: stop the run.

## Check-run notes

- `--no-freeze` caps every command at 20 games and 2 minutes and signs its output unusable; `train` and `gate`
  need `--minutes 2` with it (the default 12.5 is refused).
- A check-run gate writes to `gate6_bot_check` / `gate6_<weights>_check`, never the real run's folders.
- `tools/net.py shadow --no-freeze --minutes 2 --start G`: bot game G with a shadow bot beside it (the shadow's
  first label at each point against the bot's); with `--weights W`: correction game G, per point the shadow's
  thinks, forks and actions.
- A check-run self-play updates every 2 games and plays one check game of each kind.
