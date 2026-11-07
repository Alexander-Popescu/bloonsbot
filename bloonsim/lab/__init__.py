"""The labs: background forks that keep the status tables of the decision core current
(``docs/PLAN_2026-11-07_PRUNE_AND_TABLES.md`` §2.1-§2.5). The labs never wait for a decision and the core never
waits for a fork: the core reads whatever rows are current, each row carrying the tick of the state it was computed
from (``base_tick``) and a confidence.

* :mod:`~bloonsim.lab.store`: :class:`~.store.TableSet`, the immutable ``tables/1`` snapshot (the ECO pair of
  ``EcoRow`` and the RUSH / THREAT / ANSWER row tuples, per-table versions, ``top(n)`` for the decision record,
  JSON round trip) and :class:`~.store.TableStore` (copy-on-write ``publish(mutator)``, lock-free ``latest()``).
* :mod:`~bloonsim.lab.scheduler`: :class:`~.scheduler.LabJob` (one row: table, key, deps signature, priority,
  ``build`` -> fork jobs, ``on_result`` -> row) and :class:`~.scheduler.LabScheduler` (a priority heap with
  replacement by key, ``mark_dirty``, the default :func:`~.scheduler.priority_for` policy dirty > never computed >
  overdue > near a decision boundary > stale, ``run_once`` / ``start`` / ``stop``, ``stats``).
* :mod:`~bloonsim.lab.answers` (T3): the ANSWER table's rows, every priced defensive move we could make now
  (:class:`~.answers.AnswerSpec`, :func:`~.answers.enumerate_answers`), :func:`~.answers.apply_answer` (one answer
  applied at enact latency on a clone for the DefenceLab's forks), the board signature that lets answers with the
  same post-apply board share forks, and the first cut of the pro targeting priors (:data:`~.answers.TARGETING_PRIORS`).
* :mod:`~bloonsim.lab.common`: what both labs share: the calibrated kill probability with the bin count behind it,
  branch weights renormalised over the branches that returned, his strongest defence type (the calibration's
  defender-family key).
* :mod:`~bloonsim.lab.offence` (T5): the RUSH table. :class:`~.offence.OffenceLab` enumerates every rush we could
  send now from our ECO row's funding tiers (L0 / L1 / L1b / L2:k, shortest-prefix sells) and forks each on his field
  under his belief types x latency draws, the instant responder and no reaction; a row carries cost, funding,
  ``eco_delta``, calibrated ``p_kill`` / ``p_kill_worst``, E[his lives lost], E[his forced spend], first leak,
  confidence and ``rank``; :func:`~.offence.rows_for_core` is the core's read.
* :mod:`~bloonsim.lab.defence` (T6): the THREAT and ANSWER tables. :class:`~.defence.DefenceLab` forks the hold and
  every answer (``refresh(extra_answers=)``: the economy moves too, T7) against his p-weighted rushes now / +1 / +2 on
  our field; THREAT rows carry P(death | hold) and the best answer, ANSWER rows ``p_death_expected`` (P1),
  ``passes_p1``, ``eco_delta`` and the survive-now / survive-rush / net-eco ranks; :func:`~.defence.rows_for_core`
  is the core's read.
* The decision core that reads them is ``bloonsim.decision_core`` (T7).

**Lanes contract** (``bloonsim/fork/pool.py`` "Lanes"): labs fork only through sessions opened with
``lane="lab"``; the core's forks use the default ``lane="core"``. The pool dispatches every queued core job before any
lab job, keeps ``reserve_core_workers`` workers (default 2 on 4+ workers) free of lab work and never interrupts a
running fork, so a core request waits at most for one lab fork (none with a reserve). Lab callers never block inside
the pool (``session.ready`` polls) and keep at most ``max_inflight`` forks queued there, so their own priorities, not
the pool's FIFO, decide what runs next. Lanes change when a fork runs, never its record nor what the core consumes:
core results and budgets are identical with labs on or off.

``decision_core.runner.LabRunner`` (T7) drives them offline (``tools/replay_session.py --core tables``) and, in its
incremental mode, behind the table player (T9: ``python -m bloonsim --p0 tables``, and ``live.run``, whose default
core it is; the search core is ``live.run --core search``).
"""
