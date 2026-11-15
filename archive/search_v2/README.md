# archive/search_v2 (2026-11-14)

The per-round search v1 (`search.py`, a 60-tick beam) and v2 (`search2.py`: decision points, sleeping sets, the
defence frontier, branch-and-bound, covers, seeds' neighbourhoods) with their helpers (`bound.py`, `policy.py`,
`items.py`, `mono.py`, `spots2.py`, `params2.py`, `seeds.py`, `longer.py`), the readers `table2.py` and
`loadouts2.py`, and the defence drills (`drill_core.py`; drills are out of the project, the owner 2026-11-14).

Replaced by `tools/ladder_lib/search.py` (one beam search over purchases, every line scored by the ladder's verdict);
the reasons are at the top of `docs/league/SEARCH_V2.md`.
