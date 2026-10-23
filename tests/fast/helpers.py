"""Match/scenario builders shared by the differential tests.  [perf]"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from bloonsim.match.config import Loadout, MatchConfig

WS7_STRATEGIES = Path(__file__).resolve().parents[1] / "ws7" / "strategies"


def strategy(name: str) -> Any:
    from bloonsim.players.scripted import load_strategy

    p = WS7_STRATEGIES / f"{name}.json"
    return load_strategy(p if p.is_file() else name)


def scripted_match(gd: Any, core: str, map_name: str, s0: str, s1: str, max_round: int, seed: int = 13,
                   digest_every: int = 60) -> Any:
    """Scripted vs scripted (decisions every 6 ticks, as the golden matches) until round ``max_round`` ends."""
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players
    from bloonsim.players.scripted import ScriptedPlayer

    a, b = strategy(s0), strategy(s1)
    cfg = MatchConfig(map_name=map_name, loadouts=(Loadout(tuple(a.towers)), Loadout(tuple(b.towers))), seed=seed,
                      max_round=max_round, core=core)
    m = Match.new(cfg, gd, digest_every=digest_every)
    slots = (PlayerSlot(ScriptedPlayer(a, gd=gd), decision_period_ticks=6),
             PlayerSlot(ScriptedPlayer(b, gd=gd), decision_period_ticks=6))
    start_players(m, slots)
    while m.result is None:
        drive(m, slots, 600)
    return m


def zoo_towers(gd: Any) -> list[str]:
    """The upgradable loadout tower types (no aircraft / sentries), sorted."""
    return sorted(n for n, t in gd.towers.items()
                  if t.legal_combos and not any(s in n for s in ("Plane", "Aircraft", "Sentry")))


def _combo(gd: Any, name: str, prefer: int, tiers: int = 4) -> tuple[int, ...]:
    """A legal purchase sequence: up to ``tiers`` tiers, preferring a crosspath on path ``prefer`` (``3/1`` for 4
    tiers; ``4/2``, i.e. the tier-4 upgrade, for 6)."""
    tdef = gd.towers[name]

    def rank(c: tuple[int, int]) -> tuple[int, ...]:
        return (-(c[0] + c[1]), -int(c[1 - prefer] > 0), -c[prefer], c[1 - prefer])

    combos = sorted(tdef.legal_combos or [(0, 0)], key=rank)
    for a, b in combos:
        if a + b <= tiers and a <= len(tdef.upgrade_prices[0]) and b <= len(tdef.upgrade_prices[1]):
            seq: list[int] = []
            ta = tb = 0
            while ta < a or tb < b:  # interleave, the preferred path first
                if (prefer == 0 and ta < a) or tb >= b:
                    seq.append(0)
                    ta += 1
                else:
                    seq.append(1)
                    tb += 1
            return tuple(seq)
    return ()


#: the Boosts Only Bloon Boost power (a BloonSpeedBoost status on every bloon spawned in its window)
BLOON_BOOST = "BloonPower_Boost"


def zoo_state(gd: Any, core: str, towers: tuple[str, str, str], round_index: int = 25, map_name: str = "park",
              sends: tuple[str, ...] = ("CeramicGroup1", "RainbowGroup1", "MOABSpaced1", "ZebraGroup1",
                                        "LeadGroup1"), tiers: int = 4, boost_ready: bool = False) -> Any:
    """Both players get ``towers`` (two copies each, different upgrade paths, up to ``tiers`` tiers) along their
    track, natural round ``round_index`` plus a full send queue on both fields. ``boost_ready``: the Bloon Boost
    power is off cooldown (submit ``ActivatePower(BLOON_BOOST)`` to use it)."""
    from bloonsim.engine.paths import side_routes
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state
    from bloonsim.unknowns import UnknownsConfig

    cfg = MatchConfig(map_name=map_name, loadouts=(Loadout(towers), Loadout(towers)), seed=5, core=core)
    specs = []
    for i, side in enumerate(cfg.map_sides):
        routes = side_routes(gd, map_name, side, UnknownsConfig().link_flag_underground_bit)
        r = routes[min(routes)]
        n = len(r.xs)
        out = []
        for k, name in enumerate(towers + towers):
            j = int((k + 1) * (n - 1) / (len(towers) * 2 + 1))
            j2 = min(j + 1, n - 1)
            dx, dy = float(r.xs[j2] - r.xs[j]), float(r.ys[j2] - r.ys[j])
            norm = max((dx * dx + dy * dy) ** 0.5, 1e-6)
            off = 22.0 if k % 2 == 0 else -22.0
            x = min(max(float(r.xs[j]) - dy / norm * off, 5.0), 235.0)
            y = min(max(float(r.ys[j]) + dx / norm * off, 5.0), 315.0)
            out.append(TowerSpec(name, x, y, _combo(gd, name, k // len(towers), tiers)))
        specs.append(tuple(out))
    elapsed = {BLOON_BOOST: 1000.0} if boost_ready else {}
    sc = Scenario(config=cfg, round=round_index, time_into_round=0.0,
                  players=tuple(PlayerSpec(cash=0.0, income=250.0, lives=10**6, towers=specs[i],
                                           power_elapsed=dict(elapsed)) for i in (0, 1)),
                  incoming_sends=(sends, sends), trust_positions=True)
    return build_state(sc, gd)


#: [sim-cobra] the reason of the synthetic refused tier (:func:`refuse_tiers`)
SYNTHETIC_REFUSAL = "task:SyntheticRefusal"


def refuse_tiers(monkeypatch: Any, type_name: str = "CobraMonkey", min_tier: int = 3) -> str:
    """[sim-cobra] A refused loadout tier for the gating tests: since ``sim-cobra`` and ``sim-heli-chinook`` every
    loadout tier compiles, so the tests that need "a tower whose spec the C++ engine refuses" make one. Every spec of
    ``type_name`` with ``min_tier`` or more tiers on one path raises ``SpecUnsupported(SYNTHETIC_REFUSAL)`` in
    ``static.ensure_spec`` (before its memo: an already compiled spec is refused too) for the rest of the test; the
    C++ engine's own upgrade callback goes through it as well. Returns the reason string."""
    from bloonsim.fast import static

    orig = static.ensure_spec

    def ensure_spec(gd: Any, data: Any, tn: str, seq: Any) -> int:
        s = tuple(int(x) for x in seq)
        if tn == type_name and max(s.count(0), s.count(1)) >= min_tier:
            raise static.SpecUnsupported(SYNTHETIC_REFUSAL)
        return orig(gd, data, tn, seq)

    monkeypatch.setattr(static, "ensure_spec", ensure_spec)
    return SYNTHETIC_REFUSAL


def private_gd() -> Any:
    """[sim-cobra] A private GameData (never the memoized ``load_game_data`` one): its compiled ``_cfull.Data`` starts
    with no spec, so fs_actions.cpp's upgrade precheck asks ``static.ensure_spec`` (and :func:`refuse_tiers`) for every
    spec instead of using one an earlier test compiled."""
    from bloonsim.data.gamedata import build_game_data
    from bloonsim.data.locate import find_game_data_root

    return build_game_data(find_game_data_root(None))


def step_digests(m: Any, ticks: int, every: int) -> dict[int, str]:
    out = {}
    for k in range(ticks):
        if m.result is not None:
            break
        m.step()
        if (k + 1) % every == 0:
            out[m.tick] = m.digest()
    out[m.tick] = m.digest()
    return out
