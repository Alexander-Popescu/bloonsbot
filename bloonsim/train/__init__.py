"""Training code (G4, ``docs/training/G4_PLAN_2026-10-21.md``): torch trains here, the bot plays the numpy export
(``bloonsim/decision/nets.py``; ``docs/training/INFERENCE.md``).

Rules (tested in ``tests/train/test_nets.py``): torch is imported only inside functions of this package (importing
any module of it never imports torch); nothing under ``bloonsim/decision/`` imports torch or this package's torch
side; ``random`` / ``time`` / ``numpy.random`` attribute access / ``hash()`` are barred as in the rest of
``bloonsim/`` (``tests/conformance/test_registries.py``), RNGs come from ``torch.manual_seed`` or
``from numpy.random import Generator, PCG64, SeedSequence``.

Modules: :mod:`bloonsim.train.torchio` (determinism switch, torch -> npz export, deterministic npz bytes),
:mod:`bloonsim.train.behaviours` (``write_behaviour``: a new behaviour file + its weights).
"""
