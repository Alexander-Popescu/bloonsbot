"""The opponent model (PLAN §3B, SPEC §2.2): K replay-fitted defender types with latency distributions
(:mod:`.types`, fitted by :mod:`.fit`), the fork policy that plays a type in the engine's opponent slot
(:mod:`.policy`), the online belief over types (:mod:`.belief`), his affordable rushes (:mod:`.sends`) and the
instant reaction policy shared by the forks and the live player (:mod:`.instant`: the reaction catalogue,
``ReactionPolicy`` / ``ReactionConfig`` / ``ReactionView``, ``IntervalHeads``, ``RushDetector``, ``power_policy``;
moved out of ``decision/reactions.py`` on 2026-11-07, which re-exports it)."""
