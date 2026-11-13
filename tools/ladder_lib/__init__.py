"""The round ladder (``docs/league/ROUND_LADDER.md``): round-capped league games against the pro in the seat.

Modules: ``params`` (the named parameters and the output folders), ``game`` (one ladder game, ``one`` / ``run``),
``ref`` (the pro reference runs P, ``ref``), ``hold`` (the frozen hold test, L2), ``table`` (the verdict and
``TABLE_r<K>.md``), ``fail`` (the per-fixture files), ``diff`` (two versions against each other).

This package is main's (``tools/ladder.py`` appends ``tools/`` to ``sys.path`` after the version's root), and it
imports only the version's ``bloonsim``: no league file is edited.
"""
