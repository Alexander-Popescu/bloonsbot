"""The league of exploiters, stage 4 of G4 (branch ``train-league``; ``docs/training/G4_STAGES45_PLAN_2026-10-23.md``
§3.3, §4.4, §5.1; ``docs/training/LEAGUE.md``; CLI ``tools/league.py``).

One generation ``g`` turns champion ``c_{g-1}`` into a candidate ``lg<g>`` and measures it, in four phases, each
resumable from its own files under the run directory ``DIR`` (default ``docs/training/runs/league/<run>/``):

* ``oracle``: ``exploit_search.search_exploiters`` from the active set of mixture ``lg_{g-1}`` against ``c_{g-1}``
  (on a copy of the pool under ``DIR/g<g>/search/``: the search names its mutants ``xs_g<k>_<j>`` in every run);
  every accepted genome is imported into the pool as ``lg<g>_<search name>`` with the tags ``league`` and
  ``league-g<g>`` and its ``search-confirm`` history row;
* ``replan``: ``lines`` (``planner.search_lines(opponent=)`` against :func:`exploiter_factory` of the mixture's
  top member at the normal kill budget, lines to ``decision/plans/league_g<g>/<map>.json``), ``counters`` (fix
  labels of positions from the previous measurement's streams, the table ``league_g<g>``,
  ``CounterTable.merge`` over ``c_{g-1}``'s table -> ``decision/counters/lg<g>.json.gz``), ``policy`` (the stage-3
  loop warm-started from ``c_{g-1}``; only when ``c_{g-1}`` carries a ``hold_value`` bundle); then the candidate
  ``write_behaviour("lg<g>", base=c_{g-1}, overrides={"plans.suffix", "counter.table"}, arrays=<policy>)``;
* ``measure``: ``tools/exploitability.py`` of the candidate against the active set ``A_g`` on the held-out maps
  (``--update-pool --source league-measure``, streams for the next generation's counters), then for the top 3
  members the paired ``tools/evaluate.py`` run ``c_{g-1}`` vs the candidate on identical draws and the death audit;
* ``accept``: the gate G1-G4 (:func:`gate`); accepted -> ``champions.register(parent=, generation=, mixture=)``;
  either way the mixture ``lg<g>`` for the next generation.

The state ``DIR/league.json`` (§4.4, :class:`LeagueState`) holds one row per generation and phase, names (not
paths) of the behaviours, mixtures and tables it made, and paths relative to ``DIR``; ``locations`` (where the
pool, mixtures, registry, behaviours, tables and lines live; the package's by default) are kept out of the state's
digest. Nothing here reads the wall clock or a global RNG; dates and commits come from the runner's ``stamp``.

The phases run the existing tools through a :class:`Runner`: this module's base class runs what lives in
``bloonsim`` in-process (the exploiter search, the line search, position sampling) and ``tools/league.py``'s
``ToolRunner`` the tools (exploitability, evaluate, counter_table, train_value, death_audit, the unit gate); the
tests plant one that returns planted reports.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Mapping, Sequence

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData

ROOT = Path(__file__).resolve().parents[2]
STATE_SCHEMA = 1
STATE_FILE = "league.json"
RUNS_DIR = ROOT / "docs" / "training" / "runs" / "league"
RESULTS_DIR = ROOT / "docs" / "training" / "results"
PHASES = ("oracle", "replan", "measure", "accept")
REPLAN_MODES = ("lines", "counters", "policy")
LEAGUE_TAG = "league"
#: the counter tables the league commits (G4 plan §4.7)
COMMIT_TABLE_BYTES = 2 * 1024 * 1024
COMPETITIVE_MAPS = ("park", "the_rift", "offside", "shipwreck", "hydro_dam")
#: the members never dropped from a measured active set (the yardstick, §3.2)
YARDSTICK = "br_killfinder"
STAGE4_TAG = "stage4"
#: the behaviour's counter hooks (``champions.stamp`` / ``player`` read ``counter.<hook>``)
COUNTER_HOOKS = ("seed_fixes", "reserve", "defender")
G1_TESTS = ("tests/decision/test_behaviour.py", "tests/decision/test_mixture.py",
            "tests/decision/test_exploiters.py", "tests/train/test_league.py", "tests/conformance")


# ----------------------------------------------------------------------------------------------------------------
# configuration and state
# ----------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class LeagueCfg:
    """The sizes of one league run (§3.3, §5.1 at 8 workers); stored in ``league.json`` and fixed for the run."""

    seed: int = 1
    training_maps: tuple[str, ...] = ("park", "the_rift")
    holdout_maps: tuple[str, ...] = ("offside", "shipwreck", "hydro_dam")
    final_maps: tuple[str, ...] = COMPETITIVE_MAPS
    #: the stop rule's target: accepted generations
    generations: int = 5
    start_mixture: str = "lg0"
    # oracle
    oracle_generations: int = 2
    oracle_lam: int = 8
    screen_games: int = 4
    confirm_top: int = 2
    confirm_games: int = 12
    screen_max_round: int = 30
    confirm_rounds: int | None = None
    # replan
    replan: tuple[str, ...] = ("lines", "counters")
    lines_generations: int = 3
    lines_pop: int = 8
    lines_max_round: int | None = None
    counter_positions: int = 2000
    counter_rounds: tuple[int, int] = (10, 30)
    counter_streams0: str = "docs/training/data/stage1/stage1.streams.pkl"
    counter_policy: str = "newer"
    #: counter hooks the candidate switches on with its table (``counter.<hook> = true``; empty = the champion's own
    #: hooks: a champion without any, champion 0, plays the table not at all)
    counter_hooks: tuple[str, ...] = ()
    policy_generations: int = 2
    policy_games: int = 1000
    # measure
    max_members: int = 10
    measure_games: int = 12
    measure_top: int = 3
    measure_top_games: int = 36
    pair_games: int = 36
    measure_rounds: int | None = None
    # accept
    g2_mean_min: float = 0.0
    g2_lb_min: float = -0.05
    g2_hole: float = 0.15
    plateau: float = 0.02
    # final
    final_games: int = 120
    final_seed: int = 41

    def to_dict(self) -> dict[str, Any]:
        return json.loads(json.dumps(asdict(self)))

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "LeagueCfg":
        names = {f.name: f for f in fields(cls)}
        kw: dict[str, Any] = {}
        for k, v in d.items():
            if k not in names:
                raise ValueError(f"unknown league config key {k!r}")
            kw[k] = tuple(v) if isinstance(v, list) else v
        return cls(**kw)

    def with_(self, **kw: Any) -> "LeagueCfg":
        return LeagueCfg.from_dict({**self.to_dict(), **kw})


@dataclass(frozen=True)
class Locations:
    """Where the league reads and writes the shared files (None = the package's: ``bloonsim/eval/exploiters.json``,
    ``bloonsim/eval/mixtures/``, ``decision/champions.json``, ``decision/behaviours/``, ``decision/counters/``,
    ``decision/plans/``, ``bloonsim/eval/exploiters/``, ``docs/training/results/``). Not part of the state digest."""

    pool: str | None = None
    mixture_dir: str | None = None
    registry: str | None = None
    behaviours_dir: str | None = None
    counters_dir: str | None = None
    plans_dir: str | None = None
    genome_dir: str | None = None
    results_dir: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    # -- resolved paths --
    def pool_path(self) -> Path:
        from bloonsim.eval.harness import EXPLOITERS

        return Path(self.pool) if self.pool else Path(EXPLOITERS)

    def mixture_file(self, name: str) -> Path:
        from bloonsim.eval.mixture import MIXTURE_DIR

        return (Path(self.mixture_dir) if self.mixture_dir else MIXTURE_DIR) / f"{name}.json"

    def mixture_spec(self, name: str) -> str:
        return f"mixture:{name}" if not self.mixture_dir else f"mixture:{self.mixture_file(name).resolve()}"

    def registry_path(self) -> Path:
        from bloonsim.decision.champions import REGISTRY

        return Path(self.registry) if self.registry else REGISTRY

    def behaviour_ref(self, name: str) -> str:
        """What a player spec names: the behaviour name, or its file when ``behaviours_dir`` is set (``default``
        and the package's behaviours stay names)."""
        if not self.behaviours_dir:
            return name
        p = Path(self.behaviours_dir) / f"{name}.json"
        if not p.exists():
            return name
        ref = str(p.resolve())
        if any(c in ref for c in ",=@"):
            raise ValueError(f"behaviour path {ref!r} has a ',', '=' or '@' (a player spec cannot name it)")
        return ref

    def counters_path(self, name: str) -> Path:
        from bloonsim.decision.counters import TABLE_DIR

        return (Path(self.counters_dir) if self.counters_dir else TABLE_DIR) / f"{name}.json.gz"

    def table_ref(self, name: str) -> str:
        return name if not self.counters_dir else str(self.counters_path(name).resolve())

    def plans_root(self) -> Path:
        from bloonsim.decision.lines import PLANS_DIR

        return Path(self.plans_dir) if self.plans_dir else PLANS_DIR

    def genome_root(self) -> Path | None:
        return Path(self.genome_dir) if self.genome_dir else None

    def results_root(self) -> Path:
        return Path(self.results_dir) if self.results_dir else RESULTS_DIR


def run_dir_of(run: str) -> Path:
    """``league_a`` -> ``docs/training/runs/league/league_a``; a path (with a separator) as given."""
    s = str(run)
    return Path(s) if ("/" in s or "\\" in s) else RUNS_DIR / s


def _sha16(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
                          ).hexdigest()[:16]


def file_sha16(p: str | Path) -> str | None:
    q = Path(p)
    return hashlib.sha256(q.read_bytes()).hexdigest()[:16] if q.is_file() else None


@dataclass
class LeagueState:
    """``league.json`` (§4.4): ``run``, ``seed``, the maps, the run's ``config``, the start champion and one row per
    generation (``g``, ``champion_in`` / ``champion_in_id``, ``candidate`` / ``candidate_id``, ``phases`` (oracle,
    replan, measure, accept: each with ``done``), ``champion_out`` / ``champion_out_id``, ``mixture_out``); ``final``
    (the stop-rule measurement) and ``stopped``."""

    run: str
    cfg: LeagueCfg
    start_champion: str
    generations: list[dict[str, Any]] = field(default_factory=list)
    final: dict[str, Any] | None = None
    stopped: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"schema": STATE_SCHEMA, "run": self.run, "seed": self.cfg.seed,
                "training_maps": list(self.cfg.training_maps), "holdout_maps": list(self.cfg.holdout_maps),
                "config": self.cfg.to_dict(), "start_champion": self.start_champion,
                "generations": self.generations, "final": self.final, "stopped": self.stopped}

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "LeagueState":
        if int(d.get("schema", 0)) != STATE_SCHEMA:
            raise ValueError(f"league state schema {d.get('schema')!r} (this code reads {STATE_SCHEMA})")
        return cls(run=str(d["run"]), cfg=LeagueCfg.from_dict(d["config"]), start_champion=str(d["start_champion"]),
                   generations=[dict(x) for x in d.get("generations") or ()], final=d.get("final"),
                   stopped=d.get("stopped"))

    def gen(self, g: int) -> dict[str, Any] | None:
        return next((x for x in self.generations if int(x["g"]) == int(g)), None)

    def digest(self) -> str:
        """sha16 of the state (the test's "same league.json" check; the state holds no wall time)."""
        return _sha16(self.to_dict())


def save_state(state: LeagueState, run_dir: str | Path) -> Path:
    p = Path(run_dir) / STATE_FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state.to_dict(), indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return p


def load_state(run_dir: str | Path) -> LeagueState:
    return LeagueState.from_dict(json.loads((Path(run_dir) / STATE_FILE).read_text(encoding="utf-8")))


# ----------------------------------------------------------------------------------------------------------------
# the exploiter factory (planner.search_lines(opponent=))
# ----------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class ExploiterFactory:
    """A picklable ``Callable[[], Player]`` for ``planner.play_trajectory(opponent=)``: a kill-finder ``br`` genome
    (``genome``: its dict; a ``BestResponsePlayer`` like the exploiter screen's) or any other player spec
    (``spec``: ``eval.players.build_inner``). Built in the worker from the cached GameData; ``label`` names it in
    the searched line's ``meta``."""

    label: str
    genome: Any = None
    spec: str | None = None

    def __call__(self) -> Any:
        from bloonsim.data.gamedata import load_game_data

        gd = load_game_data()
        if self.genome is not None:
            from bloonsim.eval.exploit import ExploiterGenome
            from bloonsim.eval.players import BestResponsePlayer

            return BestResponsePlayer("killfinder", gd=gd, genome=ExploiterGenome.from_dict(dict(self.genome)))
        from bloonsim.eval.harness import FACTORY, parse_spec
        from bloonsim.eval.players import build_inner
        from bloonsim.match.pool import PlayerSpec

        (_, params), = parse_spec(str(self.spec))
        return build_inner(PlayerSpec(factory=FACTORY, params=tuple(sorted(params.items()))), gd)


def _kill_finder_br(spec: str) -> bool:
    from bloonsim.eval.harness import parse_spec

    try:
        (_, params), = parse_spec(spec)
    except ValueError:
        return False
    return params.get("kind") == "br" and params.get("finder", "killfinder") == "killfinder"


def exploiter_factory(spec: str, *, name: str = "member", rung: int | None = 0) -> ExploiterFactory:
    """The factory of a pool member's ``spec``: a kill-finder ``br`` as its genome with the kill budget set to
    ``rung`` of ``eval.exploit.KILL_BUDGETS`` (0 = the ``br_killfinder`` budget, the replan's "normal" rung; None =
    the member's own), any other spec as it is."""
    if _kill_finder_br(spec):
        from bloonsim.eval.exploit import genome_from_spec, set_budget_rung

        g = genome_from_spec(spec, name)
        if rung is not None:
            g = g.renamed(name, kill=tuple(set_budget_rung(dict(g.kill), int(rung)).items()),
                          parent=g.parent, found=g.found)
        return ExploiterFactory(label=f"{name}@rung{rung}" if rung is not None else name, genome=g.to_dict())
    return ExploiterFactory(label=name, spec=spec)


# ----------------------------------------------------------------------------------------------------------------
# helpers: champions, specs, members
# ----------------------------------------------------------------------------------------------------------------

def behaviour_path(name: str, loc: Locations) -> str:
    """The behaviour file (or name) ``load_behaviour`` reads for ``name``."""
    ref = loc.behaviour_ref(name)
    return ref


def champion_id_of(name: str, loc: Locations) -> int | None:
    from bloonsim.decision.behaviour import load_behaviour
    from bloonsim.decision.champions import champion_of

    return champion_of(load_behaviour(behaviour_path(name, loc)), loc.registry_path())


def search_spec(name: str, loc: Locations) -> str:
    """``search@<behaviour>`` (the exploitability / search bot)."""
    return "search" if name == "default" else f"search@{loc.behaviour_ref(name)}"


def pair_bot_spec(name: str, loc: Locations) -> str:
    """The base arm of a paired run with ``--ablate behaviour=<candidate>``: the behaviour **inside the preset**
    (``search:default,behaviour=<b>``; ``search`` for ``default``). ``search@<b>`` would not do: ``variant_spec``
    keeps the ``@<b>`` suffix, ``parse_spec`` appends it after the ablation's ``behaviour=`` and the preset's last
    value wins, so both arms would play ``<b>`` (pinned by a test)."""
    return "search" if name == "default" else f"search:default,behaviour={loc.behaviour_ref(name)}"


def wilson_rows(rows: Mapping[str, Mapping[str, Any]], champion_id: int | None) -> dict[str, float]:
    """member -> the Wilson lower bound of its latest history row against ``champion_id`` (members without one
    left out)."""
    from bloonsim.eval.mixture import latest_row

    out = {}
    for n in sorted(rows):
        r = latest_row(rows[n], champion_id)
        if r is not None:
            out[n] = float(r["wilson"][0])
    return out


def top_member(mixture: Any, rows: Mapping[str, Mapping[str, Any]]) -> str:
    """The mixture member that beats its champion most: the highest best Wilson lower bound against the mixture's
    champion (``mixture.best_row``), then the larger weight, then the name."""
    from bloonsim.eval.mixture import best_row

    def key(n: str) -> tuple:
        r = best_row(rows.get(n) or {}, mixture.champion_id)
        return (-(float(r["wilson"][0]) if r else 0.0), -float(mixture.weights.get(n, 0.0)), n)

    return sorted(mixture.members, key=key)[0]


def active_members(rows: Mapping[str, Mapping[str, Any]], champion_id: int | None, *, include: Sequence[str],
                   max_members: int, floor_lb: float = 0.20) -> list[str]:
    """The measured active set ``A_g`` (§3.3 measure step 1): ``build_mixture``'s active set against
    ``champion_id`` with ``include`` (this generation's accepted genomes and the ``stage4`` members never measured),
    at most ``max_members``: the yardstick and ``include`` always, the rest by the latest lower bound against the
    champion (then name). Sorted by name."""
    from bloonsim.eval.mixture import build_mixture

    inc = [n for n in include if n in rows]
    m = build_mixture(rows, champion_id, name="active", meta="uniform", floor_lb=floor_lb, include=tuple(inc))
    act = list(m.built["active"])
    must = [n for n in act if n in inc or n == YARDSTICK]
    lbs = wilson_rows(rows, champion_id)
    rest = sorted((n for n in act if n not in must), key=lambda n: (-lbs.get(n, 0.0), n))
    keep = must + rest[: max(0, int(max_members) - len(must))]
    return sorted(keep)


def unmeasured_stage4(rows: Mapping[str, Mapping[str, Any]]) -> list[str]:
    return sorted(n for n, r in rows.items() if STAGE4_TAG in (r.get("tags") or ()) and not r.get("history")
                  and not r.get("duplicate_of"))


# ----------------------------------------------------------------------------------------------------------------
# pair statistics and the gate
# ----------------------------------------------------------------------------------------------------------------

def pair_stats(summary: Mapping[str, Any]) -> dict[str, Any]:
    """One paired run (``tools/evaluate.py --ablate`` summary: ``records`` = the base arm, ``ablations[0]`` = the
    candidate): games, the per-game score differences (candidate - base) as ``sum`` / ``sumsq`` (so runs pool),
    their mean and normal 95 % interval, the pair W-D-L, the two arms' scores and the member's rate against each."""
    from bloonsim.eval.stats import Z95

    base = list(summary.get("records") or ())
    abl = (summary.get("ablations") or [None])[0]
    if not abl:
        raise ValueError("a paired summary needs ablations[0] (tools/evaluate.py --ablate)")
    var = list(abl.get("records") or ())
    if len(var) != len(base):
        raise ValueError(f"paired arms of different lengths: {len(base)} vs {len(var)}")
    d = [float(b["score"]) - float(a["score"]) for a, b in zip(base, var)]
    n = len(d)
    s, ss = sum(d), sum(x * x for x in d)
    mean = s / n if n else 0.0
    sd = math.sqrt(max(0.0, (ss - n * mean * mean) / (n - 1))) if n > 1 else 0.0
    half = Z95 * sd / math.sqrt(n) if n else 0.0
    bs = sum(float(r["score"]) for r in base) / n if n else None
    vs = sum(float(r["score"]) for r in var) / n if n else None
    return {"games": n, "sum": s, "sumsq": ss, "mean": mean, "ci": [mean - half, mean + half],
            "pairs_wdl": [sum(1 for x in d if x > 0), sum(1 for x in d if x == 0), sum(1 for x in d if x < 0)],
            "base_score": bs, "candidate_score": vs,
            "member_rate_vs_base": None if bs is None else 1.0 - bs,
            "member_rate_vs_candidate": None if vs is None else 1.0 - vs}


def pooled(pairs: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """The pairs of every member pooled: n, mean difference, its normal 95 % interval, the pair W-D-L and Elo."""
    from bloonsim.eval.stats import WDL, Z95, elo

    n = sum(int(p["games"]) for p in pairs.values())
    s = sum(float(p["sum"]) for p in pairs.values())
    ss = sum(float(p["sumsq"]) for p in pairs.values())
    mean = s / n if n else 0.0
    sd = math.sqrt(max(0.0, (ss - n * mean * mean) / (n - 1))) if n > 1 else 0.0
    half = Z95 * sd / math.sqrt(n) if n else 0.0
    w = sum(int(p["pairs_wdl"][0]) for p in pairs.values())
    dd = sum(int(p["pairs_wdl"][1]) for p in pairs.values())
    lo = sum(int(p["pairs_wdl"][2]) for p in pairs.values())
    return {"games": n, "mean": mean, "ci": [mean - half, mean + half], "pairs_wdl": [w, dd, lo],
            "pair_elo": elo(WDL(w, dd, lo))}


def elo_excludes_zero(e: Mapping[str, Any] | None) -> bool:
    if not e or e.get("elo") is None:
        return False
    lo, hi = e.get("lo"), e.get("hi")
    return (lo is not None and float(lo) > 0.0) or (hi is not None and float(hi) < 0.0)


def gate(measure: Mapping[str, Any], cfg: LeagueCfg, g1: Mapping[str, Any]) -> dict[str, Any]:
    """The acceptance gate (§3.3 ``accept``) on a generation's measure row: G1 the unit gate passed; G2 pooled over
    the pairs, mean difference >= ``g2_mean_min`` and its 95 % lower bound > ``g2_lb_min``, and no member's rate
    against the candidate above its rate against the previous champion by more than ``g2_hole`` (no new hole); G3
    no held-death of the candidate in any pair log; G4 (reported, not gating) the best active member's Wilson upper
    bound on the held-out maps. Returns ``{ok, reasons, g1, g2, g3, g4}``."""
    reasons: list[str] = []
    passed = bool(g1.get("passed"))
    if not passed:
        reasons.append(f"G1: the unit gate did not pass ({g1.get('detail') or g1.get('source') or 'failed'})")
    pairs = dict(measure.get("pairs") or {})
    if not pairs:
        reasons.append("G2: no paired run")
        p = {"games": 0, "mean": 0.0, "ci": [0.0, 0.0], "pairs_wdl": [0, 0, 0], "pair_elo": None}
    else:
        p = pooled(pairs)
    holes = []
    for m in sorted(pairs):
        r = pairs[m]
        a, b = r.get("member_rate_vs_base"), r.get("member_rate_vs_candidate")
        if a is not None and b is not None and float(b) - float(a) > float(cfg.g2_hole) + 1e-12:
            holes.append({"member": m, "vs_base": a, "vs_candidate": b, "jump": float(b) - float(a)})
    if pairs:
        if p["mean"] < float(cfg.g2_mean_min):
            reasons.append(f"G2: mean pair score difference {p['mean']:+.3f} < {cfg.g2_mean_min:+.3f}")
        if not p["ci"][0] > float(cfg.g2_lb_min):
            reasons.append(f"G2: the 95 % lower bound {p['ci'][0]:+.3f} <= {cfg.g2_lb_min:+.3f}")
    for h in holes:
        reasons.append(f"G2: new hole: {h['member']} rate vs the candidate {h['vs_candidate']:.3f} vs "
                       f"{h['vs_base']:.3f} against the previous champion (+{h['jump']:.3f} > {cfg.g2_hole:.2f})")
    held = {m: int(r.get("held_deaths_candidate") or 0) for m, r in sorted(pairs.items())}
    if sum(held.values()) > 0:
        reasons.append(f"G3: {sum(held.values())} held-death(s) of the candidate ({held})")
    g4 = dict(measure.get("held_out") or {})
    return {"ok": not reasons, "reasons": reasons, "g1": dict(g1),
            "g2": {**p, "holes": holes, "mean_min": cfg.g2_mean_min, "lb_min": cfg.g2_lb_min, "hole": cfg.g2_hole},
            "g3": {"held_deaths": held, "total": sum(held.values())},
            "g4": {"best_ub": g4.get("best_ub"), "best_ub_member": g4.get("best_ub_member"),
                   "best_lb": g4.get("best_lb"), "best_lb_member": g4.get("best_lb_member"),
                   "best_wins": g4.get("best_wins")}}


def stop_reason(state: LeagueState) -> str | None:
    """The stop rule (§3.3): ``cfg.generations`` accepted; two consecutive refused generations; two consecutive
    accepted generations whose G4 (the held-out upper bound) differs by <= ``cfg.plateau`` while a held-out member
    still wins games. None = continue. Only finished generations (``accept`` done) count."""
    cfg = state.cfg
    done = [x for x in state.generations if (x.get("phases") or {}).get("accept", {}).get("done")]
    oks = [bool(x["phases"]["accept"]["ok"]) for x in done]
    if sum(oks) >= int(cfg.generations):
        return f"{int(cfg.generations)} generations accepted"
    if len(oks) >= 2 and not oks[-1] and not oks[-2]:
        return "two consecutive generations refused"
    if len(done) >= 2 and oks[-1] and oks[-2] and int(done[-1]["g"]) == int(done[-2]["g"]) + 1:
        a = done[-1]["phases"]["accept"]["g4"]
        b = done[-2]["phases"]["accept"]["g4"]
        if a.get("best_ub") is not None and b.get("best_ub") is not None \
                and abs(float(a["best_ub"]) - float(b["best_ub"])) <= float(cfg.plateau) + 1e-12 \
                and int(a.get("best_wins") or 0) > 0:
            return (f"plateau: G4 {b['best_ub']:.3f} -> {a['best_ub']:.3f} (within {cfg.plateau}) while "
                    f"{a.get('best_ub_member')} still wins on the held-out maps")
    return None


def next_modes(state: LeagueState, g: int, requested: Sequence[str]) -> tuple[list[str], str | None]:
    """The replan modes of generation ``g`` (§3.3 "Refused"): ``requested``, except after a refused generation
    ``g - 1`` the lines / counters part becomes the other set (``counters`` after a ``lines,counters`` refusal,
    ``lines`` after a ``counters`` one, both after a ``lines`` one), so two refusals never repeat one recipe;
    ``policy`` kept as requested. Returns (modes in :data:`REPLAN_MODES` order, the rule applied or None)."""
    req = [m for m in REPLAN_MODES if m in set(requested)]
    bad = sorted(set(requested) - set(REPLAN_MODES))
    if bad:
        raise ValueError(f"unknown replan modes {bad} (one of {REPLAN_MODES})")
    prev = state.gen(g - 1)
    acc = ((prev or {}).get("phases") or {}).get("accept") or {}
    if prev is None or not acc.get("done") or acc.get("ok"):
        return req, None
    pm = {m for m in ((prev.get("phases") or {}).get("replan") or {}).get("modes") or () if m != "policy"}
    lc = {"counters"} if pm == {"lines", "counters"} else {"lines"} if pm == {"counters"} else {"lines", "counters"}
    out = [m for m in REPLAN_MODES if m in lc or (m == "policy" and "policy" in req)]
    return out, f"after the refusal of generation {g - 1} ({','.join(sorted(pm)) or '-'}): {','.join(out)}"


# ----------------------------------------------------------------------------------------------------------------
# the runner
# ----------------------------------------------------------------------------------------------------------------

class Runner:
    """The phases' entry points. In-process here: the exploiter search, the line search and the position sample;
    the tool-backed ones are ``tools/league.py``'s ``ToolRunner`` (tests plant their own)."""

    def __init__(self, *, workers: int | None = None, log: Callable[[str], None] | None = None) -> None:
        self.workers = workers
        self._log = log or (lambda _m: None)
        self._gd: Any = None

    def log(self, msg: str) -> None:
        self._log(msg)

    def gd(self) -> "GameData":
        if self._gd is None:
            from bloonsim.data.gamedata import load_game_data

            self._gd = load_game_data()
        return self._gd

    def stamp(self) -> dict[str, Any]:
        """``{date, commit}`` for pool rows, mixtures and registry entries (the tool: today and HEAD)."""
        return {"date": None, "commit": None}

    def search(self, cfg: Any, *, resume: bool) -> Any:
        from bloonsim.eval.exploit_search import search_exploiters

        return search_exploiters(cfg, self.gd(), resume=resume, progress=self.log)

    def search_lines(self, **kw: Any) -> Any:
        from bloonsim.decision.planner import search_lines

        return search_lines(gd=self.gd(), log=self.log, workers=self.workers, **kw)

    def counter_positions(self, streams_path: str, out_prefix: str, *, n: int, rounds: tuple[int, int],
                          seed: int) -> str:
        """Positions from a measurement's streams: rounds ``rounds`` (inclusive), both sides, one tick per
        (stream, round) drawn with ``seed``, cut to ``n`` evenly spaced (``counter_table.py label --n``'s rule);
        written with a copy of the streams next to them. Returns the positions file."""
        from bloonsim.decision.positions import read_streams, sample_positions, write_positions

        streams = read_streams(streams_path)
        pos = sample_positions(streams, buckets=range(int(rounds[0]), int(rounds[1]) + 1), per_bucket=1,
                               sides=(0, 1), seed=int(seed), workers=int(self.workers or 0), gd=self.gd(),
                               streams_path=streams_path)
        if n and len(pos) > n:
            pos = [pos[(j * len(pos)) // int(n)] for j in range(int(n))]
        pj, _ = write_positions(out_prefix, pos, streams)
        return str(pj)

    # -- tool-backed (tools/league.py ToolRunner) --
    def counter_label(self, argv: list[str]) -> None:
        raise NotImplementedError("counter_table.py label: tools/league.py ToolRunner")

    def counter_build(self, argv: list[str]) -> None:
        raise NotImplementedError("counter_table.py build: tools/league.py ToolRunner")

    def train_value(self, argv: list[str]) -> None:
        raise NotImplementedError("train_value.py loop: tools/league.py ToolRunner")

    def exploitability(self, argv: list[str]) -> dict[str, Any]:
        raise NotImplementedError("exploitability.py: tools/league.py ToolRunner")

    def evaluate(self, argv: list[str]) -> dict[str, Any]:
        raise NotImplementedError("evaluate.py: tools/league.py ToolRunner")

    def death_audit(self, summary: Mapping[str, Any], logs: str | None) -> dict[str, Any]:
        raise NotImplementedError("death_audit.audit: tools/league.py ToolRunner")

    def unit_gate(self, behaviour: str) -> dict[str, Any]:
        raise NotImplementedError("the G1 unit gate: tools/league.py ToolRunner")


def variant_arm(audit: Mapping[str, Any]) -> dict[str, Any]:
    """The candidate's arm of a death audit (``v1:<flag>``; the base arm is ``base``)."""
    arms = dict(audit.get("arms") or {})
    keys = sorted(k for k in arms if k.startswith("v1"))
    if not keys:
        raise ValueError(f"no variant arm in the death audit ({sorted(arms)})")
    return arms[keys[0]]


# ----------------------------------------------------------------------------------------------------------------
# the league
# ----------------------------------------------------------------------------------------------------------------

class League:
    """One league run in ``run_dir`` (module docstring). ``resume``: continue an existing ``league.json`` (its
    config must equal ``cfg`` when one is given); without it an existing state is refused."""

    def __init__(self, run_dir: str | Path, runner: Runner, *, cfg: LeagueCfg | None = None,
                 loc: Locations | None = None, resume: bool = False, start_champion: str | None = None,
                 run: str | None = None) -> None:
        self.dir = Path(run_dir)
        self.runner = runner
        self.loc = loc or Locations()
        sp = self.dir / STATE_FILE
        if sp.is_file():
            if not resume:
                raise FileExistsError(f"{sp} exists: pass --resume to continue that run")
            self.state = load_state(self.dir)
            if cfg is not None and cfg.to_dict() != self.state.cfg.to_dict():
                diff = sorted(k for k, v in cfg.to_dict().items() if self.state.cfg.to_dict().get(k) != v)
                raise ValueError(f"{sp}: the run's config differs in {diff}")
            if start_champion is not None and start_champion != self.state.start_champion:
                raise ValueError(f"{sp}: the run started from {self.state.start_champion!r}, not {start_champion!r}")
        else:
            if start_champion is None:
                raise ValueError("a new league run needs the start champion (--champion)")
            self.state = LeagueState(run=run or self.dir.name, cfg=cfg or LeagueCfg(), start_champion=start_champion)
            self.save()

    @property
    def cfg(self) -> LeagueCfg:
        return self.state.cfg

    def save(self) -> None:
        save_state(self.state, self.dir)

    def rel(self, p: str | Path) -> str:
        q = Path(p)
        try:
            return str(q.resolve().relative_to(self.dir.resolve()))
        except ValueError:
            return str(q)

    def gdir(self, g: int) -> Path:
        return self.dir / f"g{int(g)}"

    def substep(self, path: Path, fn: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        """A sub-step's row from its own file ``path`` when an earlier run finished it (a state file cut short
        resumes without redoing the work), else ``fn()`` written there."""
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
        out = fn()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(out, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")
        return out

    # -- generations --
    def _row(self, g: int) -> dict[str, Any]:
        row = self.state.gen(g)
        if row is not None:
            return row
        if g != len(self.state.generations) + 1:
            raise ValueError(f"generation {g}: the run has {len(self.state.generations)} generations")
        if g > 1:
            prev = self.state.gen(g - 1) or {}
            if not ((prev.get("phases") or {}).get("accept") or {}).get("done"):
                raise ValueError(f"generation {g}: generation {g - 1} is not accepted or refused yet")
            champ, mix = str(prev["champion_out"]), str(prev["mixture_out"])
        else:
            champ, mix = self.state.start_champion, self.cfg.start_mixture
        cid = champion_id_of(champ, self.loc)
        if cid is None:
            raise ValueError(f"champion {champ!r} is not registered in {self.loc.registry_path()} (G4 stages-4/5 plan "
                             "§5.1 step 0: register it first)")
        from bloonsim.decision.champions import champions

        used = [int(e["id"]) for e in champions(self.loc.registry_path())]
        used += [int(x["candidate_id"]) for x in self.state.generations]
        row = {"g": int(g), "champion_in": champ, "champion_in_id": int(cid), "mixture_in": mix,
               "candidate": f"lg{int(g)}", "candidate_id": max(used) + 1, "phases": {}, "champion_out": None,
               "champion_out_id": None, "mixture_out": None}
        self.state.generations.append(row)
        self.save()
        return row

    def generation(self, g: int, phases: Sequence[str], *, replan: Sequence[str] | None = None,
                   g1: str | None = None) -> dict[str, Any]:
        """Run ``phases`` of generation ``g`` in order (a phase whose row is ``done`` is skipped)."""
        bad = sorted(set(phases) - set(PHASES))
        if bad:
            raise ValueError(f"unknown phases {bad} (one of {PHASES})")
        row = self._row(g)
        for ph in [p for p in PHASES if p in phases]:
            if (row["phases"].get(ph) or {}).get("done"):
                self.runner.log(f"generation {g}: {ph} done (resumed)")
                continue
            for before in PHASES[:PHASES.index(ph)]:
                if not (row["phases"].get(before) or {}).get("done"):
                    raise ValueError(f"generation {g}: phase {ph} needs {before} first")
            self.runner.log(f"generation {g}: {ph}")
            if ph == "oracle":
                self.phase_oracle(row)
            elif ph == "replan":
                self.phase_replan(row, replan)
            elif ph == "measure":
                self.phase_measure(row)
            else:
                self.phase_accept(row, g1)
        return row

    def next_generation(self) -> int:
        gs = self.state.generations
        if gs and not ((gs[-1].get("phases") or {}).get("accept") or {}).get("done"):
            return int(gs[-1]["g"])
        return len(gs) + 1

    def loop(self, *, replan: Sequence[str] | None = None, g1: str | None = None,
             max_generations: int | None = None) -> str:
        """Generations until the stop rule (:func:`stop_reason`) or ``max_generations`` generations in all."""
        while True:
            why = stop_reason(self.state)
            if why is not None:
                self.state.stopped = why
                self.save()
                return why
            g = self.next_generation()
            if max_generations is not None and g > int(max_generations):
                return f"max {max_generations} generations"
            self.generation(g, PHASES, replan=replan, g1=g1)

    # -- phase oracle --
    def phase_oracle(self, row: dict[str, Any]) -> None:
        from bloonsim.eval.exploit import genome_spec, load_genome, save_genome
        from bloonsim.eval.exploit_search import SearchCfg, read_pool, write_pool
        from bloonsim.eval.mixture import POOL_SCHEMA, load_mixture
        from bloonsim.decision.lines import plan_path

        g, cfg = int(row["g"]), self.cfg
        out = self.gdir(g) / "search"
        out.mkdir(parents=True, exist_ok=True)
        pool_path = self.loc.pool_path()
        scratch = out / "pool.json"
        if not scratch.is_file():  # the search accepts into this copy (its mutant names repeat across runs)
            scratch.write_bytes(pool_path.read_bytes())
        mix = load_mixture(self.loc.mixture_file(row["mixture_in"]))
        start = list(mix.built.get("active") or mix.members)
        line_kind = "plan" if all(plan_path(m).is_file() for m in cfg.training_maps) else "meta"
        stamp = self.runner.stamp()
        scfg = SearchCfg(champion_id=int(row["champion_in_id"]), bot_spec=search_spec(row["champion_in"], self.loc),
                         maps=tuple(cfg.training_maps), screen_line=line_kind,
                         generations=int(cfg.oracle_generations), lam=int(cfg.oracle_lam),
                         screen_games=int(cfg.screen_games), confirm_top=int(cfg.confirm_top),
                         confirm_games=int(cfg.confirm_games), seed=int(cfg.seed) + g, workers=self.runner.workers,
                         out_dir=str(out), start_members=tuple(start), max_round=int(cfg.screen_max_round),
                         confirm_rounds=cfg.confirm_rounds, pool_path=str(scratch), genome_dir=str(out / "accepted"),
                         stamp=tuple(sorted((k, v) for k, v in stamp.items() if v is not None)))
        st = self.runner.search(scfg, resume=True)
        pool = read_pool(pool_path)
        spool = read_pool(scratch)
        accepted: dict[str, Any] = {}
        for n in st.accepted:
            new = f"lg{g}_{n}"
            gen = load_genome(out / "accepted" / f"{n}.json")
            final = gen.renamed(new, parent=gen.parent, found=gen.found)
            groot = self.loc.genome_root()
            gpath = save_genome(final, (groot / f"{new}.json") if groot is not None else None)
            member = json.loads(json.dumps(spool["members"][n]))
            member["spec"] = genome_spec(final) if groot is None else genome_spec(final, gpath)
            member["tags"] = [LEAGUE_TAG, f"league-g{g}"]
            pool["members"][new] = member
            info = st.genomes[n]
            accepted[new] = {"search_name": n, "parent": gen.parent, "op": info.get("op"),
                             "generation": info.get("generation"),
                             "confirm_lb": (info.get("confirm") or {}).get("wilson", [None])[0],
                             "screen": (info.get("screen") or {}).get("score")}
        if accepted:
            pool["schema"] = POOL_SCHEMA
            write_pool(pool_path, pool)
        row["phases"]["oracle"] = {"state": self.rel(out / "search.json"), "start_members": start,
                                   "screen_line": line_kind, "generations": int(st.generation),
                                   "stopped": st.stopped, "best": dict(st.best), "accepted": accepted, "done": True}
        self.save()

    # -- phase replan --
    def _plans_dir_of(self, behaviour: str) -> Path | None:
        from bloonsim.decision.behaviour import load_behaviour

        suf = load_behaviour(behaviour_path(behaviour, self.loc)).get("plans.suffix")
        return (self.loc.plans_root() / str(suf)) if suf else None

    def phase_replan(self, row: dict[str, Any], requested: Sequence[str] | None) -> None:
        g, cfg = int(row["g"]), self.cfg
        rp = row["phases"].setdefault("replan", {})
        if "modes" not in rp:
            modes, rule = next_modes(self.state, g, requested if requested is not None else cfg.replan)
            rp.update({"modes": modes, "rule": rule})
            self.save()
        modes = list(rp["modes"])
        overrides: dict[str, Any] = {}
        arrays = None
        sub = self.gdir(g) / "replan"
        if "lines" in modes:
            if not (rp.get("plans") or {}).get("done"):
                rp["plans"] = self.substep(sub / "lines.json", lambda: self._replan_lines(row))
                self.save()
            overrides["plans.suffix"] = f"league_g{g}"
        if "counters" in modes:
            ct = rp.get("counter_table") or {}
            if not ct.get("done"):
                rp["counter_table"] = ct = self._replan_counters(row, ct)
                self.save()
            if ct.get("merged"):
                overrides["counter.table"] = self.loc.table_ref(f"lg{g}")
                for h in cfg.counter_hooks:
                    if h not in COUNTER_HOOKS:
                        raise ValueError(f"counter_hooks: {h!r} is not one of {COUNTER_HOOKS}")
                    overrides[f"counter.{h}"] = True
        if "policy" in modes:
            pol = rp.get("policy") or {}
            if not pol.get("done"):
                rp["policy"] = pol = self.substep(sub / "policy.json", lambda: self._replan_policy(row))
                self.save()
            if pol.get("arrays"):
                from bloonsim.train.model import load_arrays

                arrays = load_arrays(self.dir / pol["arrays"])
        rp["candidate"] = self._write_candidate(row, overrides, arrays, modes)
        rp["done"] = True
        self.save()

    def _replan_lines(self, row: dict[str, Any]) -> dict[str, Any]:
        from bloonsim.decision.lines import PLANS_DIR, save_line, stored_line
        from bloonsim.decision.planner import EvalConfig, _with_previous
        from bloonsim.eval.harness import load_exploiter_entries
        from bloonsim.eval.mixture import load_mixture

        g, cfg = int(row["g"]), self.cfg
        mix = load_mixture(self.loc.mixture_file(row["mixture_in"]))
        rows = load_exploiter_entries(self.loc.pool_path())
        top = top_member(mix, rows)
        factory = exploiter_factory(str(rows[top]["spec"]), name=top, rung=0)
        src = self._plans_dir_of(row["champion_in"])
        starts = {}
        for m in cfg.training_maps:
            ln = stored_line(m, src) if src is not None else None
            if ln is None:
                ln = stored_line(m, self.loc.plans_dir or PLANS_DIR)
            if ln is not None:
                starts[m] = ln
        kw: dict[str, Any] = {"kinds": ("adversary", "eco")}
        if cfg.lines_max_round is not None:
            kw["max_round"] = int(cfg.lines_max_round)
        ecfg = EvalConfig(**kw)
        logs = self.runner.search_lines(maps=list(cfg.training_maps), start=starts or None, ecfg=ecfg,
                                        generations=int(cfg.lines_generations), pop=int(cfg.lines_pop),
                                        seed=int(cfg.seed) + g, opponent=factory)
        out = self.loc.plans_root() / f"league_g{g}"
        out.mkdir(parents=True, exist_ok=True)
        maps: dict[str, Any] = {}
        for m in cfg.training_maps:
            lg = logs[m]
            p = save_line(_with_previous(lg.best_line, starts.get(m)), out / f"{m}.json")
            maps[m] = {"file": f"league_g{g}/{m}.json", "sha16": file_sha16(p), "start_key": list(lg.start.key()),
                       "best_key": list(lg.best.key()), "improved": lg.best.key() < lg.start.key()}
        base_dir = src if src is not None else (self.loc.plans_root())
        copied = []
        for p in sorted(Path(base_dir).glob("*.json")):  # the maps not re-planned keep c_{g-1}'s line
            if p.stem not in maps:
                (out / p.name).write_bytes(p.read_bytes())
                copied.append(p.stem)
        return {"opponent": factory.label, "top_member": top, "seed": int(cfg.seed) + g, "maps": maps,
                "copied": copied, "done": True}

    def _base_table(self, behaviour: str) -> str | None:
        from bloonsim.decision.behaviour import load_behaviour

        b = load_behaviour(behaviour_path(behaviour, self.loc))
        t = b.get("counter.table")
        if t is None and any(b.get(f"counter.{k}", False) for k in ("seed_fixes", "reserve", "defender")):
            t = "v1"
        return None if t is None else str(t)

    def _replan_counters(self, row: dict[str, Any], ct: dict[str, Any]) -> dict[str, Any]:
        from bloonsim.decision.counters import CounterTable, table_path, write_table

        g, cfg = int(row["g"]), self.cfg
        cdir = self.gdir(g) / "counters"
        cdir.mkdir(parents=True, exist_ok=True)
        ct = dict(ct)
        if g == 1:
            streams = Path(cfg.counter_streams0)
            streams = streams if streams.is_absolute() else ROOT / streams
        else:
            streams = self.gdir(g - 1) / "measure" / "streams.streams.pkl"
        if not ct.get("positions"):
            if not streams.is_file():
                return {"skipped": f"no measurement streams {self.rel(streams)}", "done": True}

            def positions() -> dict[str, Any]:
                pj = self.runner.counter_positions(str(streams), str(cdir / "positions"),
                                                   n=int(cfg.counter_positions), rounds=tuple(cfg.counter_rounds),
                                                   seed=g)
                return {"positions": self.rel(pj), "streams": self.rel(streams)}

            ct.update(self.substep(cdir / "positions.done.json", positions))
            row["phases"]["replan"]["counter_table"] = ct
            self.save()
        labels = cdir / "fixforks.jsonl.gz"
        if not ct.get("labels"):
            def label() -> dict[str, Any]:
                argv = ["label", "--positions", str(self.dir / ct["positions"]), "--out", str(labels)]
                if self.runner.workers is not None:
                    argv += ["--workers", str(self.runner.workers)]
                self.runner.counter_label(argv)
                return {"labels": self.rel(labels)}

            ct.update(self.substep(cdir / "labels.done.json", label))
            row["phases"]["replan"]["counter_table"] = ct
            self.save()
        new_path = cdir / f"league_g{g}.json.gz"
        self.runner.counter_build(["build", "--labels", str(labels), "--out", str(new_path),
                                   "--name", f"league_g{g}"])
        new = CounterTable.load(str(new_path.resolve()))
        bname = self._base_table(row["champion_in"])
        base = None
        base_info: dict[str, Any] | None = None
        if bname is not None:
            bp = table_path(bname)
            base_info = {"name": bname, "sha16": file_sha16(bp)}
            if bp.exists():
                base = CounterTable.load(bname)
        merged = CounterTable.merge(base, new, name=f"lg{g}", policy=cfg.counter_policy)
        dest = self.loc.counters_path(f"lg{g}")
        sha = write_table(merged, dest)
        size = dest.stat().st_size
        ct.update({"base": base_info, "new": {"name": f"league_g{g}", "sha16": new.hash, "rows": len(new.rows)},
                   "merged": {"name": f"lg{g}", "sha16": sha, "rows": len(merged["rows"]), "bytes": size,
                              "commit": size <= COMMIT_TABLE_BYTES, "counts": merged["built"]["merge"]},
                   "policy": cfg.counter_policy, "done": True})
        return ct

    def _replan_policy(self, row: dict[str, Any]) -> dict[str, Any]:
        from bloonsim.decision.behaviour import load_behaviour
        from bloonsim.train.loop import LoopCfg, behaviour_path as loop_behaviour_path

        g, cfg = int(row["g"]), self.cfg
        b = load_behaviour(behaviour_path(row["champion_in"], self.loc))
        if "hold_value" not in b.fns:
            return {"skipped": f"{row['champion_in']} carries no hold_value bundle (stage 3 first)", "done": True}
        run = self.gdir(g) / "policy"
        name = f"lg{g}_policy"
        opp = f"self:0.35,past:0.10,{self.loc.mixture_spec(row['mixture_in'])}:0.40,meta:0.15"
        argv = ["loop", "--run", str(run), "--generations", str(cfg.policy_generations), "--games",
                str(cfg.policy_games), "--base", behaviour_path(row["champion_in"], self.loc), "--opponents", opp,
                "--maps", ",".join(cfg.training_maps), "--holdout-maps", ",".join(cfg.holdout_maps),
                "--seed", str(int(cfg.seed) + g), "--name", name, "--resume"]
        if self.runner.workers is not None:
            argv += ["--workers", str(self.runner.workers)]
        self.runner.train_value(argv)
        last = loop_behaviour_path(LoopCfg(run_dir=str(run), name=name), int(cfg.policy_generations) - 1)
        return {"run": self.rel(run), "behaviour": last.stem, "arrays": self.rel(last.with_suffix(".npz")),
                "opponents": opp, "done": True}

    def _write_candidate(self, row: dict[str, Any], overrides: Mapping[str, Any], arrays: Any,
                         modes: Sequence[str]) -> dict[str, Any]:
        from bloonsim.decision.behaviour import load_behaviour
        from bloonsim.train.behaviours import write_behaviour

        g = int(row["g"])
        doc = (f"league generation {g} candidate (bloonsim/train/league.py): {row['champion_in']} re-planned against "
               f"mixture {row['mixture_in']} with {','.join(modes) or 'nothing'}")
        p = write_behaviour(row["candidate"], base=behaviour_path(row["champion_in"], self.loc),
                            overrides=dict(overrides), arrays=arrays, doc=doc, out_dir=self.loc.behaviours_dir,
                            overwrite=True)
        b = load_behaviour(p)
        inert = []
        suf = overrides.get("plans.suffix")
        if suf and not any((self.loc.plans_root() / str(suf)).glob("*.json")):
            # [train-followups] the player reads plans.suffix (SearchPlayer's Planner, plans_dir = the suffix dir):
            # inert only when that directory holds no line (every map would play the fallback strategy's line)
            inert.append(f"plans.suffix: {self.loc.plans_root() / str(suf)} holds no line")
        if "counter.table" in overrides and not any(b.get(f"counter.{h}", False) for h in COUNTER_HOOKS):
            inert.append("counter.table: every counter hook is off (counter_hooks empty and none in the champion)")
        for msg in inert:
            self.runner.log(f"generation {g}: WARNING candidate override inert: {msg}")
        return {"name": row["candidate"], "hash": b.hash, "overrides": dict(sorted(overrides.items())),
                "weights": {k: getattr(v, "model_hash", "") for k, v in sorted(b.fns.items())}, "inert": inert}

    # -- phase measure --
    def measure_argv(self, row: dict[str, Any], members: Sequence[str]) -> list[str]:
        g, cfg = int(row["g"]), self.cfg
        md = self.gdir(g) / "measure"
        hold = ",".join(cfg.holdout_maps)
        argv = ["--bot", search_spec(row["candidate"], self.loc), "--members", ",".join(members), "--maps", hold,
                "--games", str(cfg.measure_games), "--top", str(cfg.measure_top), "--top-games",
                str(cfg.measure_top_games), "--seed", str(int(cfg.seed) + 100 * g), "--streams-out",
                str(md / "streams"), "--resume", "--champion-id", str(row["candidate_id"]), "--out",
                str(md / "exploitability"), "--update-pool", "--source", "league-measure", "--dedupe",
                "--maps-report", f"held_out={hold}"]
        if self.loc.pool:
            argv += ["--pool", str(self.loc.pool_path())]
        if cfg.measure_rounds is not None:
            argv += ["--rounds", str(cfg.measure_rounds)]
        if self.runner.workers is not None:
            argv += ["--workers", str(self.runner.workers)]
        return argv

    def pair_argv(self, row: dict[str, Any], member: str) -> list[str]:
        g, cfg = int(row["g"]), self.cfg
        pd = self.gdir(g) / "pairs"
        argv = ["--bot", pair_bot_spec(row["champion_in"], self.loc), "--opponent", f"exploiters:{member}",
                "--ablate", f"behaviour={self.loc.behaviour_ref(row['candidate'])}", "--maps",
                ",".join(cfg.holdout_maps), "--max-games", str(cfg.pair_games), "--batch", str(cfg.pair_games),
                "--no-sprt-stop", "--seed", str(int(cfg.seed) + 100 * g), "--log-dir", str(pd / member),
                "--json", str(pd / f"{member}.json"), "--md", str(pd / f"{member}.md")]
        if cfg.measure_rounds is not None:
            argv += ["--rounds", str(cfg.measure_rounds)]
        if self.runner.workers is not None:
            argv += ["--workers", str(self.runner.workers)]
        return argv

    def _measured(self, row: dict[str, Any], members: Sequence[str]) -> bool:
        """Every member has the ``league-measure`` history row of this generation (candidate id, seed): the
        exploitability run finished and updated the pool (a second run would append the rows again)."""
        from bloonsim.eval.harness import load_exploiter_entries

        rows = load_exploiter_entries(self.loc.pool_path())
        seed = int(self.cfg.seed) + 100 * int(row["g"])
        return all(any(h.get("source") == "league-measure" and h.get("champion_id") == int(row["candidate_id"])
                       and h.get("seed") == seed for h in (rows.get(n) or {}).get("history") or ()) for n in members)

    def phase_measure(self, row: dict[str, Any]) -> None:
        from bloonsim.eval.harness import load_exploiter_entries

        g, cfg = int(row["g"]), self.cfg
        ms = row["phases"].setdefault("measure", {})
        if "active" not in ms:
            def active() -> dict[str, Any]:  # a file: the pool changes once the members are measured
                rows = load_exploiter_entries(self.loc.pool_path())
                new = sorted((row["phases"].get("oracle") or {}).get("accepted") or {})
                include = new + [n for n in unmeasured_stage4(rows) if n not in new]
                return {"active": active_members(rows, int(row["champion_in_id"]), include=include,
                                                 max_members=int(cfg.max_members)),
                        "include": include, "candidate_id": int(row["candidate_id"])}

            ms.update(self.substep(self.gdir(g) / "measure" / "active.json", active))
            self.save()
        md = self.gdir(g) / "measure"
        if not ms.get("report"):
            rp = md / "exploitability.json"
            if rp.is_file() and self._measured(row, ms["active"]):
                rep = json.loads(rp.read_text(encoding="utf-8"))  # finished, pool rows written: not again
            else:
                rep = self.runner.exploitability(self.measure_argv(row, ms["active"]))
            blk = (rep.get("blocks") or {}).get("held_out") or {}
            bu, bl = blk.get("best_upper_bound") or {}, blk.get("best_by_lower_bound") or {}
            best_wins = 0
            if bu.get("member"):
                best_wins = int(((blk.get("members") or {}).get(bu["member"]) or {}).get("member_wdl", [0])[0])
            ranked = sorted(rep["members"], key=lambda n: (-rep["members"][n]["stats"]["wilson"][0], n))
            top = list(rep.get("top") or ranked[: int(cfg.measure_top)])
            ms.update({"report": self.rel(md / "exploitability.json"), "top": top,
                       "held_out": {"best_ub": (bu.get("wilson") or [None, None])[1], "best_ub_member": bu.get("member"),
                                    "best_lb": (bl.get("wilson") or [None])[0], "best_lb_member": bl.get("member"),
                                    "best_wins": best_wins},
                       "members": {n: {"rate": rep["members"][n]["stats"]["rate"],
                                       "wilson": rep["members"][n]["stats"]["wilson"],
                                       "games": rep["members"][n]["stats"]["games"]} for n in sorted(rep["members"])},
                       "duplicates": rep.get("duplicates") or {},
                       "near_duplicates": [x for x in rep.get("near_duplicates") or () if x["same"] < x["games"]]})
            self.save()
        pairs = ms.setdefault("pairs", {})
        for m in ms["top"]:
            if m in pairs:
                continue
            jp = self.gdir(g) / "pairs" / f"{m}.json"
            if jp.is_file():
                summary = json.loads(jp.read_text(encoding="utf-8"))
            else:
                jp.parent.mkdir(parents=True, exist_ok=True)
                summary = self.runner.evaluate(self.pair_argv(row, m))
            audit = self.runner.death_audit(summary, str(self.gdir(g) / "pairs" / m))
            (jp.parent / f"{m}.audit.json").write_text(json.dumps(audit, indent=1, sort_keys=True, default=str)
                                                       + "\n", encoding="utf-8")
            st = pair_stats(summary)
            st["held_deaths_candidate"] = len(variant_arm(audit).get("held_deaths") or ())
            st["held_deaths_base"] = len(((audit.get("arms") or {}).get("base") or {}).get("held_deaths") or ())
            st["json"] = self.rel(jp)
            ab = (summary.get("ablations") or [{}])[0]
            st["pair_elo"] = ab.get("pair_elo")
            pairs[m] = st
            self.save()
        ms["done"] = True
        self.save()

    # -- phase accept --
    def phase_accept(self, row: dict[str, Any], g1: str | None) -> None:
        from bloonsim.decision.champions import lookup, register
        from bloonsim.eval.harness import load_exploiter_entries
        from bloonsim.eval.mixture import build_mixture, file_sha16 as mix_sha16, save_mixture

        g = int(row["g"])
        if g1 in ("pass", "fail"):
            g1row = {"passed": g1 == "pass", "source": f"--g1 {g1}"}
        else:
            g1row = dict(self.runner.unit_gate(behaviour_path(row["candidate"], self.loc)))
        dec = gate(row["phases"]["measure"], self.cfg, g1row)
        stamp = self.runner.stamp()
        registered = None
        if dec["ok"]:
            reg = self.loc.registry_path()
            have = lookup(int(row["candidate_id"]), reg)
            if have is None:
                e = register(reg, behaviour=behaviour_path(row["candidate"], self.loc),
                             note=f"league {self.state.run} generation {g}", commit=stamp.get("commit"),
                             champion_id=int(row["candidate_id"]), date=stamp.get("date"),
                             parent=int(row["champion_in_id"]), generation=g, mixture=row["mixture_in"],
                             acceptance={k: dec[k] for k in ("g2", "g3", "g4")})
                registered = int(e["id"])
            else:
                registered = int(have["id"])
            out_name, out_id = row["candidate"], int(row["candidate_id"])
        else:
            out_name, out_id = row["champion_in"], int(row["champion_in_id"])
        rows = load_exploiter_entries(self.loc.pool_path())
        new = [n for n in sorted((row["phases"].get("oracle") or {}).get("accepted") or {}) if n in rows]
        built = {k: v for k, v in stamp.items() if v is not None}
        built["pool_sha16"] = file_sha16(self.loc.pool_path())
        mix = build_mixture(rows, out_id, name=f"lg{g}", meta="lb", include=tuple(new), built=built)
        mp = save_mixture(mix, self.loc.mixture_file(f"lg{g}"))
        from bloonsim.eval.mixture import load_mixture

        row["phases"]["accept"] = {**dec, "registered": registered, "done": True}
        row["champion_out"], row["champion_out_id"] = out_name, out_id
        row["mixture_out"] = f"lg{g}"
        row["mixture_out_info"] = {"sha16": mix_sha16(load_mixture(mp)), "weights": dict(mix.weights),
                                   "active": list(mix.built["active"])}
        self.save()

    # -- final --
    def final_champion(self) -> str:
        acc = [x for x in self.state.generations if ((x.get("phases") or {}).get("accept") or {}).get("ok")]
        if not acc:
            raise ValueError("no accepted generation: nothing to measure against champion 0")
        return str(acc[-1]["candidate"])

    def final_argv(self, *, games: int | None = None) -> list[str]:
        """The stop-rule measurement (§5.1 step 4): champion 0 vs the final champion on identical draws against
        ``mixture:lg0`` on all five maps."""
        cfg = self.cfg
        fd = self.dir / "final"
        n = int(games if games is not None else cfg.final_games)
        argv = ["--bot", pair_bot_spec("default", self.loc), "--opponent", self.loc.mixture_spec(cfg.start_mixture),
                "--ablate", f"behaviour={self.loc.behaviour_ref(self.final_champion())}", "--maps",
                ",".join(cfg.final_maps), "--max-games", str(n), "--no-sprt-stop", "--seed", str(cfg.final_seed),
                "--log-dir", str(fd / "logs"), "--json", str(fd / "eval.json"), "--md", str(fd / "eval.md")]
        if self.runner.workers is not None:
            argv += ["--workers", str(self.runner.workers)]
        return argv

    def final(self, *, games: int | None = None) -> dict[str, Any]:
        fd = self.dir / "final"
        fd.mkdir(parents=True, exist_ok=True)
        jp = fd / "eval.json"
        summary = json.loads(jp.read_text(encoding="utf-8")) if jp.is_file() else self.runner.evaluate(
            self.final_argv(games=games))
        audit = self.runner.death_audit(summary, str(fd / "logs"))
        ab = (summary.get("ablations") or [{}])[0]
        series = g4_series(self.state, self.loc)
        first, last = series[0]["best_ub"], series[-1]["best_ub"]
        falls = first is not None and last is not None and len(series) > 1 and float(last) < float(first)
        pe = ab.get("pair_elo")
        self.state.final = {"champion": self.final_champion(), "games": int(summary.get("games") or 0),
                            "pair_elo": pe, "mean_score_diff": ab.get("mean_score_diff"),
                            "mean_score_diff_ci": ab.get("mean_score_diff_ci"),
                            "held_deaths_candidate": len(variant_arm(audit).get("held_deaths") or ()),
                            "elo_excludes_zero": elo_excludes_zero(pe), "g4_falls": falls,
                            "success": bool(elo_excludes_zero(pe) and falls and (pe or {}).get("elo", 0) > 0),
                            "json": self.rel(jp)}
        self.save()
        return self.state.final


# ----------------------------------------------------------------------------------------------------------------
# report
# ----------------------------------------------------------------------------------------------------------------

def g0_held_out(rows: Mapping[str, Mapping[str, Any]], mixture: Any, holdout: Sequence[str]) -> dict[str, Any]:
    """Generation 0's G4 from the pool's rows against the mixture's champion (the stage-1 measurement): per active
    member its held-out games pooled over the ``by_map`` cells of its latest row, the highest Wilson upper bound."""
    from bloonsim.eval.mixture import latest_row
    from bloonsim.eval.stats import wilson

    best: dict[str, Any] = {"best_ub": None, "best_ub_member": None, "games": 0}
    for n in sorted(mixture.members):
        r = latest_row(rows.get(n) or {}, mixture.champion_id)
        if not r:
            continue
        w = d = k = 0
        for m in holdout:
            c = (r.get("by_map") or {}).get(m)
            if c:
                w, d, k = w + int(c["member_wdl"][0]), d + int(c["member_wdl"][1]), k + int(c["games"])
        if not k:
            continue
        ub = wilson(w + 0.5 * d, k)[1]
        if best["best_ub"] is None or ub > best["best_ub"] + 1e-12:
            best = {"best_ub": ub, "best_ub_member": n, "games": k}
    return best


def g4_series(state: LeagueState, loc: Locations) -> list[dict[str, Any]]:
    """The G4 series: generation 0 (:func:`g0_held_out` of the start mixture) and every measured generation."""
    from bloonsim.eval.harness import load_exploiter_entries
    from bloonsim.eval.mixture import load_mixture

    out = []
    try:
        mix = load_mixture(loc.mixture_file(state.cfg.start_mixture))
        out.append({"g": 0, **g0_held_out(load_exploiter_entries(loc.pool_path()), mix, state.cfg.holdout_maps)})
    except (FileNotFoundError, ValueError):
        out.append({"g": 0, "best_ub": None, "best_ub_member": None})
    for x in state.generations:
        h = ((x.get("phases") or {}).get("measure") or {}).get("held_out")
        if h:
            out.append({"g": int(x["g"]), "best_ub": h.get("best_ub"), "best_ub_member": h.get("best_ub_member")})
    return out


def _pct(v: Any) -> str:
    return "-" if v is None else f"{100 * float(v):.0f}%"


def _elo(e: Mapping[str, Any] | None) -> str:
    if not e or e.get("elo") is None:
        return "-"
    f = lambda v: "-inf" if v is None else f"{float(v):+.0f}"  # noqa: E731
    return f"{float(e['elo']):+.0f} [{f(e.get('lo'))}, {f(e.get('hi')) if e.get('hi') is not None else '+inf'}]"


def generation_markdown(state: LeagueState, g: int, *, header: Sequence[str] = ()) -> str:
    """``docs/training/results/league/<run>_g<g>.md``: the generation's phases, members, pairs and the gate."""
    x = state.gen(g)
    if x is None:
        raise ValueError(f"no generation {g}")
    ph = x.get("phases") or {}
    lines = [f"# League {state.run}, generation {g}", "", *header,
             f"Champion in `{x['champion_in']}` (id {x['champion_in_id']}), mixture `{x['mixture_in']}`; candidate "
             f"`{x['candidate']}` (id {x['candidate_id']}); champion out `{x.get('champion_out') or '-'}`; mixture "
             f"out `{x.get('mixture_out') or '-'}`.", ""]
    o = ph.get("oracle")
    if o:
        lines += ["## Oracle", "", f"Search from {', '.join(o['start_members'])} (screen line `{o['screen_line']}`), "
                  f"{o['generations']} generations, stopped: {o['stopped']}; best {o['best'].get('name')} "
                  f"(lb {float(o['best'].get('lb') or 0):.3f}).", ""]
        if o["accepted"]:
            lines += ["| member | search name | parent | op | confirm lb |", "|---|---|---|---|---|"]
            for n, a in sorted(o["accepted"].items()):
                lines.append(f"| {n} | {a['search_name']} | {a['parent']} | {a['op']} | {_pct(a['confirm_lb'])} |")
        else:
            lines.append("No genome accepted.")
        lines.append("")
    r = ph.get("replan")
    if r:
        lines += ["## Re-plan", "", f"Modes: {', '.join(r.get('modes') or ()) or '-'}"
                  + (f" ({r['rule']})" if r.get("rule") else "") + "."]
        pl = r.get("plans")
        if pl:
            lines.append(f"Lines against `{pl['opponent']}` (seed {pl['seed']}): " + "; ".join(
                f"{m} {v['start_key']} -> {v['best_key']}" for m, v in pl["maps"].items()) + ".")
        ct = r.get("counter_table")
        if ct:
            if ct.get("skipped"):
                lines.append(f"Counter table: skipped ({ct['skipped']}).")
            elif ct.get("merged"):
                mg = ct["merged"]
                lines.append(f"Counter table `{mg['name']}` sha16 `{mg['sha16']}`: {mg['rows']} rows ({mg['counts']}), "
                             f"{mg['bytes']} bytes{'' if mg['commit'] else ' (> 2 MB: not committed)'}; base "
                             f"{(ct.get('base') or {}).get('name') or 'none'}.")
        po = r.get("policy")
        if po:
            lines.append(f"Policy: {po.get('skipped') or po.get('behaviour')}.")
        c = r.get("candidate")
        if c:
            lines.append(f"Candidate `{c['name']}` hash `{c['hash'][:16]}`, overrides {c['overrides']}.")
            for msg in c.get("inert") or ():
                lines.append(f"**Inert override**: {msg}.")
        lines.append("")
    m = ph.get("measure")
    if m:
        h = m.get("held_out") or {}
        lines += ["## Measure", "", f"Active set ({len(m['active'])}): {', '.join(m['active'])}. Report "
                  f"`{m.get('report')}`. Held-out best upper bound {_pct(h.get('best_ub'))} "
                  f"({h.get('best_ub_member') or '-'}), best lower bound {_pct(h.get('best_lb'))} "
                  f"({h.get('best_lb_member') or '-'}).", "",
                  "| member | games | member rate [Wilson 95 %] |", "|---|---|---|"]
        for n, v in sorted((m.get("members") or {}).items(), key=lambda kv: (-kv[1]["wilson"][0], kv[0])):
            lines.append(f"| {n} | {v['games']} | {_pct(v['rate'])} [{_pct(v['wilson'][0])}, {_pct(v['wilson'][1])}] |")
        if m.get("near_duplicates"):
            lines.append("")
            lines.append("Near duplicates: " + ", ".join(f"`{d['a']}` ~ `{d['b']}` {d['same']}/{d['games']}"
                                                          for d in m["near_duplicates"]) + ".")
        if m.get("pairs"):
            lines += ["", "| pair member | games | candidate - base [95 %] | pairs W-D-L | member rate vs base / "
                      "candidate | held-deaths candidate / base |", "|---|---|---|---|---|---|"]
            for n, p in sorted(m["pairs"].items()):
                lines.append(f"| {n} | {p['games']} | {p['mean']:+.3f} [{p['ci'][0]:+.3f}, {p['ci'][1]:+.3f}] | "
                             f"{'-'.join(map(str, p['pairs_wdl']))} | {_pct(p['member_rate_vs_base'])} / "
                             f"{_pct(p['member_rate_vs_candidate'])} | {p['held_deaths_candidate']} / "
                             f"{p['held_deaths_base']} |")
        lines.append("")
    a = ph.get("accept")
    if a:
        g2 = a["g2"]
        lines += ["## Accept", "", f"**{'Accepted' if a['ok'] else 'Refused'}**"
                  + ("" if a["ok"] else ": " + "; ".join(a["reasons"])) + ".",
                  f"G1 {'pass' if a['g1'].get('passed') else 'fail'} ({a['g1'].get('source') or a['g1'].get('commit') or ''}); "
                  f"G2 pooled {g2['games']} pairs, mean {g2['mean']:+.3f} [{g2['ci'][0]:+.3f}, {g2['ci'][1]:+.3f}], "
                  f"pair Elo {_elo(g2.get('pair_elo'))}, holes {len(g2['holes'])}; G3 held-deaths {a['g3']['total']}; "
                  f"G4 held-out best upper bound {_pct(a['g4'].get('best_ub'))}.", ""]
        mi = x.get("mixture_out_info")
        if mi:
            lines += [f"Mixture `{x['mixture_out']}` sha16 `{mi['sha16']}`: " + ", ".join(
                f"{k} {v:.3f}" for k, v in sorted(mi["weights"].items())) + ".", ""]
    return "\n".join(lines) + "\n"


def league_markdown(state: LeagueState, loc: Locations, *, header: Sequence[str] = ()) -> str:
    """``docs/training/results/league_<run>.md``: the G4 series per generation (best member, lb / ub on the
    held-out maps, pooled pair Elo against the previous champion, accepted, the mixture out) and the final."""
    series = {s["g"]: s for s in g4_series(state, loc)}
    s0 = series.get(0) or {}
    lines = [f"# League {state.run}", "", *header,
             f"Start champion `{state.start_champion}`, seed {state.cfg.seed}, training maps "
             f"{', '.join(state.cfg.training_maps)}, held-out {', '.join(state.cfg.holdout_maps)}; stopped: "
             f"{state.stopped or 'running'}.", "",
             "| g | champion in -> out | best held-out member | held-out lb / ub | pair Elo vs previous | mean "
             "difference [95 %] | accepted | mixture out |", "|---|---|---|---|---|---|---|---|",
             f"| 0 | `{state.start_champion}` | {s0.get('best_ub_member') or '-'} | - / {_pct(s0.get('best_ub'))} | - | - "
             f"| - | `{state.cfg.start_mixture}` |"]
    for x in state.generations:
        ph = x.get("phases") or {}
        h = (ph.get("measure") or {}).get("held_out") or {}
        a = ph.get("accept") or {}
        g2 = a.get("g2") or {}
        acc = "-" if not a.get("done") else ("yes" if a.get("ok") else "no: " + "; ".join(a.get("reasons") or ()))
        diff = "-" if not g2 else f"{g2['mean']:+.3f} [{g2['ci'][0]:+.3f}, {g2['ci'][1]:+.3f}]"
        lines.append(f"| {x['g']} | `{x['champion_in']}` -> `{x.get('champion_out') or '-'}` | "
                     f"{h.get('best_ub_member') or '-'} | {_pct(h.get('best_lb'))} / {_pct(h.get('best_ub'))} | "
                     f"{_elo(g2.get('pair_elo'))} | {diff} | {acc} | `{x.get('mixture_out') or '-'}` |")
    f = state.final
    if f:
        lines += ["", "## Final", "", f"`{f['champion']}` vs champion 0 against `mixture:{state.cfg.start_mixture}`, "
                  f"{f['games']} pairs: pair Elo {_elo(f.get('pair_elo'))} (interval excludes zero: "
                  f"{'yes' if f['elo_excludes_zero'] else 'no'}); G4 falls from generation 0: "
                  f"{'yes' if f['g4_falls'] else 'no'}; held-deaths {f['held_deaths_candidate']}; "
                  f"**{'success' if f['success'] else 'not yet'}**."]
    return "\n".join(lines) + "\n"


def write_reports(state: LeagueState, loc: Locations, *, header: Sequence[str] = ()) -> list[Path]:
    root = loc.results_root()
    out = []
    p = root / f"league_{state.run}.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(league_markdown(state, loc, header=header), encoding="utf-8")
    out.append(p)
    for x in state.generations:
        q = root / "league" / f"{state.run}_g{x['g']}.md"
        q.parent.mkdir(parents=True, exist_ok=True)
        q.write_text(generation_markdown(state, int(x["g"]), header=header), encoding="utf-8")
        out.append(q)
    return out


__all__ = ["COMMIT_TABLE_BYTES", "ExploiterFactory", "G1_TESTS", "League", "LeagueCfg", "LeagueState", "Locations",
           "PHASES", "REPLAN_MODES", "Runner", "STATE_FILE", "active_members", "elo_excludes_zero",
           "exploiter_factory", "g0_held_out", "g4_series", "gate", "generation_markdown", "league_markdown",
           "load_state", "next_modes", "pair_bot_spec", "pair_stats", "pooled", "run_dir_of", "save_state",
           "search_spec", "stop_reason", "top_member", "variant_arm", "write_reports"]
