# tests/conformance: golden digests policy

- **Correctness gate: the real-trace tests**, `tests/verify` and `tests/trace_real`. They compare the simulator
  with traces recorded from the real game. Run them with `BLOONSIM_REQUIRE_TRACES=1` so that a missing trace
  fails instead of skipping. Traces resolve under `$BLOONSIM_TRACES`, else `game_data/traces` of the repository
  root (see `tests/conftest.py`).
- **`golden_digests.json` is a change detector, not a correctness check.** It stores the `state_digest` every 600
  ticks of three scripted park matches (`test_determinism.py::test_golden_digest`). A mismatch means that
  behaviour changed. It does not mean the new behaviour is wrong, and a match does not mean the old behaviour was
  right.
- **A golden regeneration is its own commit.** Run
  `BLOONSIM_REGEN_GOLDEN=1 pytest tests/conformance/test_determinism.py -k golden_digest` on a tree whose engine
  change is already committed. The run prints `new`, `unchanged` or `changed` for each key. Commit only
  `golden_digests.json`. The commit message must list every changed or new key and name the engine commit that
  justifies the change (a trace-verified fix, a data change or a deliberate model change). Never fold a
  regeneration into a merge, a conflict resolution or an engine commit.
- Python and numpy are pinned in `pyproject.toml` because digests depend on them. A version bump that changes
  goldens follows the same rule.
