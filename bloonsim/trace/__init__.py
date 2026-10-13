"""Ground-truth traces of the real game (``tools/trace/recorder.cpp``) and their comparison with the simulator.

* :mod:`.format`     record schemas of the ``.btrace`` format (mirrors recorder.cpp)
* :mod:`.reader`     streaming parser -> :class:`~.reader.Frame`
* :mod:`.writer`     writer (sim export, tests)
* :mod:`.sim_export` sim state -> the same records
* :mod:`.view`       canonical comparable view + field comparison
* :mod:`.inputs`     timed inputs ``(tick, player, action)``: JSON, replays, derivation from a trace
* :mod:`.diff`       replay in the sim and report the first divergent tick / entity / field (CLI)

Operator guide: docs/ground_truth/RUNBOOK.md.
"""
