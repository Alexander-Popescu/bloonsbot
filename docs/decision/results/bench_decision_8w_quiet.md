8-worker rows of `tools/bench_decision.py` rerun on a quieter machine (the `bench_decision.md` run started at load
9.9 / 10.4, which inflated its 8-worker rows). Two invocations (`--workers 8 --reps 3 --seconds 10 --boards base,rhs`
and `--boards farms,park_r22`), commit 72e7a5b (act-fast on main 1e92495), 2026-10-21.

| board | preset | workers | decisions | plain p50 / p95 ms | anytime step p50 / p95 ms | think overhead p50 / p95 ms (n) | finders' Python ms | belief n / ms | lattice n / ms | catalogue n / ms | sigs ms | cands ms | set-up ms | bases per think |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| base | default | 8 | 150 | 0.12 / 0.31 | - | 21.5 / 230.65 (11) | 12.87 | 1.55 / 0.97 | 1.55 / 4.68 | 0.55 / 0.05 | 0.06 | 1.09 | 1.99 | 16 |
| base | anytime | 8 | 150 | nan / nan | 97.21 / 106.25 | 23.21 / 243.37 (11) | 0.0 | 1.73 / 1.3 | 1.64 / 4.51 | 0.55 / 0.05 | 0.23 | 1.09 | 1.94 | 18.27 |
| rhs | default | 8 | 160 | 0.12 / 0.21 | - | 14.12 / 236.4 (9) | 10.11 | 1.22 / 0.6 | 1.22 / 3.68 | 0.56 / 0.04 | 0.06 | 1.09 | 1.51 | 16 |
| rhs | anytime | 8 | 160 | nan / nan | 94.27 / 108.48 | 17.72 / 235.66 (9) | 0.0 | 1.56 / 0.99 | 1.56 / 3.4 | 0.56 / 0.04 | 0.18 | 1.08 | 2.09 | 19.22 |
| farms | default | 8 | 160 | 0.13 / 0.2 | - | 27.22 / 236.05 (10) | 13.74 | 1.2 / 0.7 | 1.2 / 3.04 | 0.5 / 0.05 | 0.06 | 1.73 | 3.64 | 15.3 |
| farms | anytime | 8 | 160 | nan / nan | 103.28 / 156.21 | 26.89 / 245.19 (10) | 0.0 | 1.6 / 1.2 | 1.3 / 2.98 | 0.5 / 0.05 | 0.21 | 1.71 | 4.24 | 19.2 |
| park_r22 | default | 8 | 160 | 0.18 / 0.29 | - | 9.33 / 219.24 (10) | 4.79 | 1.2 / 0.82 | 1.2 / 1.13 | 0.5 / 0.03 | 0.1 | 0.57 | 1.16 | 11.7 |
| park_r22 | anytime | 8 | 160 | nan / nan | 32.35 / 40.86 | 12.03 / 228.27 (10) | 0.0 | 1.5 / 1.09 | 1.3 / 1.01 | 0.5 / 0.04 | 0.24 | 0.58 | 3.02 | 15.8 |

Targets: plain <= 5 / 10, think <= 8 (p50), anytime step <= 100 (p50, 8 workers). Best of 3 reps, 10.0 s of game per
run. Load average 2.4 / 2.4 -> 6.3 / 4.0 (base, rhs; wall 135.6 s) and 5.5 / 3.9 -> 6.6 / 5.5 (farms, park_r22; wall
222.2 s). Plan cache: 0 hits for our kill lattice on every board, 4-6 hits per run for the opponent's threat lattice
and the loop; catalogue 7-198 hits of 10-203 builds; `derived` = one per gate check.
