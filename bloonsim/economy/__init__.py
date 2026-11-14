"""The economy: the ledger concepts the decisions price (moved out of ``bloonsim/decision``, 2026-11-07).

Modules:

* :mod:`~bloonsim.economy.ledger` (was ``decision/econ.py``): farm and economy rates (``farm_rate``,
  ``economy_parts`` / ``economy_rate``), the bank model (``bank_params`` / ``bank_round`` / ``bank_growth`` /
  ``bank_split`` / ``bank_interest``, :class:`BankLedger`), the remaining rounds and payouts (``rem_rounds``,
  ``rem_payouts``, ``curve_rem_rounds``), ``eco_value``, ``send_penalty``, the MOAB class (``MOAB_CLASS``,
  ``moab_class``), the pro farm curve (``load_farm_curve``, ``farm_curve.json``) and the economy planner ``plan``
  (forks through ``VulnForker.run_econ``);
* :mod:`~bloonsim.economy.curves` (was ``decision/income_curve.py``): the pro income curve (``income_curve.json``:
  ``load_income_curve``, ``target_income``, ``eco_send``; ``tower_count_curve.json`` archived 2026-11-13 under
  ``archive/tower_count_curve/``);
* :mod:`~bloonsim.economy.sells` (out of ``decision/reactions.py``): ``ECO_TOWERS``,
  ``ECO_GROUP_SETS``, ``sell_values``;
* :mod:`~bloonsim.economy.opponent_ledger` (was ``decision/opponent.py``): the farm value per round
  (``_farm_value_per_round``, behind ``ledger.farm_rate``) and the old observable-facts opponent cash ledger
  (``OpponentModel``);
* :mod:`~bloonsim.economy.checkpoints` (was ``decision/checkpoints.py``): the round windows behind
  ``ledger.round_ticks``, the round-start projection and opponent cash bound (``round_start_ticks``,
  ``opponent_bound_at``, read by ``opponent.cash_model``) and the checkpoint reserve schedule R(t).

The ECO table (:mod:`~bloonsim.economy.eco_table`, PLAN_2026-11-07 §2.2; input 1 of the decision core, not called
by the live bot yet):

* ``eco_row(state, side, gd, *, tick=None, cash_interval=None, bank_balances=None) -> EcoRow`` and
  ``eco_rows(state, gd) -> (ours, his)``: one row per side from an engine ``MatchState`` (the live belief or a
  headless match), recomputed every tick in closed form, no fork; pure (the state is not modified).
* ``EcoRow`` (frozen, ``schema`` "eco/1", ``to_dict`` / ``from_dict`` through JSON): cash (his: ``cash_is_estimate``
  with ``cash_interval``), income, ticks to the next payout; ``farms`` (``FarmRow``: tiers, rate per round and per
  payout cycle, uncollected, sell value, next tier price and payback ticks, ``hold_value`` per horizon); ``banks``
  (``BankRow``: balance lower bound, capacity, withdrawable, ``withdraw_delta``); ``defence`` (``DefenceRow``,
  least coverage loss first; coverage = sell-value share, a flagged proxy); ``sellable_eco`` / ``sellable_defence``;
  the liquid tiers ``liquid_l0`` (cash) <= ``liquid_l1`` (+ eco sells, a bank's sale paying its balance) =
  ``liquid_l1_banks`` and
  ``liquid_l2`` (L1 + the defence sells, cumulative); ``eco_sell_order`` (farms by tier, banks last).
* ``e_hold`` per ``horizons`` ("+1", "+2", "+3", "end"): ``search.value.economy`` of the side as it will stand
  right after its k-th payout (cash + payouts, bananas x 0.98, bank deposits and interest, IncomeChange, the
  forward income and farm terms of ``search.value.remaining``, resale), and the liquid value at the pro p50 game
  end; his ``e_hold_lo`` / ``e_hold_hi`` from the cash interval. Within 2 % of real hold forks (the tests).
* ``eco_delta(row, *, spend=0.0, sells=(), withdraws=(), horizon_payouts=3) -> float``: the one pricing function
  the RUSH and ANSWER tables call: ``-spend``, + each sold eco tower's sell value (a bank withdrawn first) - its
  ``hold_value``, + each sold defence tower's sell value, + each withdrawal's ``withdraw_delta``; deterministic.
"""

from bloonsim.economy.curves import eco_send, load_income_curve, target_income
from bloonsim.economy.ledger import (MOAB_CLASS, BankLedger, bank_growth, bank_interest, bank_params, bank_round,
                                     bank_split, curve_rem_rounds, eco_value, economy_parts, economy_rate, farm_rate,
                                     load_farm_curve, moab_class, rem_payouts, rem_rounds, send_penalty)
from bloonsim.economy.sells import ECO_GROUP_SETS, ECO_TOWERS, sell_values

__all__ = ["ECO_GROUP_SETS", "ECO_TOWERS", "MOAB_CLASS", "BankLedger", "bank_growth", "bank_interest", "bank_params",
           "bank_round", "bank_split", "curve_rem_rounds", "eco_send", "eco_value", "economy_parts", "economy_rate",
           "farm_rate", "load_farm_curve", "load_income_curve", "moab_class", "rem_payouts", "rem_rounds",
           "sell_values", "send_penalty", "target_income"]
