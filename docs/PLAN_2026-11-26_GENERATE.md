# A bot that learns to kill (plan, 2026-11-26)

Nothing here has been started.

## The idea
A small neural network replaces the hand-written rules. It copies today's bot, then improves by playing itself, past
versions of itself and opponents built from recorded humans. Reward: a kill is a win, dying is a loss. Real matches
are the final judge. Goal: more than half of real matches won.

## Rule
A stage ends by passing its gate or, after twice its planned time, by its fallback. The next stage starts only then.
A and B run together; 2 and 3 run together; nothing else overlaps.

## Nothing is redone (the owner, 2026-11-26)
- A long run (collecting games, training the copy, self-play) starts only from a FREEZE: a record of the hash of
  everything it depends on (the simulator, the hand-written bot, what the network sees and does, the opponents, the
  powers). The tools refuse to start without a freeze, and refuse when the code no longer matches it.
- A freeze is made only when every row of `docs/league/SELFPLAY_PRECHECK_2026-11-26.md` above the run is closed and
  no agent is changing a file the run depends on.
- After a freeze, a fault found in a real match is fixed, the freeze is remade, and only the runs downstream of the
  changed file are redone; the fix is listed with what it invalidated.
- No task is started on a part while another task is still changing what it depends on.

## Running unattended (the owner, 2026-11-26: "I leave you by yourself until you finish the whole thing")
- Nobody is asked anything. Gates and fallbacks decide; nothing waits for the owner.
- Commands: only the shapes the rules file lists as auto-accepted (file tools inside the repository; single plain
  `ls` / `head` / `tail` / `grep -n` / `wc -l` / `git -C` commands; scripts under `tools/` through `venv_run.py`).
  Every agent's brief carries that list word for word. A refused command is never retried in another form: the step
  is skipped, written down, and the next step starts. Nothing runs longer than 170 seconds except through
  `tools/bg.py`.
- No installs and no network. The Python environment has numpy, scipy and scikit-learn and no torch: the network
  and its training are written in numpy, and the training code is first checked on a toy problem with a known answer.
- At most 6 agents and 8 processes at once.
- The game is opened only by the coordinator, through one wrapper script under `tools/` around the existing runner
  (practice, arena). It is tried once at the very start; if it is refused, every step that needs the game is
  skipped and listed and the offline stages go on.
- Real matches against people: at most 10 a day, without asking. Two failed launches or match starts in a row stop
  them for that day; any message from the game about the account stops them for good.
- Where the rules file disagrees with this plan (no bot-against-bot game counts; every real match needs a go), this
  plan follows the owner's words of 2026-11-26. The rules file is not edited.
- A second agent watches the work and writes its findings to `game_data/coord/CRITIC.md`.
- Status for the owner in plain words, kept current, and enough for a new session to carry on from:
  `game_data/coord/STATE.md` (stage, its gate's number, what was skipped and why, real matches won).

## Stages

**A. Simulator = the game's logic (target 1 hour).** One agent per item, each reading the game's code in IDA Pro and
writing it into the simulator as the game has it, in both engines; one agent merges them and runs the engine checks
once.
- Measured wrong against real frames: Dartling Gun (+35% pops), Spike Factory (-19%), Engineer sentry (-16%),
  Engineer (-5%).
- Used by recorded players, never compared with real frames: Heli Pilot, COBRA, Monkey Village, Tack Shooter,
  Sniper, Glue Gunner.
- The powers recorded players use.
- Within 4% already, left alone: Apprentice, Chipper, Farm, Ace, Bomb, Sub, Super Monkey, Buccaneer, Boomerang,
  Ninja, Dart.
Gate: every tower within 4% of real frames over at least 50 samples; every power's effect equal to a recorded use
of it. Missing frames are recorded in a practice game with that tower or power; if the game cannot give the bot
that item, a second agent checks the code against the game's line by line instead.
Fallback: an unfinished item keeps its agent in the background, its error is written in the status file, training
uses the tower as it is, and snapshots are rechecked when it is done.

**B. Seeing and acting (half a day).**
1. From the 20 recorded real losses: every moment the bot's picture differed from the recording, and every order
   that failed, was refused or was confirmed later than 1.5 seconds, with counts.
2. Each match replayed through today's code; each fault marked fixed or still happening; the open ones fixed.
3. In the game: one practice game (every kind of order lands and is confirmed within 1.5 seconds; the towers and
   powers the game gives the bot are read, and the trained set is whatever the game gives), then two real matches
   played by today's bot and checked afterwards against their recordings (every rush noticed within 1 second; the
   bot's picture matched).
Gate: no open fault; the live checks pass.
Fallback: a fault that cannot be fixed is written in the status file with its count; the stages go on.

**0. Speed (half a day).** Games to round 20 by a player that picks random legal moves after a calculation the size
of the network's, through the code the network will use. Gate: 2 games a second per core (the engine alone needs
0.1-0.5 seconds for such a game, so more is not possible); that is about 1.4 million games a day on 8 cores.
Fallback: the reading of the game state is moved into the compiled engine; if still under 0.5, the network decides
every 3 seconds and training is sized to the speed there is.

**1. What the network sees and does (1 day).**
- Sees about 150 numbers, computed by one function from the simulator's state, which live is the state read from
  the game: round and time in it; cash, income and lives of both (his cash 2 seconds late); for each tower type how
  many each player has, their upgrade levels and their total cost; bloon strength on each of 8 stretches of our
  track and whether camo, lead, regrow or MOAB-class is among them; room in the send queue; which powers are ready;
  the map as numbers (track length; track covered from the next free spot of each tower type).
- Does one of about 35 moves each second: wait; place one of our towers at its next best spot; upgrade either path
  of the strongest or of the weakest tower of each type; sell a farm; send one of the bloon sets on sale; all-in
  (plain, camo or regrow); use one of our powers. Impossible moves are masked. A move lands 0.5-1.5 seconds later.
Gate: on the recorded real matches the numbers match the recording's own cash, lives, round and towers; and at least
95% of today's bot's actions in 200 games map onto one of the moves.
Fallback: a number that does not match is taken out; a kind of action that does not map gets a move.

**2. Copy today's bot: DROPPED 2026-11-26 evening** (decision of the coordinator after the owner's "what is all
this before training"): the morning's self-play learner beat its copy start 197-3 after 10,000 games, and the copy
would have cost hours. Self-play starts from a random network with the early lives bonus (stage 4). The text below
is kept for the record; the copy's code stays (`tools/net.py collect / train / shadow / gate`).

**2 RESTORED 2026-11-26 23:20, small.** Three self-play runs from a random network (about 34,000 games) beat the
scripted opponents (32 kills, 0 deaths of 36) and lost every one of about 1,500 games against today's bot, dying in
rounds 11-12 with no trend, also with the death-timing reward and 10% bot games, and 8 of 8 with stage 5's checks.
So the run starts from a copy: 400 of the bot's games (7 seed scripts to 3 real-league rushers), one training, no
correction rounds; its test is the bot check at the start of self-play (`selfplay --weights`).

**2 (as first written). Copy today's bot (1 day).** Today's bot plays 5,000 games, first against the scripted rushers, then also
against the human opponents of stage 3 as they become ready; a network of two layers of 256 learns its moves;
twice, the network plays and is corrected on the positions it reaches.
Gate: against the scripted rushers it dies no more often than today's bot and keeps within 5 lives of it on
average; then 5 real matches to see that it runs (a fault there is fixed as in stage B before going on).
Fallback: one more round on 10,000 games, then it goes on as it is.

**3. Human opponents (half a day).** Each of the 87 recorded player seats and each of the bot's 31 real opponents
becomes an opponent on its own map that plays its recorded towers and sends and adds its recorded defence when
rushed. A game against one ends at the last round of its recording (alive then = a draw), so nothing is gained by
waiting for the recording to run out. Set aside and never trained against: the 20 opponents the bot really lost
to, and one fifth of the rest.
Gate: a recording replayed with both players scripted ends with the same player dead, within 2 rounds.
Fallback: an opponent whose recording does not replay that way, or whose map the bot has no tower spots for, is
dropped; the others are used.

**4. Self-play (2-4 days of compute).** Standard method (PPO). Each game's opponent: half the current network, a
fifth past versions, a fifth human opponents, a tenth the scripted rushers. Reward +1 kill, -1 death, 0 at round 30,
plus lives taken minus lives lost divided by 150 during the first quarter of training only.
Checks every 4 hours: the set-aside opponents (kills, deaths); today's bot head to head.
Gate for a candidate: on the set-aside opponents no more deaths than the last candidate and more kills (equal
kills: more lives left); the first is compared with the copy. And against today's bot at least two wins for every
loss, draws left out.
Fallback: at 4 days (1 day for a later candidate) the best snapshot on the set-aside opponents is the candidate if
it beats the copy there (for a later candidate: the last candidate); otherwise the copy (the last candidate) goes
on to stage 5.

**5. Play.** The network's move is played, except: an all-in is sent only when the existing kill check says he
dies, and when the existing defence check says we die within the round and has an answer, that answer is played.
Real matches are used only to find and fix bugs and wrong behaviour, never to measure a win rate (the owner,
2026-11-26). A candidate that passes stage 4's gate becomes the live bot and plays a real match; its record is
read, every fault and wrong decision is fixed (in the code, or by adding that opponent to training), and the next
match is played only when there is a fix to check. Every real loss is replayed and added to the training opponents.
The work ends when three candidates in a row pass stage 4's gate with no fault left open from their real matches;
the last one stays the live bot and a report is written in the status file.

## If something goes wrong
| Problem | Shows as | What is done |
|---|---|---|
| Beats only itself | Self-play score up, set-aside score flat | Only the set-aside checks and real matches promote |
| Exploits opponents that react too little | Set-aside score up, real matches flat | Real matches decide; each real loss joins training |
| Goes in circles | Check scores fall twice running | Back to the last good snapshot, more past versions |
| Learns nothing | After 100,000 games it does not win 55 of every 100 decided games against its copy | The early reward is changed once; if that fails, the copy with stage 5's two checks goes on to its 30 real matches |
| Never attacks | Under a fifth of wins are kills | Scripted opponents that only build economy and kill late get a tenth of games, taken from the games against itself |
| Simulator and game disagree in a real match | The forecast differs from what happened | That code is redone from the game's code at once; snapshots are rechecked |
| A new method is proposed mid-way | | Not allowed |

## What cannot be known before running
Whether self-play improves on the copy (about even odds first time), and whether beating recorded humans means
beating live ones. Stage 4's gate and stage 5's 30 matches answer these.

## Time
About 6 days to the first candidate; each later candidate about 1 day of training plus its real matches and fixes.
Today's bot stays live until a candidate passes stage 4's gate.
