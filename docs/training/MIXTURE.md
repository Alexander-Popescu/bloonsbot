# The weighted opponent mixture, the pool history and the duplicate test (G4 stage 4)

Branch `train-mixture`; spec `docs/training/G4_STAGES45_PLAN_2026-10-23.md` §3.2, §4.2, §4.3. Code:
`bloonsim/eval/mixture.py`, `bloonsim/eval/harness.py` (`parse_spec`, `build_jobs`, `versions_of`,
`load_exploiter_entries`), `bloonsim/eval/exploit_search.py` (`best_member`, `accept`, `confirm`),
`tools/exploitability.py`, `tools/mixture.py`; tests `tests/decision/test_mixture.py`. Nothing here changes the
champion's play.

## The mixture spec

`mixture:<name>` reads `bloonsim/eval/mixtures/<name>.json`; `mixture:<path>` reads a file elsewhere. The file's
members are pool names, and they become the candidate list in sorted name order, labelled `exploiters:<member>` like
the pool draw. `harness.build_jobs` makes every draw of today's path first: seed, the two jitters, the latency and
the uniform `k`. Then it draws one extra `rng.random()`, so:

* every `exploiters:` job stays byte-equal (pinned against main's `build_jobs` hashes);
* a mixture game's map, side, seed and jitter equal the `exploiters:` game of the same index.

The member is the first whose cumulative weight on the game's map exceeds that draw (`by_map[map]` when present,
else `weights`; `Mixture.draw`). The summary's `versions.opponent` is `{kind: "mixture", name, mixture_sha16 (the
file's bytes), champion_id, members, members_sha16}`.

File (schema 1):

```json
{"schema": 1, "name": "lg1", "champion_id": 1, "meta": "lb",
 "built": {"date", "commit", "pool_sha16", "floor_lb", "eps", "yardstick", "active", "excluded_duplicates",
           "include", "min_cell_games", "per_map"},
 "weights": {"<member>": 0.31, "...": 0.0}, "by_map": {"hydro_dam": {"<member>": 0.45}}}
```

Each table sums to 1 at 6 decimals; the rounding remainder goes to the largest weight. A `by_map` table may only
name members of `weights`.

## The meta-solver (`build_mixture`, `tools/mixture.py build`)

* **Active set**: the members with `duplicate_of` null whose **latest** history row against the champion has a
  Wilson lower bound >= `floor_lb` (0.20), plus `include` (whatever their bound, also members without a row) and
  the yardstick `br_killfinder`.
* `meta="lb"`: weight = `eps / n + (1 - eps) x lb_i / sum lb` (`eps` 0.20). The yardstick's share is then raised to
  at least 0.15 and the rest renormalised.
* `per_map`: the same formula on the `by_map` lower bounds, for maps where every active member has >= 12 games.
* `meta="uniform"`: `1 / n` over the same active set, no map tables, no yardstick floor (the generation-0 reference
  `lg0`).
* `meta="nash"` raises `NotImplementedError`, by design.

On the committed stage-1 rows (champion 0):

* the active set is `br_10x, br_bank18, br_bank22, br_killfinder (yardstick, lb 0.18), br_killfinder_deep,
  br_trig_tb, xs_g3_8`, plus `xs_g1_8` while its `duplicate_of` is null;
* no map table: only the top-2 members have 12 games per map.

`tools/mixture.py`:

* `show <name>`: the weights;
* `check <name> [--jobs 1000]`: real `build_jobs` draws (bot `meta`) per map against the weights, with
  z-scores; exit 1 when some |z| > 3.

## Pool schema 3 (`exploiters.json`)

Each member row is `{spec, tags, champion_id, stats, history, duplicate_of, budget, added, commit}`:

* **history** rows: `{champion_id, commit, date, seed, maps, games, member_wdl, rate, wilson, by_map,
  killing_families, signature, signature_head, source}`. `source` is one of `exploitability`, `search-confirm`,
  `league-measure`, `migrated`.
* `stats` and `champion_id` mirror the latest row, so schema-2 readers see what they saw before.
* `budget`: `{forks, period_s}` of a kill-finder `br` (its genome's settings with the spec's overrides).
* `load_exploiter_entries` reads schemas 1-3 and refuses a higher one.
* `best_member(rows, champion_id)`: the best history row of that champion (`stats` only for a schema-2 row without
  history).
* `exploit_search.accept` writes a `search-confirm` row.
* `exploitability.py --update-pool` (or `--history`) writes an `exploitability` row (`--source league-measure` for
  the league).

The committed file was migrated in this branch with
`tools/exploitability.py --history --measured-commit 9d87cf1`. That call plays no game: every member with `stats`
got one row, `source "migrated"`, seed 7, the five maps, commit `9d87cf1` (the stage-1 measurement), date null,
signature null. The migration is idempotent.

## The duplicate test by played games

* `game_signature(records)`: sha16 of the JSON of the sorted `[index, winner, reason, end_tick, end_round, lives]`
  (lives = `[bot_lives, opp_lives]`).
* `signature_head`: `[n, sha16]` over games `0 .. n-1`, the games every member of one exploitability run played.
  Rows from runs with different game counts stay comparable on that head.
* `find_duplicates(members, min_games=12, exact=True)`: members with the same key `(champion, seed, maps)` whose
  game tuples agree on all of >= 12 common games are one opponent. The later one is `duplicate_of` the earlier:
  older `added` date first, then name, so a stage-1 member is never the duplicate of a league genome. Chains are
  resolved to the root.
* `exact=False, frac` (CLI `--dedupe-frac`) accepts a share of identical games instead.
* `near_duplicates(frac=0.9)` lists the >= 90 % pairs; the report flags them and they stay active.
* Streams (`stream_records`): the `<member>|g<i>:...` streams of a stored run give `[index, end_tick, end_round,
  sha16 of the action stream]`. A stream has no winner or lives, but the action stream decides the game.

**What the stage-1 streams say** (a read of `docs/training/data/stage1/stage1.streams.pkl` on a scratch copy of
the pool, no game played): `xs_g1_8` and `br_10x` are **not** exact duplicates. 59 of their 60 action streams are
equal. In game 53 (the_rift, bot side 1, round 28) `br_10x` activates its Bloon Boost at tick 33853 where `xs_g1_8`
sends a BFB group, and the games end at different ticks (38427 / 38045). All 60 outcomes and every table cell are
equal. The plan's premise ("played all 60 games identically") holds for the outcomes, not for the games. The exact
test therefore leaves `xs_g1_8` active and flags it as a near duplicate (59/60). `--dedupe-frac 0.95` marks it
`duplicate_of br_10x`. The rule is the coordinator's choice (see the report).

## `tools/exploitability.py` additions

* `--signature` (default; `--no-signature`): `stats.signature` and `stats.signature_head` per member.
* `--history`: append history rows (implied by `--update-pool`). `--source` names them.
* `--dedupe`: `duplicate_of` for the run's members (and `duplicates` / `near_duplicates` in the report).
  `--dedupe-min-games` (12) and `--dedupe-frac` (exact by default) tune it.
* `--resume`: `<out>.members/<name>.json` (key, records, versions) and `<name>.streams.pkl` after every batch. A
  stopped run continues game-exact, and the streams come back in the uninterrupted order: every member's first
  games, then the top members' extras. A member file of another configuration is refused. The member files hold
  per-game records: put `--out` under `docs/training/runs/` or do not commit `<out>.members/` (AGENT_RULES §1).
  Without `--resume` the one-call path of main runs (the test pins that both give the same report).
* `--maps-report held_out=offside,shipwreck,hydro_dam`: a table block on those maps, with the best member by lower
  bound and the highest Wilson upper bound (the stage-4 metric).
* `--champion-id`: the report's and the history rows' champion id (a candidate behaviour not yet registered).
* Without `--members`, pool maintenance only: `--history` (migration, budget stamps), `--dedupe --dedupe-streams
  <P.streams.pkl>`.

## Departures from §3.2

1. `signature_head` is added to the history row and to `stats`. A member's `signature` covers all its games, and a
   top member plays more games than the others, so two rows compare only on their common head.
2. `--dedupe-frac` and `--dedupe-streams` are added. The stage-1 rows have no per-game records, only the streams;
   and the stage-1 pair is 59/60, not exact (above).
3. The "earlier member" of a duplicate pair is the older one (by `added`), then the sorted name; the plan lists the
   two keys the other way round. With the stage-1 names both orders agree. The older-first order keeps a yardstick
   canonical against a later genome whose name sorts first.
4. `harness.versions_of` gains the mixture stamp. The plan names it ("the summary's `versions.opponent`") but not
   the function.
5. The weights use the **latest** history row of the champion, and `best_member` the **best**. The plan names the
   latter only.
6. `uniform` has no yardstick floor (`1 / n` exactly, as §3.2 writes it), so `lg0`'s yardstick share is `1 / n`
   (0.143 over 7 members).
7. Four tests of `tests/decision/test_exploiters.py` pinned the pool from before stage 1 (`champion_id` null, 21
   members, `@stage1-search` empty) and failed on main `337ecc5`. This branch re-points them to the current pool and
   schema 3; each still tests what it tested:
   * `test_stage1_specs_parse_and_build`: the stage-1 and search members parse and build, measured against
     champion 0 with one history row;
   * `test_pool_schema2_and_v0_draws_like_main`: `@v0` still draws main's jobs, and plain `exploiters` names all 25
     members;
   * `test_exploitability_dry_run`: the two search genomes are now members, and the history row is appended;
   * `test_section_5_1_commands_parse`: `@stage1-search` now resolves to the two genomes.
