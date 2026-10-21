# Batch forker throughput run `meta256` (2026-10-21, branch `act-batch`)

The one 1 000-position run of the branch (AGENT_RULES §1); DESIGN "Batch forker and positions" reads it.

Command: `tools/batch_forks.py label --positions docs/decision/results/positions/meta256.positions.jsonl --workers
16 --batch 48 --plans 8 --sets none,joint,single --kinds kill,vuln` (positions: `record --matches 256 --maps
park,mine,hydro_dam,interchange --rounds 30 --buckets 5-30 --per-bucket 1 --sides 0,1 --n 1000 --seed 1`). Machine:
16 cores; load average 9.85 / 7.16 / 6.72 before, 4.96 / 5.45 / 6.00 after (other agents' work at the start).

| | |
|---|---|
| positions / units / forks | 1 000 / 2 000 (kill + vuln lattice per position, level `cash`) / 32 902 |
| wall | 455.8 s; first record after 1.6 s |
| **forks/s** | **72.2** (174 400 simulated ticks/s) |
| worker fork seconds | 688.8 of 16 x 455.8 = **9 % busy**; parent blocked 436.8 s (`PoolStats.wait_s`) |
| bases | 2 000 bases, 3 000 base sends, 114.7 MB (57 KB each), 4.0 s pickling |
| verdicts | held 27 853, broken 3 386, unresolved 748, kill 711, dead 204 |
| forks per round bucket | 1 028-1 502 (rounds 5-30) |

Per-fork worker wall (`answer.wall_ms`, the honest per-fork cost on this machine) and the capacity it implies for 16
saturated workers:

| round | forks | mean ms all / kill / vuln | mean ticks | 16-worker capacity (forks/s) |
|---|---|---|---|---|
| 5 | 1 314 | 8.5 / 8.3 / 8.6 | 2 001 | 1 879 |
| 9 | 1 300 | 8.4 / 8.7 / 8.3 | 1 787 | 1 915 |
| 13 | 1 310 | 14.6 / 14.4 / 14.7 | 2 373 | 1 097 |
| 17 | 1 312 | 35.0 / 36.2 / 34.5 | 4 317 | 457 |
| 22 | 1 280 | 18.9 / 25.7 / 16.6 | 2 421 | 845 |
| 26 | 1 132 | 36.5 / 51.6 / 30.8 | 2 957 | 439 |
| 30 | 1 098 | 37.1 / 51.4 / 30.7 | 1 546 | 431 |
| all | 32 902 | 21.0 / 29.1 / 18.2 | 2 416 | 763 |

Reading: the run missed the >= 150 forks/s target because of the scheduler, not the forks. The first `iter_forks`
advanced only the head unit, so each unit's phase-2 batch (its reaction-set forks, up to 24 jobs on one worker) ran
after the previous unit's, serially: 2 000 x ~0.23 s = the wall. The loop was replaced (same commit series) by an
event loop that advances any in-flight unit whose batch arrived and queues later phases at the front; validated by
the equality tests (the 36-fork test case on 3 workers: 0.28 s instead of 0.45 s) and a 16-position smoke on 8
workers: 550 forks in 1.7 s = 332.7 forks/s at round 13, `wait_s` 0. The 1 000-position re-measurement on 16 workers
was not run on this branch (one run per branch): the coordinator's, with the wave's evaluation.

## Coordinator rerun on the merged main (2026-10-21, event-loop scheduler, main after `77f9d4f`)

Same command on a position set regenerated with the merged sampler (`record --matches 256 --maps
park,mine,hydro_dam,interchange --rounds 30 --workers 16 --seed 1`: 256 streams in 14.1 s, 12 582 positions in 7.6 s;
the sampler now draws from `numpy.random.SeedSequence([seed, match, round, k])`, conformance rule), then `label
--n 1000 --seed 1 --workers 16 --batch 48 --plans 8 --sets none,joint,single --kinds kill,vuln`. Machine otherwise
idle (load 12.0 at the start from the recording step, 16 cores).

| | |
|---|---|
| positions / units / forks | 1 000 / 2 000 / 33 084 |
| wall | 62.0 s; first record after 1.6 s |
| **forks/s** | **533.6** (1 303 080 simulated ticks/s) |
| worker fork seconds | 916.8 of 16 x 62.0 = **92 % busy** |
| verdicts | held 27 888, broken 3 468, kill 815, unresolved 665, dead 248 |

**Target >= 150 forks/s at r13 on 16 workers: met** over the whole set (rounds 5-30, 3.6x). The scheduler was the
limit, as the branch's reading said; the forks now take 92 % of the worker time, so the next bound is the per-fork
cost itself (21 ms mean over rounds 5-30 on this machine). Data files (positions, streams, fork records) are not
committed; the two commands above regenerate them in about 90 s.
