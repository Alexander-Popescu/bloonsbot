# League design for M0 and M1 (2026-11-12)

Specification: `docs/PLAN_2026-11-12_LEAGUE.md` §3, §4, §5.1-5.3, §7. This file is what implementers build from.
Marks: **[read]** = seen in the code; **[estimate]** = not measured; **[unverified]** = could not be settled by
reading, see §11. Nothing here was run.

## 1. Module layout

New package `bloonsim/league/`. All league data lives under `game_data/league/` (git-ignored, main checkout only).

| file | public functions |
|---|---|
| `paths.py` | `league_dir() -> Path` (main checkout's `game_data/league`, found with `trace.dataset.repo_roots`); constants `POOL, QUEUE, VERSIONS, GAMES, LOGS, POSITIONS, REFERENCE, CHAMPION, HISTORY, REPORT, CORES` |
| `stats.py` | the archived file unchanged (`wilson, elo, WDL, rate, SPRT, quantiles, fmt_*`) plus `pair_wdl(base: Sequence[float], variant: Sequence[float]) -> WDL` and `bot_score(winner, reason, lives, bot) -> tuple[float, bool]` copied from the archived harness (lines 1262 and 797) |
| `pool.py` | `build_pool(dataset: Path | None = None) -> dict`; `load_pool() -> dict`; `schedule(pool: dict) -> list[dict]` (fixtures); `fixture(pool, fid: str) -> dict`; `main(argv)` |
| `bots.py` | `TIERS`; `make_bot(kind: str, gd, towers, tier: str, seed: int, params: dict, sink) -> Player`; `LeagueTablesPlayer(TablesPlayer)`; `step_forks(runner, max_forks: int) -> dict` |
| `row.py` | `SCHEMA = "league-game/1"`; `Sampler`; `ForecastSink`; `build_row(...) -> dict`; `append_row(path, row)`; `read_rows(path) -> list[dict]` |
| `game.py` | `run_game(fixture: dict, version: dict, tier: str, log_dir: Path | None) -> dict`; `main(argv)` (subcommand `game`) |
| `version.py` | `make_version(name, worktree, bot, params_path) -> dict`; `load_version(vid) -> dict`; `save_version(v)`; `worktree_ok(v) -> str | None` |
| `queue.py` | `submit(v: dict, baseline: bool = False) -> Path`; `pending() -> list[dict]`; `main_submit(argv)`; `main_status(argv)` |
| `verdict.py` | `paired(champ_rows, chal_rows, tier) -> dict`; `scorecard_ok(champ_rows, chal_rows) -> tuple[bool, list[str]]`; `promote(v, verdict)` |
| `runner.py` | `run(cores: int | None, once: bool = False)`; `throughput(tier, games, cores) -> dict`; `main(argv)` |
| `reference.py` | `build_reference(dataset: Path | None = None) -> dict`; `load_reference() -> dict`; `board_value(gd, towers) -> float`; `main(argv)` |
| `report.py` | `write_report() -> Path`; `main(argv)` |
| M1: `takeover.py` | `build_positions(workers: int)`; `run_position(pos: dict, version: dict, tier: str) -> dict`; `position_stage(champ, chal) -> dict`; `main(argv)` |
| M1: `scorecard.py` | `lines_of(row: dict) -> dict`; `card(rows, reference, split="all") -> list[dict]` |
| M1: `losses.py` | `label(row: dict, reference: dict) -> dict` |
| M1: `ledger.py` | `read_ledger() -> list[dict]` (parses `docs/RESULTS.md`) |

Tools: `tools/league.py` is only a dispatcher: `SUBCOMMANDS = {"run": "runner:main", "submit": "queue:main_submit",
"status": "queue:main_status", "report": "report:main", "reference": "reference:main", "pool": "pool:main",
"game": "game:main", "throughput": "runner:main", "takeover": "takeover:main"}`, imported lazily; a missing module
prints "not built yet" and exits 3. `tools/smoke.py`: the plan §6 check (import `bloonsim`; one fast game on the
first fixture with the working tree as the version; `live.loop replay` started on the newest session; exit 0 / 1).

Archive: `git mv archive/eval_harness/bloonsim/eval/stats.py bloonsim/league/stats.py`. Everything else stays
archived: `harness.py` (tied to deleted `decision.*` modules and the C++ match pool), `players.py` (its `Recorder`
is replaced by `row.Sampler`), `exploit.py`, `exploiters*`, `killfinder.py`, `mixture.py`, `mixtures/`, `noise.py`,
`evaluate.py`, `diagnose_game.py`. `bloonsim/players/pro.py` is already live **[read]** and is used unchanged.

## 2. Pool

**Seats** (`pool.build_pool`, written to `pool/pool.json`). A record enters when all hold **[read: all these
functions exist]**:

1. `trace.propos.select_records(load_matches(ds), "pro")` (285 records; rooms ZOMG 98, BFB_Club 92, BFB 86,
   tournament 7, boss 1, ZOMG_Club 1), not in `dataset_tables.duplicates`;
2. `dataset_tables.sends_attributed(rec)` (drops Play With Fire), `mode == "Arena"`, ruleset `Default` or
   `FreePowerups_BoostsOnly`;
3. `inputs/<id>.json` loads with placement-ordinal refs (`dataset.load_inputs`);
4. `result.ended == "lives"`, or `result.final_round >= 10` (an early surrender is not a strong seat);
5. fidelity: `positions_v6/_index.json` entry with `fidelity_ok_rows / rows >= MIN_SEAT_FIDELITY` (0.4).

A seat (record, slot) enters when its towers (`players.pro.record_slot`, lottery tower dropped) are all in
`fast.bridge.native_tower_types()`. Seat row: `{seat: "<match_id>/<slot>", match_id, slot, map, side, towers,
powers, mode, ruleset, room, won: true|false|null, final_round, last_tick, fidelity, weight}`; `weight` 2 for a
winner's seat, else 1; `last_tick` = the seat's last input tick.

**One game.** `MatchConfig(map_name=rec.map, map_sides=tuple(rec.sides), mode, ruleset, seed, loadouts,
visibility=visibility_preset("memory"), max_ticks=last_tick + 600)`. The pro keeps his recorded slot and side; the
bot takes the other slot, so the bot's side is fixed by the seat (no side swap, no mirrored spots). Pro: his
recorded towers and `powers_sim`, `ProReplayPlayer(dataset=, match_id=, slot=, gd=)`, every tick, no delay. Bot:
towers `loadout.loadouts.best_for_map(map)["towers"]` (manual-aim towers banned by default), else
`DartMonkey,TackTower,BombTower`; powers `TowerPower_Boost, BloonPower_Boost, TrackPower_RedHotSpikes` unless the
rules force a set; `reaction_delay_ticks = 9` (the live 0.15 s). GameData: `load_game_data(None, mode, ruleset)`.
Result: bot win / loss by lives; at `max_ticks` adjudicated by lives (`stats.bot_score`), equal lives = draw.

**Schedule.** A fixture is `{fid: "<match_id>/<slot>#<k>", seat, seed}`, `k` in `0..weight-1`, `seed = int(sha1(fid)
[:8], 16)`. The schedule is every fixture sorted by `sha1(fid)`. It is deterministic, any prefix is a spread sample
of maps and rooms, and new records do not reorder old fixtures. An early verdict uses the prefix; the champion's
rows for a prefix are reused by every challenger.

**Size [estimate].** About 250 records pass, about 480 seats, about 700 fixtures. The 285 records spread over about
40 maps (22 distinct maps in the first 38 index rows), so a typical map has 4-8 records and only a handful of maps
exceed 10. `tools/league.py pool` prints the count per map, room and ruleset.

## 3. The game row (`games/<version id>/<tier>.jsonl`, one line per game)

| field | type | read from |
|---|---|---|
| `schema` | str | `row.SCHEMA` |
| `version`, `commit`, `params_sha256`, `bot` | str | the version file (§5) |
| `fid`, `seat`, `opp_kind` ("pro_recorded") | str | fixture |
| `map`, `bot_side`, `mode`, `ruleset`, `seed`, `tier` | str / int | fixture, `MatchConfig` |
| `bot_towers`, `opp_towers` | list[str] | loadouts |
| `result` ("win" / "loss" / "draw"), `score`, `adjudicated` | str, float, bool | `stats.bot_score(match.result...)` |
| `reason`, `end_round`, `end_tick`, `lives` [bot, opp] | | `MatchResult`, `ms.players[i].lives` |
| `digest` | str | `match.digest()`; equal digests = exact replay |
| `rounds` | list of per-round rows, below | `row.Sampler` |
| `actions` | list `[tick, type, what, a, b, ok]` | `match.action_log` (bot, no collect clicks); `ok` from `ACTION_REJECTED` events |
| `counts` | `{decisions, held_back, refused, refused_by, sells, rebuys, bananas_collected, bananas_missed, banana_value_missed}` | `player.decisions`, `player.held_back`; events `ACTION_REJECTED`, `TOWER_SOLD`, `COLLECTED`, `COLLECTABLE_EXPIRED` in `ms.events.events` |
| `fc` | list `[tick, round, lives_bot, lives_opp, cash, p_death_now, p_death_1, p_death_2, kind, how, id, held, p_kill, kill_frac, cost]` | each `tables/1` record: `hold.p_death_expected`, `decision.kind/how/id/p3`, `held_back`, `lives`, `cash` |
| `opp_stats` | dict | `ProReplayPlayer.stats()` |
| `forks`, `wall_s` | int, float | `player.report()["forks_run"]`; wall is information only |
| `log` | str or null | path of the full decision log, kept for a loss or crash |
| `crash` | str or null | exception type, message, last 600 characters of the traceback; a crash is `result: "loss"` |

Per-round row, both seats (`b_` bot, `o_` opponent), taken at the last sample of each round: `r`, `tick`,
`b_lives`, `b_cash`, `b_income`, `b_farms`, `b_farm_tiers`, `b_def_value`, `b_towers`, `b_upgrades`, `b_sent`
(cash paid for sends this round), `b_eco_sent` (the part that raised income), `b_lost` (lives lost this round),
`b_banks`, `b_withdrawn`, and the same `o_` fields. `Sampler.sample(ms)` is called every 60 ticks by the game loop:
cash / income / lives from `ms.players[i]`; towers from `trace.diff.listed_sim_towers(ms.sides[i])` (type,
`upgrade_seq`); farms = `BananaFarm`; `def_value = reference.board_value` (game-data prices, the measure
`tools/build_defence_curve.py` uses) over non-eco towers; sends from `SEND_PURCHASED` events; banks from
`BANK_WITHDRAWN`.

A re-buy is a `PlaceTower` within 30 px of a tower of the same type sold earlier in the game. The search bot writes
`fc: []` at M0 (§11.9).

## 4. Budget tiers

`bots.TIERS = {"fast": {"forks": 40, "workers": 2, "search_forks": 24}, "full": {"forks": 180, "workers": 4,
"search_forks": 150}}`. Numbers are **[estimate]**: 180 is one second of the measured 179 forks/s lab rate; M0
sets them from the throughput run.

**Counted forks for the table player.** Today the headless budget is seconds (`LabRunner.step(budget_s)` stops on
`time.perf_counter()` **[read]**), so a game does not replay. `bots.step_forks(runner, max_forks)` replaces it
without touching `decision_core`: apply `runner.apply_pending()`; then repeat: `scheduler.run_once(1)` (dispatch
one job), then `scheduler.run_once(0)` with a 2 ms sleep until `stats()["running"] == 0`; stop when the queue is
empty or `forks_run` has grown by `max_forks`. One job is in flight at a time, jobs leave the queue by (priority,
sequence), priorities are computed from ticks, and a fork's record is a pure function of base and job
(`fork/pool.py` docstring), so the rows present at each decision depend only on the count. The pool's workers run
the forks inside one job in parallel. `LeagueTablesPlayer._new_runner` calls the parent and sets `self.runner.step
= lambda budget_s: step_forks(self.runner, self.fork_budget)`; it is built with `background=False,
lab_budget_s=1.0`.

**Search player.** `RootPlayer(gd, workers=W, towers=, seed=, budget=Budget(forks=search_forks, wall_s=1e9))`.

**What blocks exact replay today:**

1. the timed lab step (fixed above);
2. `decision_core/rules.py` line 800: `random.randint` / `random.uniform` for the spike timing, unseeded (M0 core
   work in `wt/m0-core`; it must draw from `random.Random(player seed)`);
3. the search core's wall deadline (`search/evaluate.py` `fork_batch`, `tick_cap_for`); `wall_s=1e9` should stop it
   binding **[unverified]**;
4. `lab/defence.py` and `lab/offence.py` read the clock; by the 3cca2812 commit message only for reported timings
   **[unverified]**.

The check is part of `throughput`: the first fixture is played twice and the two `digest` values compared; a
mismatch is printed as `REPLAY MISMATCH` and written to `throughput.json`.

**Parallel games.** `slots = cores // TIERS[tier]["workers"]`. `cores` is read before every batch from
`game_data/league/cores` (one integer; absent: `os.cpu_count() - 4`; `0` pauses the league, used during a live
match). The run process calls `os.nice(15)` once; game subprocesses inherit it.

**Measuring games per hour:**
`python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/league.py throughput --tier fast --games 8 --cores 8`
plays the first 8 fixtures with the champion (or `--version ID`) and prints and appends to `throughput.json`:
games per hour, mean forks and wall per game, replay check.

## 5. Versions and the queue

**Version** (`versions/<id>.json`): `{id, name, worktree, commit, bot: "tables" | "search", params, params_sha256,
parent, baseline, status, stage, verdict}`. `id = <name>-<commit[:7]>-<params_sha256[:8]>`. `worktree` is the repo
root or a folder under `wt/`. `params` is `{"core": {RuleCoreV2 field: value}, "runner_kw": {...}}`; the game
builds `RuleCoreV2(**params["core"])` and passes `runner_kw` to `TablesPlayer`; an unknown field raises, which is a
crash row. `{}` = the code's defaults.

**Submit:** `tools/league.py submit --name N --worktree PATH [--bot tables] [--params FILE] [--baseline]`. It
refuses a worktree with uncommitted changes (`git status --porcelain`), reads `git rev-parse HEAD`, builds the
engine there when `bloonsim/_cfull*.so` is missing (`venv_run.py <worktree> tools/build_core.py`; worktrees do not
carry it **[read]**), writes the version file and `queue/<UTC stamp>-<id>.json` (`{"id": ...}`).

**Run:** `tools/league.py run [--cores N] [--once]`. All state is on disk; the loop is:

1. read `cores`; at 0 sleep 30 s;
2. no `champion.json`: every queued `baseline` version plays the first 40 fast fixtures; the best score (ties:
   `tables`) is written as champion 0;
3. else take the oldest queue file; its stages run in order position, fast, full (§6);
4. for the stage's next 8 fixtures, list the missing rows of champion and challenger, and run them, `slots` at a
   time, each as `subprocess.Popen(["python3", "-I", "<main>/tools/venv_run.py", "<version worktree>",
   "tools/league.py", "game", "--fid", fid, "--version", id, "--tier", tier])` with a timeout (fast 20 min, full
   60 min; a timeout is a crash row written by the runner). The game process appends its own row;
5. after each batch compute the verdict; on a decision update the version file, delete the queue file, go to 1;
6. empty queue: extend the champion's fast rows along the schedule (this fills the report), 8 at a time.

Before each batch `version.worktree_ok` checks the worktree is still at `commit` and clean; if not, status
`stale` and the queue file is removed. Three crash rows in a version's first three games: status `broken`,
dropped. A restart loses only games in flight: a fixture with a row is never replayed.

## 6. Verdict

Stages, in order; a challenger leaves at the first failure.

1. **Position** (M1; before `takeover.py` exists the stage passes). Champion and challenger each play the fixed
   60 takeover positions (§8). Fail when the challenger's count of "at least as well as the pro" is more than 2
   below the champion's, or it dies in more than 1 position where the champion lived.
2. **Fast.** `stats.pair_wdl` over common fixtures (pair win = challenger scored more on the same fixture), then
   `SPRT(elo0=0, elo1=100, alpha=0.10, beta=0.10).decide`, tested after every batch of 8 pairs from 16 pairs on.
   `H1` passes, `H0` drops, 120 pairs without a decision drops.
3. **Full.** The same with `SPRT(0, 100, 0.05, 0.05)`, from 12 pairs, cap 60 pairs.
4. **Scorecard** (M1; passes before `scorecard.py` exists). For each line with at least 20 games on both sides,
   `d` = distance outside the winners' p25-p75 on the worse side, in band widths. Fail when any `d_challenger >
   d_champion + 0.25`.

**Promotion:** `champion.json = {id, commit, worktree, bot, params, params_sha256, promoted_at, previous, verdict}`
and one line in `history.jsonl`. The league never merges; the coordinator does.

## 7. Reference and scorecard

Source **[read]**: winner seats (`result.winner == slot`) of the pool's records; their per-decision rows in
`positions_v6/<match>.jsonl` with `fidelity.ok` (fields `boards, cash, income, lives, round, bank, farm_rate`),
and the v6 records (`trace.positions.load_records`) for `actions`, `sends`, `lives`, `rounds`, `bananas`. A round's
value is the seat's last such row of that round.

`reference.json`: `{version, dataset: {manifest_sha256, records, winner_seats}, better: {line: "high" | "low" |
"none"}, splits: {"all" | "map:<name>" | "family:farm" | "family:nofarm": {n, lines: {line: {"<round>": {n, p25,
p50, p75}}}, scalars: {name: {n, p25, p50, p75}}}}}`. Quantiles: `stats.quantiles` (nearest rank). A map split is
written at 10 or more winner seats; a round cell at 8 or more. Loadout family = a `BananaFarm` in the loadout or
not (exact loadouts are too sparse).

| §4.2 line | reference from | game row from |
|---|---|---|
| income | row `income.me` | `b_income` |
| cash earned | cash + priced spend - sell proceeds (`replay.record.cash_deltas`) | the same sum over `actions`, `b_cash` |
| eco spend, income bought | `sends` passing `dataset_tables._is_eco_send`: `cost`, `eco` | `b_eco_sent`, change of `b_income` |
| cash unspent | row `cash.me` | `b_cash` |
| round eco stops (scalar) | last round with an eco send | last `r` with `b_eco_sent > 0` |
| first farm tick (scalar) | first `PlaceTower` `BananaFarm`, minus `tick_offset` | `actions` |
| farm count, tier sum | `boards.me` | `b_farms`, `b_farm_tiers` |
| payback rounds | purchase price / rise of `farm_rate.me` | price / rise of `b_income` share from farms: **not in the row**; see below |
| banks, withdrawals | `bank.me`, `WithdrawBank` actions | `b_banks`, `b_withdrawn` |
| farm sales, re-buys | `SellTower` / later `PlaceTower` of a farm | `actions` |
| bananas collected share | record `bananas` table | `counts.bananas_*` |
| defence value | `board_value(boards.me)` non-eco | `b_def_value` |
| towers, upgrades per tower | `boards.me` | `b_towers`, `b_upgrades` |
| tower types and paths | most common (type, tiers) of the most invested tower, per round | the same from a final-board list added to the row in M1 (`board`) |
| lives lost per round | record `lives` | `b_lost` |
| spend before / after a rush | `dataset_tables.rush_events`, the defender's priced actions 600 ticks before the first send against the window after | `actions` around rounds where `o_sent` is a rush |
| rushes by round, size / income | `rush_events` (`cost`, `income_before`) | `fc` rows of kind `rush` |
| boost use | `ActivatePower` of a `BloonPower_` in the rush window | `actions` |
| lives per dollar, kill share (scalars) | `rush_events` outcome | `o_lost` after a rush / its cost; opponent dead |
| play | §8 | §8 |

**Cannot be computed from the dataset as it is:** the delay to collect a banana (a replay has no spawn times);
recorded board spend (`round_state.board_spent` is null in replay records, so defence value is the rebuilt board
at game-data prices, on high-fidelity rows only: 59 % of rows overall, 45-55 % in rounds 6-30); exact cash earned
(bananas between samples are not seen; the line is approximate and is null where a purchase is unpriced);
farm payback in the game row until the row carries a farm-income field (M1 adds `b_farm_rate` to the sampler).
Per-map ranges will exist for few maps.

## 8. Seat takeover and the play line (M1)

**Positions** (`takeover.build_positions`, cached in `positions/`): for every pool seat, the v6 rows at round
starts with `fidelity.ok`, round 3 or later, whose window end `E` = the start tick of round + 2 (from
`rec["rounds"]`) is before the record's end and is also `fidelity.ok`. Up to 3 per winner seat and 2 per loser
seat, spread with `propos._spread`. Per record one `propos.replay_record(rec, actions, gd, want=[S..., E...])`;
each state is stored with `fork.pool.dumps` as `positions/<match>_<S>.bin` with an index line `{pid, match_id,
slot, won, S, E, round, band, pro: {lives, income, value, alive} at E, next: {class, type, tick}}`. The fixed
filter set for §6 is the first 60 `pid` by `sha1(pid)`.

**A run** (`run_position`): load the state, `propos.fork_base(ms)`, `Match.from_state`. The bot (`make_bot`, bound
with `bind_match`, `reset(match.info(slot))`) takes `slot`. The other slot is `TakeoverProPlayer(ProReplayPlayer)`:
it drops that slot's inputs before `S` and, at its first observation, binds each earlier placement ordinal to the
standing own tower of that type within 1 px (`ProReplayPlayer._board_id`), marking sold ones. Play to `E`.

**Compared with the pro at `E`:** `ok` when the bot is alive if he was, lives >= his - 3, income >= 0.95 x his,
cash + board value >= 0.9 x his. From a loser's seat also `survived` (alive at `E` where he lost 20 or more lives
or died). Result row: `{pid, version, ok, survived, bot: {...}, pro: {...}, first_move, digest}`.

**Play line.** The bot's first non-hold decision within 300 ticks of `S` is classed farm / upgrade / tower / send
/ hold from its actions; the winner's from the v6 row's `next` (`type`, `class`). Same class = agree. Where they
differ, a second run B: the seat's recorded inputs are played up to and including `next.tick`, then the bot takes
over to `E`. Run A (the takeover run) against run B: better / equal / worse by lives, then income + value;
"clearly worse" = A dies where B lives, or A ends 10 or more lives below B. Both runs face the same recorded
inputs and the same continuation, so the difference is the move.

## 9. Loss reader and report

`losses.label(row, reference)` for `result == "loss"`; all rules that hold are stored in `labels`, the first in
this order is `label`:

| label | rule |
|---|---|
| crash | `crash` is set |
| rushed | in the last round or the one before, `b_lost` >= half the lives at that round's start and `o_sent` >= 250 and >= `o_income` |
| natural round | the same lives rule with `o_sent` below that |
| drained | 3 or more rounds with `b_lost >= 5` whose largest `p_death_now` in `fc` was below 0.10 |
| failed attack | cost of `fc` rush rows >= 20 % of cash earned and total `o_lost` < 5 |
| idle | final `b_cash` >= max(2000, 2 x `b_income`) |
| starved | `b_income` below the winners' p50 (`all`) in the last 5 rounds |
| other | none |

`REPORT.md`: header (champion, games counted, pool size, throughput, date); 1 strength after each promotion
(score, Wilson interval, Elo against champion 0); 2 by map, side, room; 3 how it loses (share per label, three
commonest with three `fid` each); 4 seat takeover by round band, winners' and losers' seats; 5 forecast honesty
(`p_death_now` bins 0-2, 2-10, 10-30, 30-100 % against death within 1,800 ticks; `p_kill` bins against kills);
6 action health (held-back share, refused, sells, re-buys, bananas missed per game); 7 sim against live (ledger
rows beside the champion's league score); 8 scorecard (line, bot, winners' range, inside / below / above);
9 clearly-worse positions; 10 crashes; 11 queue and verdict log. M0 writes 1, 2, 5, 6, 10, 11.

## 10. Build briefs

All: no tests, no games beyond the one smoke command, no edits outside the listed files, command shapes of
`CLAUDE.md`, stop and hand back at any design question.

**M0-A, pool and reference** (first). Files: `bloonsim/league/__init__.py`, `paths.py`, `stats.py` (the `git mv`
plus the two copied functions), `pool.py`, `reference.py`, `tools/league.py` (the dispatcher of §1, complete).
Build §2 and §7 exactly. Smoke: `tools/league.py pool` prints seats per map; `tools/league.py reference` writes
`reference.json`. Not to do: no opponent other than pro seats; no change to `players/pro.py` or `trace/`.

**M0-B, one game** (after A). Files: `bots.py`, `row.py`, `game.py`, `tools/smoke.py`. Build §2 "one game", §3,
§4. `game.main`: `--fid --version --tier [--out]`, appends one row, never raises (a failure is a crash row).
The loop is `match.runner.run_headless_match` rewritten with 60-tick chunks and `Sampler.sample`. Smoke:
`tools/smoke.py`. Not to do: no edit under `decision_core/`, `lab/`, `search/`.

**M0-C, versions, queue, runner, verdict** (after B). Files: `version.py`, `queue.py`, `verdict.py`, `runner.py`.
Build §5, §6 (stages 1 and 4 call `takeover` / `scorecard` by lazy import and pass when absent), `throughput`.
Smoke: `tools/league.py submit --name tables-v2 --worktree <repo> --baseline`, then `tools/league.py run --once
--cores 2` (one batch is cut to one game by `--once`), then `tools/league.py status`.

**M0-D, report** (after B, beside C). File: `report.py`. Build §9 sections 1, 2, 5, 6, 10, 11 from `games/`,
`versions/`, `history.jsonl`, `throughput.json`; missing inputs give an empty section, not an error. Smoke:
`tools/league.py report` on the row M0-B's smoke wrote.

**M1-A, takeover** (after M0). File: `takeover.py`. Build §8 and `position_stage`. Smoke: `tools/league.py
takeover build --limit 1`, then `tools/league.py takeover run --pid <first pid>`.

**M1-B, scorecard and loss reader** (after M0, beside M1-A). Files: `scorecard.py`, `losses.py`; in `row.py` add
`b_farm_rate` / `o_farm_rate` and `board`. Build §7 right column, §9 table. Smoke: `tools/smoke.py` (the row
still builds); the lines are first seen through M1-C's report.

**M1-C, report and ledger** (after M1-A and M1-B). Files: `report.py` (sections 3, 4, 7, 8, 9), `ledger.py`,
`docs/RESULTS.md` (all 31 sessions from each `game_data/live_sessions/*/reading.md`: session, core, map, result,
round, loss label), `game_data/league/live_positions.jsonl` (the three latest live losses: session, trace, fatal
tick from `tools/match_reading.read_match`; listed, never counted). Smoke: `tools/league.py report`.

M4 hook, noted only: a reacting seat is a second `opp_kind` ("pro_reacting") built in `bots.py` by wrapping the
pro seat with `opponent.policy.make_policy(dtype, state, side, gd, ...)` while a rush of ours is on his field.

## 11. Open points, with the default that keeps building unblocked

1. **A pro seat on its recorded side against the table player has not been run.** `MatchConfig.map_sides` exists
   and the archived harness did it for the search player. Default: as designed; if the smoke game fails under a
   ruleset, the pool drops that ruleset and says so.
2. **The table core under `Arena/Default` rules** (powers not forced; R0 needs Red Hot Spikes). Default: the three
   boost powers as the bot's loadout powers.
3. **Map coverage.** About 40 maps, few records each; the bot may lack spots or an opening on some. Default: every
   map stays in; crashes and losses by map show in the report.
4. **Loadouts.** A pro's Dartling / Mortar is allowed (he replays his recorded aims). The bot's loadout is
   `best_for_map` with manual-aim towers banned; whether that is what live uses is unchecked (plan D1).
5. **The seat goes idle after its last recorded input.** Default: the game ends 600 ticks later, adjudicated by
   lives.
6. **Search core replay** and the labs' clock reads (§4, items 3-4). Default: `wall_s=1e9`; if digests differ the
   search core is compared on results and the mismatch is reported.
7. **`MIN_SEAT_FIDELITY = 0.4`** is a guess; `pool` prints the pool size at 0.25, 0.4 and 0.6.
8. **Tier fork counts** are estimates; set them from `throughput` and from `forks_run` per decision in a live
   `tables/1` log.
9. **Search bot forecasts**: no `fc` at M0; added only if the search core becomes champion 0.
10. **Engine build in a worktree**: time and toolchain-pin behaviour unmeasured. Default: submit refuses when the
    build fails.
11. **Event payload field names** (which key names the player in `ACTION_REJECTED`, `SEND_PURCHASED`, ...) were
    not read; the implementer reads `match/events.py` and its emitters. No decision involved.
12. **`hand_aim`** for games with a manual-aim pro tower: default the `MatchConfig` default ("auto"), as the
    archived harness ran.
