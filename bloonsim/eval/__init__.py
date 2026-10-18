"""Adversarial evaluation harness (ROADMAP B5).

The yardstick for the decision layer is best-response opponents (and, later, human replays); scripted mirrors are
only a smoke test. Modules:

* :mod:`.harness` -- player specs, randomised stratified jobs on the strict C++ pool, SPRT batches, summaries;
* :mod:`.stats` -- Wilson intervals, Elo with a 95% interval, SPRT (assumptions in its docstring);
* :mod:`.players` -- pool factories: scripted, decision player, best-response rusher, replay stub, recorder;
* :mod:`.killfinder` -- the kill-finder protocol of the best-response rusher and the greedy stub;
* ``exploiters.json`` -- saved opponent configurations (the later league's pool).

CLI: ``tools/evaluate.py``.
"""
