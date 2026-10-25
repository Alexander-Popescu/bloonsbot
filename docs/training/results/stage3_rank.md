# Rank check: docs/training/runs/s3a/behaviours/s3_s3a_g2.json

Policy net (model d653f991c8d430f7); wall 8343.1 s.

## Planted economy set

accuracy: policy 0.8333333333333334, priority 0.3333333333333333 (6 positions, 2 with a kill within 2 payouts)

| position | kill | save logit | best eco logit | pass |
|---|---|---|---|---|
| park_r13_c150 | False | -0.0748 | 0.0603 | True |
| park_r13_c6000 | False | -0.0154 | 0.0632 | True |
| park_r18_c300 | True | 0.0003 | 0.0572 | False |
| park_r18_c12000 | False | -0.0069 | 0.0525 | True |
| park_r22_c400 | False | -0.1432 | 0.049 | True |
| park_r22_c4000 | True | 0.0515 | 0.0489 | True |

## Branch ranking (held-out positions)

64 positions

| ranking | Kendall tau-b | bootstrap 95 % | n |
|---|---|---|---|
| policy | -0.0065 | [-0.088, 0.078] | 55 |
| priority | -0.1244 | [-0.191, -0.050] | 55 |

