# Copy run: the commands (2026-11-26)

Stage 2 of `docs/PLAN_2026-11-26_GENERATE.md`: today's bot plays, the network learns its moves, two correction
rounds, the gate, then self-play (stage 4). Every command below is one call; `P` stands for
`python3 -I "/Users/alex/Documents/Programming Projects/bloonsBot/tools/venv_run.py" "<worktree>"`.
`game_data/` is per worktree: every step runs in the same worktree.

## 0. Freeze

    P tools/net.py freeze --allow-open "<the open rows of docs/league/SELFPLAY_PRECHECK_2026-11-26.md>"

Refused with uncommitted changes in the training files. After it, any change to `bloonsim/`, `tools/net_lib/`,
`tools/ladder_lib/` or the league files stops every command below ("the code differs from the freeze").

## 1. Collect 2,500 games (today's bot)

One `bg.py` run is at most 14 minutes; collect is resumable (a stored game is never played again), so the same
command is started again until 2,500 are stored. No game starts after `--minutes`; a passive game is not started
within 400 s of the 14-minute end; games in flight finish.

    P tools/bg.py start col1 --minutes 14 -- net.py collect --games 2500 --workers 8 --minutes 11 --dir copy
    P tools/bg.py wait col1          (repeat until "BG: exit 0"; then start col2, col3, ... with the same args)

The last line of each chunk: games stored, rows, % rows in rounds 15+, unmapped actions, labels masked of picks,
opponents by name. `--passive` plays only the passive games of the range (they are the longest; run them first on
a separate chunk if the tail of the run is dominated by them).

## 2. Train

    P tools/net.py train --dirs copy --epochs 10 --out copy0.npz

Held out: every game with `g // 48 % 10 == 0` (games 0-47, 480-527, ...); with fewer than 48 games nothing is
left to train on and train stops with that message.

## 3. Correction rounds (twice)

The network plays, the bot shadows it (its moves are the labels):

    P tools/bg.py start cor1 --minutes 14 -- net.py collect --start 5000 --games 5500 --workers 8 --minutes 11 --dir corr1 --weights copy0.npz
    P tools/net.py train --dirs copy,corr1 --epochs 10 --out copy1.npz
    P tools/bg.py start cor2 --minutes 14 -- net.py collect --start 5500 --games 6000 --workers 8 --minutes 11 --dir corr2 --weights copy1.npz
    P tools/net.py train --dirs copy,corr1,corr2 --epochs 10 --out copy2.npz

(game numbers past the bot's own keep the schedule's maps / opponents fresh and the held-out rule the same.)

## 4. Gate

    P tools/bg.py start gate --minutes 14 -- net.py gate --weights copy2.npz --workers 8 --minutes 11

Resumable; repeat until the line `gate: PASS|FAIL ... games both played 422 of 422`. 422 games per player: 10
passive, 52 real league (13 scripts x 2 maps x 2 cells), 360 seed (9 scripts x 10 maps x 4 cells); each game is
played for both players before the next.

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

2,500 games by the schedule: 52 passive (1 in 48), about 816 real league (every third), about 1,632 seed. With
46 s seed, 320 s real (half eco at about 500 s, half rush at about 140 s) and 600 s passive: 1,632 x 46 + 816 x
320 + 52 x 600 = about 367,000 process-seconds, **about 12.7 hours on 8 processes** (more if 8 processes run
slower per game than 2). The real league is 70% of that time. A trained network's correction games last as long
as the bot's (the bot thinks at every point), so each correction round of 500 games costs about 2.5 hours.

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
- A check-run gate writes to `gate5_bot_check` / `gate5_<weights>_check`, never the real run's folders.
- A check-run self-play updates every 2 games and plays one check game of each kind.
