# Opponent-type classifier

Command: `python3 -I tools/venv_run.py . tools/train_optype.py eval --rows docs/training/data/stage5/rows.npz --split holdout --npz docs/training/runs/stage5/optype_t1.npz --json docs/training/results/stage5_optype.json --md docs/training/results/stage5_optype.md`; weights `docs/training/runs/stage5/optype_t1.npz` (model 1472ee73fa656487).

```
optype classifier: 29399 rows, 246 matches, alpha 0.3
rows per type: {'farmer': 1216, 'banker': 9356, 'early_rusher': 2137, 'trigger_rusher': 5478, 'eco_rusher': 2820, 'heavy_rusher': 8392, 'unknown': 0}
base rates: [0.083799, 0.341824, 0.054382, 0.190544, 0.085377, 0.244074]

raw:
| bucket | rows | accuracy | macro-F1 | log loss | base log loss | ECE | farmer-vs-rusher |
|---|---|---|---|---|---|---|---|
| all | 29399 | 34.9 % | 0.366 | 1.409 | 1.603 | 0.073 | 89.3 % |
| 0 | 2442 | 22.7 % | 0.174 | 1.605 | 1.755 | 0.131 | 67.2 % |
| 4 | 5298 | 27.9 % | 0.265 | 1.586 | 1.664 | 0.028 | 80.7 % |
| 8 | 2041 | 20.2 % | 0.264 | 1.561 | 1.617 | 0.127 | 61.2 % |
| 10 | 1595 | 29.0 % | 0.327 | 1.483 | 1.617 | 0.055 | 81.9 % |
| 12 | 613 | 33.8 % | 0.370 | 1.410 | 1.612 | 0.123 | 87.1 % |
| 13 | 2326 | 37.7 % | 0.457 | 1.313 | 1.616 | 0.071 | 96.4 % |
| 15 | 2732 | 39.4 % | 0.505 | 1.243 | 1.616 | 0.072 | 99.1 % |
| 18 | 2850 | 40.3 % | 0.514 | 1.223 | 1.598 | 0.064 | 99.5 % |
| 20 | 3092 | 41.3 % | 0.534 | 1.247 | 1.577 | 0.065 | 99.7 % |
| 22 | 3012 | 44.5 % | 0.557 | 1.306 | 1.520 | 0.089 | 99.8 % |
| 25 | 2674 | 42.7 % | 0.431 | 1.399 | 1.467 | 0.172 | 98.9 % |
| 30 | 724 | 37.7 % | 0.391 | 1.699 | 1.460 | 0.247 | 98.8 % |

smoothed:
| bucket | rows | accuracy | macro-F1 | log loss | base log loss | ECE | farmer-vs-rusher |
|---|---|---|---|---|---|---|---|
| all | 29399 | 36.0 % | 0.386 | 1.387 | 1.603 | 0.040 | 89.9 % |
| 0 | 2442 | 31.1 % | 0.263 | 1.561 | 1.755 | 0.049 | 85.5 % |
| 4 | 5298 | 29.9 % | 0.295 | 1.563 | 1.664 | 0.028 | 77.9 % |
| 8 | 2041 | 18.1 % | 0.253 | 1.552 | 1.617 | 0.132 | 59.6 % |
| 10 | 1595 | 26.7 % | 0.307 | 1.491 | 1.617 | 0.067 | 77.8 % |
| 12 | 613 | 32.6 % | 0.361 | 1.406 | 1.612 | 0.099 | 87.4 % |
| 13 | 2326 | 38.8 % | 0.454 | 1.310 | 1.616 | 0.077 | 95.7 % |
| 15 | 2732 | 38.7 % | 0.510 | 1.240 | 1.616 | 0.065 | 99.3 % |
| 18 | 2850 | 41.7 % | 0.526 | 1.206 | 1.598 | 0.046 | 99.5 % |
| 20 | 3092 | 41.5 % | 0.535 | 1.237 | 1.577 | 0.054 | 99.6 % |
| 22 | 3012 | 45.2 % | 0.574 | 1.270 | 1.520 | 0.079 | 99.9 % |
| 25 | 2674 | 43.8 % | 0.440 | 1.346 | 1.467 | 0.149 | 99.1 % |
| 30 | 724 | 39.4 % | 0.400 | 1.612 | 1.460 | 0.214 | 98.8 % |

confusion at round bucket 13 (rows: label, columns: smoothed top type; order farmer, banker, early_rusher, trigger_rusher, eco_rusher, heavy_rusher)
  farmer          [93, 4, 0, 0, 2, 0]
  banker          [90, 131, 1, 58, 170, 279]
  early_rusher    [2, 12, 167, 0, 0, 0]
  trigger_rusher  [2, 12, 0, 79, 106, 229]
  eco_rusher      [0, 4, 0, 29, 58, 139]
  heavy_rusher    [1, 3, 0, 154, 127, 374]
top type at r13 = label: 116 / 246 matches (47.2 %)
```
