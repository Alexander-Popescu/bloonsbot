"""The league: every change to the bot is judged by simulated games against recorded pro seats.

A pro seat (one slot of a recorded pro match) replays its recorded inputs; the bot takes the other slot. The
champion and each challenger play the same fixtures; a paired sequential test decides promotion. The winners'
per-round ranges from the same recordings are the reference the scorecard compares with. Specification:
``docs/PLAN_2026-11-12_LEAGUE.md``; buildable design: ``docs/league/DESIGN.md``. All league data lives under the main
checkout's ``game_data/league/`` (:func:`bloonsim.league.paths.league_dir`).

Modules (``tools/league.py`` dispatches the subcommands):

* :mod:`~bloonsim.league.paths`: the league directory and its file names;
* :mod:`~bloonsim.league.stats`: Wilson, Elo, SPRT, quantiles, paired W/D/L, the bot's score of a result;
* :mod:`~bloonsim.league.pool`: seats, fixtures and the deterministic schedule (``pool``);
* :mod:`~bloonsim.league.reference`: the winners' per-round ranges (``reference``);
* later briefs: ``bots``, ``row``, ``game``, ``version``, ``queue``, ``verdict``, ``runner``, ``report``,
  ``takeover``, ``scorecard``, ``losses``, ``ledger``.
"""
