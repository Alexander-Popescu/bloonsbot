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
* The answer enumeration (T3) and the OffenceLab / DefenceLab (T5 / T6) build their rows on these two.

**Lanes contract** (``bloonsim/fork/pool.py`` "Lanes"): labs fork only through sessions opened with
``lane="lab"``; the core's forks use the default ``lane="core"``. The pool dispatches every queued core job before any
lab job, keeps ``reserve_core_workers`` workers (default 2 on 4+ workers) free of lab work and never interrupts a
running fork, so a core request waits at most for one lab fork (none with a reserve). Lab callers never block inside
the pool (``session.ready`` polls) and keep at most ``max_inflight`` forks queued there, so their own priorities, not
the pool's FIFO, decide what runs next. Lanes change when a fork runs, never its record nor what the core consumes:
core results and budgets are identical with labs on or off.

Nothing in the live bot calls the labs yet (T7 wires the core to the store, T9 swaps the live loop).
"""
