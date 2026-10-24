# The league of exploiters (G4 stage 4)

Branch `train-league`. Spec: `docs/training/G4_STAGES45_PLAN_2026-10-23.md` §3.3, §4.4, §5.1.

Code:

* `bloonsim/train/league.py`: the state, the phases, the gate, the stop rule, the reports;
* `tools/league.py`: the CLI and `ToolRunner`;
* the keywords `planner.search_lines(opponent=)` / `evaluate_lines(opponent=)`;
* `counters.CounterTable.merge`;
* `champions.register(parent=, generation=, mixture=, acceptance=)` and `champions.lineage`.

Tests: `tests/train/test_league.py`, `tests/decision/test_counters_merge.py`.

The league only orchestrates the existing tools. Default play is byte-equal:

* the planner keyword defaults to today's tasks;
* nothing outside the league calls `merge`;
* a registry entry without the new keywords has no `lineage` key.

## Commands (the coordinator's, §5.1; agents never run them)

```
python3 -I tools/venv_run.py . tools/league.py generation --run league_a --gen G [--champion B] \
    --phase oracle,replan [--replan lines,counters[,policy]] --workers 8 --resume       # day job
python3 -I tools/venv_run.py . tools/league.py generation --run league_a --gen G \
    --phase measure,accept --workers 8 --resume                                      # night job
python3 -I tools/venv_run.py . tools/league.py loop --run league_a --generations 5 --workers 8 --resume
python3 -I tools/venv_run.py . tools/league.py report --run league_a
python3 -I tools/venv_run.py . tools/league.py final --run league_a --games 120 --workers 8
```

* `--run`: a name, which means `docs/training/runs/league/<name>/` (git-ignored), or a directory.
* The first command creates `league.json` with the run's `LeagueCfg`. That command needs `--champion`, the start
  champion's behaviour, which must be registered. `--set key=value` changes one config value at creation, e.g.
  `--set counter_hooks=seed_fixes,reserve` or `--set max_members=8`. A resumed run refuses another config.
* `--g1 pass|fail` records the unit gate instead of running it. The default `run` runs pytest on `G1_TESTS` in this
  checkout: `test_behaviour` (which loads every behaviour file, the candidate's too), `test_mixture`,
  `test_exploiters`, `test_league`, `tests/conformance`, with `-m "not slow"`.
* Every `generation` / `loop` / `final` rewrites the reports:
  * `docs/training/results/league_<run>.md`: the G4 series;
  * `docs/training/results/league/<run>_g<g>.md`: one generation.
* Wall times go to the log only, never to the state.

## One generation

Let `c` = `c_{g-1}` (the previous generation's `champion_out`; the start champion for g = 1) and `M` = mixture
`lg_{g-1}` (`lg0` for g = 1). Seeds: run seed + g for the oracle and the lines, g for the counter positions,
run seed + 100 g for the measurement and the pairs.

**oracle.**

1. `exploit_search.search_exploiters(SearchCfg(...))` against `c`:
   * `champion_id` = c's id, `bot_spec="search@c"`, the training maps;
   * `screen_line="plan"`, or `"meta"` when a training map has no stored line;
   * 2 generations x 8 mutants, 4 screen seeds, confirm top 2 x 12 games;
   * `start_members` = M's active set.
2. The search runs on a copy of the pool, `DIR/g<g>/search/pool.json`, with `genome_dir` `DIR/g<g>/search/accepted/`.
   The search names its mutants `xs_g<k>_<j>` in every run, and its accept step writes tag `stage1-search` and
   default genome files. In the real pool and genome folder it would overwrite stage 1's `xs_g1_8`.
3. Every accepted genome is imported into the real pool:
   * as `lg<g>_<search name>`, with tags `league` and `league-g<g>`;
   * its genome file goes to `bloonsim/eval/exploiters/`;
   * its `search-confirm` history row is copied.

**replan.** The modes are `--replan`, or the run's `replan` (default `lines,counters`), adjusted by the refusal rule
below.

* **`lines`**:
  1. The opponent is `exploiter_factory(<M's top member>, rung=0)`. The top member is the highest best Wilson lower
     bound against M's champion; on `lg0` that is `br_10x`. The factory is a picklable `ExploiterFactory`: a
     kill-finder `br` genome whose budget is set to the `br_killfinder` rung (24 forks, 3 s, refine 6), or any
     other spec built through `build_inner`.
  2. `search_lines(maps=training, start=c's lines, ecfg=EvalConfig(kinds=("adversary", "eco")), generations=3,
     pop=8, opponent=factory)`.
  3. The lines go to `decision/plans/league_g<g>/<map>.json`, each with `meta.previous` (`planner._with_previous`).
     Every other map's line of `c` is copied there, so the candidate plays `c`'s line on those maps.
  4. The candidate's `plans.suffix` is `league_g<g>`. `SearchPlayer` reads it (train-followups): its Planner is
     built with `plans_dir = decision/plans/<suffix>/` (an absolute suffix is used as is), **also on a preset with
     `planner` off**, which every league bot spec is (`search`, `search@<b>`, `search:default,behaviour=<b>`). A map
     with no file in that directory plays the fallback strategy's line (`strategy_line(base)`), exactly as a map
     without a packaged line; there is no fall-through to `decision/plans/<map>.json`. The step-3 copy makes the
     directory complete for every map that has a packaged line, so nothing is lost. A suffix whose directory does
     not exist is refused when the player is built.
* **`counters`**:
  1. Positions come from the previous measurement's streams: `DIR/g<g-1>/measure/streams.streams.pkl`, or for
     g = 1 `counter_streams0` = the stage-1 streams. Rounds 10-30, both sides, one tick per (stream, round), cut to
     2 000 evenly spaced.
  2. `counter_table.py label`, then `build` gives the table `league_g<g>`.
  3. `CounterTable.merge(<c's table>, new, policy="newer")` -> `decision/counters/lg<g>.json.gz` (committed when
     <= 2 MB).
  4. The candidate's `counter.table` is `lg<g>`. `counter_hooks` (default empty) also sets `counter.<hook> = true`.
* **`policy`**, only when `c` carries a `hold_value` bundle (otherwise recorded as skipped):
  * `train_value.py loop --run DIR/g<g>/policy --generations 2 --games 1000 --base c --opponents
    "self:0.35,past:0.10,mixture:lg<g-1>:0.40,meta:0.15" --name lg<g>_policy --resume`;
  * the candidate takes the last generation's arrays.
* **Candidate**: `write_behaviour("lg<g>", base=c, overrides=..., arrays=...)` in `decision/behaviours/`. The row
  lists every **inert** override, i.e. one that changes no decision: `counter.table` with every counter hook off,
  and `plans.suffix` only when its directory holds no line. `tools/league.py` logs a warning for each.

**measure.**

1. The active set `A_g`:
   * `build_mixture`'s active set against c's id, with `include` = this generation's imported genomes plus the
     `stage4` members never measured;
   * at most 10 members: the yardstick and `include` always, the rest by their latest lower bound;
   * stored in `measure/active.json`, because the pool changes once the members are measured.
2. `exploitability.py --bot search@lg<g> --members A_g --maps offside,shipwreck,hydro_dam --games 12 --top 3
   --top-games 36 --seed <s> --streams-out DIR/g<g>/measure/streams --resume --champion-id <candidate id>
   --update-pool --source league-measure --dedupe --maps-report held_out=...`.
3. For each of the report's top 3: `evaluate.py --bot <c, see below> --opponent exploiters:<m> --ablate
   behaviour=lg<g> --maps <held-out> --max-games 36 --batch 36 --no-sprt-stop --seed <s> --log-dir
   DIR/g<g>/pairs/<m> --json DIR/g<g>/pairs/<m>.json`.
4. `death_audit.audit` on each pair run. The candidate's arm is `v1:<flag>`.

**accept** (`gate`). The candidate is accepted when G1, G2 and G3 all pass:

* **G1**: the unit gate passed.
* **G2**, over the top-3 pairs pooled (108):
  * the mean (candidate - base) score difference is >= 0;
  * its normal 95 % lower bound is > -0.05;
  * no member's rate against the candidate exceeds its rate against `c` by more than 0.15 (no new hole).
* **G3**: no held-death of the candidate in any pair log.
* **G4** is reported and never gates alone: the best active member's Wilson upper bound on the held-out maps.

Then:

* **Accepted**: `champions.register(behaviour=lg<g>, champion_id=<candidate id>, parent=<c's id>, generation=g,
  mixture="lg<g-1>", acceptance={g2, g3, g4})`, and the mixture `lg<g>` (meta `lb`) against the candidate's id.
* **Refused**: the registry is untouched and the champion stays `c`. The new genomes stay in the pool with their
  histories, and `lg<g>` is built against c's id with the new genomes included, so the next generation has a start
  mixture.

**Refusal rule** (`next_modes`). After a refused generation, the next generation switches the lines / counters set:

* `counters` after a `lines,counters` refusal;
* `lines` after a `counters` refusal;
* both after a `lines` refusal;
* `policy` is kept as requested.

**Stop rule** (`stop_reason`, checked by `loop` before every generation). The loop stops at the first of:

* `generations` (5) accepted;
* two consecutive refusals;
* two consecutive accepted generations whose G4 differs by <= 0.02 while the best held-out member still wins games.

**final.** Champion 0 against the last accepted candidate, on identical draws, against `mixture:lg0`, on all five
maps:

* `evaluate.py --bot search --opponent mixture:lg0 --ablate behaviour=lg<final> --max-games 120 --no-sprt-stop
  --seed 41`, plus the death audit;
* **success** = the pair Elo interval excludes zero and is positive, and the G4 series falls from generation 0 to
  the last generation;
* generation 0's G4 pools the held-out `by_map` cells of each `lg0` member's latest stage-1 row.

## The state (`league.json`, schema 1; §4.4)

`{schema, run, seed, training_maps, holdout_maps, config, start_champion, generations: [...], final, stopped}`.

Each generation row holds:

* `g`;
* `champion_in` / `champion_in_id`, `mixture_in`;
* `candidate` / `candidate_id`;
* `phases`:
  * `oracle`: `state`, `start_members`, `screen_line`, `accepted`, `best`;
  * `replan`: `modes`, `rule`, `plans`, `counter_table`, `policy`, `candidate`;
  * `measure`: `active`, `include`, `report`, `top`, `held_out`, `members`, `pairs` (per member `games`, `sum`,
    `sumsq`, `mean`, `ci`, `pairs_wdl`, both rates, the held-deaths of both arms);
  * `accept`: `ok`, `reasons`, `g1`-`g4`, `registered`;
  * each phase also carries `done`;
* `champion_out` / `champion_out_id`, `mixture_out`, `mixture_out_info`.

What the state holds and what it leaves out:

* It stores names, not paths, of the behaviours, mixtures and tables. Paths under the run are stored relative to
  it. No date is stored.
* `Locations` says where the pool, mixtures, registry, behaviours, tables, lines, genomes and results live (the
  package's by default; the tests plant their own). It is not part of the state.
* `LeagueState.digest()` is the sha16 of the state.

**Resume.** Every phase and every sub-step resumes from its own files, and nothing finished runs again:

* a phase whose row is `done` is skipped;
* the search continues from `search.json`;
* `replan/lines.json`, `replan/policy.json`, `counters/positions.done.json` and `counters/labels.done.json`
  hold finished sub-steps;
* `measure/active.json` holds the active set;
* the exploitability run is skipped when its report exists and every member has this generation's
  `league-measure` history row, which keeps a second run from appending the rows twice; otherwise the tool's own
  `--resume` continues per member;
* each pair's json is read back instead of re-run;
* registration is skipped when the candidate id is already registered.

The test cuts the state after the oracle and gets the same digest without re-running finished work.

**Candidate ids.** The id is the next free id: the registry's ids and the run's earlier candidate ids, + 1. It is
fixed when the generation starts and is used up on a refusal. The pool's history rows of a refused candidate
therefore never share an id with a later one.

## Departures from §3.3 (and why)

1. **The league lines' location, and their reader.**
   * The lines go to `decision/plans/league_g<g>/<map>.json`, not `decision/plans/<map>.league_g<g>.json`.
     `behaviour.line_hashes()` globs `decision/plans/*.json`. A sibling file would change every behaviour's line
     stamps, `champions.current()` and `champion_of`, so champion 0 would no longer be recognised.
   * `plans.suffix` is read by `SearchPlayer` since train-followups (replan step 4). It also switches the line
     planner on. Champion 0 and every league bot spec run the `default` preset (`planner` off: the base strategy's
     build order, no stored line), so a `lines` candidate of champion 0 differs from it by **the planner itself**
     (stored lines instead of the meta build order) as well as by the re-planned lines. A champion that carries a
     suffix differs from its `lines` candidate by the lines only.
   * The oracle's screen also uses the main stored lines (`exploit_search.screen_line`, train-mixture's file).
   * `register` records the league lines' hashes in `lineage.plans`.
2. **The paired bot spec.** `--bot search@<c> --ablate behaviour=<lg>` plays `<c>` in **both** arms:
   `variant_spec` keeps the `@<c>` suffix, `parse_spec` appends `behaviour=<c>` after the ablation's
   `behaviour=<lg>`, and the preset's last value wins. The league uses `search:default,behaviour=<c>`, or `search`
   for `default`, and the final uses `--bot search`. Since train-followups `variant_spec` **refuses** an
   `--ablate` with `behaviour=` on a bot spec that has its own `@<behaviour>`, and the error names the pairing form;
   the tests pin the refusal. The plan's §3.3 measure step 3, §3.3 final, §5.1 step 4, §5.2 step 5 and
   `OPTYPE.md`'s stage-5 overnights now give the pairing form.
3. **The oracle runs on a pool copy** (oracle step 2). The league imports the accepted genomes under new names and
   tags `league`, `league-g<g>`; the plan names only `league-g<g>`.
4. **No `death_audit.py --arm` and no `counter_table.py merge` CLI.** Neither file is in this branch's ownership.
   The league reads the `v1:` arm of `death_audit.audit` (`variant_arm`) and calls `CounterTable.merge` in-process.
5. **`policy` uses `train_value.py loop --base <c>`.** There is no `--init` flag; `loop.py` and `train_value.py`
   are train-value's. Generation 0 of that loop plays `c`, but its net starts fresh rather than warm-started from
   c's bundle. The self-play `mixture:lg<g-1>` opponent draws its members **uniformly**: `selfplay.build_jobs`
   draws `parse_spec` candidates with `integers`, and `selfplay.py` is not this branch's.
6. **G1 is a pytest subprocess** over `G1_TESTS` in the checkout the league runs from (or `--g1 pass|fail`). The
   full §9 gate takes over an hour.
7. **`A_g`.** The yardstick, the new genomes and the never-measured `stage4` members are always measured; the rest
   are filled by lower bound up to 10.
8. **`--dedupe` in the measurement.** The report lists the near duplicates per generation. Exact duplicates over
   >= 12 common games are written as `duplicate_of`.
9. **`lg<g>` on refusal.** It is also built on a refusal; the plan specifies only the accepted case.
10. **Final success** also needs the Elo to be positive: an interval excluding zero from below is a regression.
11. **Tests.** They use a planted runner instead of the plan's real micro league. The coordinator's prompt: no
    search, measurement or evaluation in tests. The "0 / 2 workers" check is on the state, which records no worker
    count. The planner keyword and the factory are checked on the real engine: the 2 x 1 eco search, and a pickled
    factory building a `BestResponsePlayer`.
12. **`CounterTable.merge` alternatives.** A kept row's alternatives are its own, then the other row's fix and
    alternatives, deduplicated and cut to 3. The plan names only the precedence.
13. **`register(acceptance=)`** is added beside `parent`, `generation` and `mixture`, for "the league's acceptance
    record" (§0).

## Open items

1. **The `plans.suffix` reader** is built (train-followups; replan step 4; tests
   `tests/decision/test_followups.py`). Left open: with a custom `Locations.plans_dir` the league writes
   `<plans_dir>/league_g<g>/` while the player resolves the suffix under the package's `decision/plans/`, so a
   planted league's candidate would not find its lines (only the tests plant one, and they build no player). The
   decision records stamp `Behaviour.lines` (the packaged lines' hashes), not the suffix directory's;
   `champions.register` records the suffix lines in `lineage.plans`.
2. **The start champion.** Champion 0 (`default`) has every counter hook off, so its `lg1`'s `counter.table` is
   inert (its `plans.suffix` is not: see departure 1). Start from stage 2's `c1` once it is built and registered, or create the
   run with `--set counter_hooks=seed_fixes,reserve,defender`. Which hooks to use is the coordinator's call.
3. **The night job's size.** It is 408 plays: up to 10 members x 12, plus 3 x 24 top extras, plus 216 pair plays.
   At about 35 champion games per hour on 8 workers that is about 11.5 h, not 9-10 h; the plan counted 120 + 216
   and left out the top extras. Every step resumes, so a night that ends early continues the next evening with the
   same command. Alternatively, `--set max_members=7` gives about 10.5 h.
4. **The pair runs cannot be cut by time.** `evaluate(resume=)` refuses ablation runs, so each member's 72 plays
   (about 2 h) must finish in one go. A stop inside one re-plays that member.
5. **The RL oracle** (§3.6, `--kind rl`) is not built: it waits for train-distil.
