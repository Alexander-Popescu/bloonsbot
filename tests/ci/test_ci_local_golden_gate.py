"""[H4] ``tools/ci_local.py``'s golden gate: the real-trace suite (slow included, traces required) runs as its own
pass exactly when ``tests/conformance/golden_digests.json`` differs from ``main``.

The detection runs on a throwaway git repository in ``tmp_path`` (a planted change vs none); the pass plan and
``main`` are checked with ``run_pytest`` replaced, so no test suite is run from here.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

_TOOL = Path(__file__).resolve().parents[2] / "tools" / "ci_local.py"


@pytest.fixture(scope="module")
def ci():
    name = "_ci_local_tool"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, _TOOL)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", "-c",
                    "commit.gpgsign=false", *args], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


@pytest.fixture
def repo(tmp_path: Path, ci) -> Path:
    """A git repository whose ``main`` holds a golden file and one other file, checked out on a side branch."""
    _git(tmp_path, "init", "-q", "-b", "main")
    gold = tmp_path / ci.GOLDENS
    gold.parent.mkdir(parents=True)
    gold.write_text('{"meta_vs_meta": ["aa", "bb"]}\n', encoding="utf-8")
    (tmp_path / "engine.py").write_text("x = 1\n", encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base")
    _git(tmp_path, "checkout", "-q", "-b", "side")
    return tmp_path


def test_unchanged_goldens_do_not_trigger(ci, repo: Path):
    (repo / "engine.py").write_text("x = 2\n", encoding="utf-8")  # an engine edit alone does not trigger it
    _git(repo, "commit", "-q", "-am", "engine")
    differ, why = ci.goldens_differ(repo, "main")
    assert not differ, why


def test_planted_golden_change_triggers_committed_and_uncommitted(ci, repo: Path):
    gold = repo / ci.GOLDENS
    gold.write_text('{"meta_vs_meta": ["aa", "cc"]}\n', encoding="utf-8")
    assert ci.goldens_differ(repo, "main")[0]  # uncommitted regeneration
    _git(repo, "commit", "-q", "-am", "regen")
    assert ci.goldens_differ(repo, "main")[0]  # committed on the branch
    gold.write_text('{"meta_vs_meta": ["aa", "bb"]}\n', encoding="utf-8")
    assert not ci.goldens_differ(repo, "main")[0]  # back to main's content


def test_unknown_base_counts_as_differing(ci, repo: Path):
    differ, why = ci.goldens_differ(repo, "no-such-ref")
    assert differ and "treated as differing" in why


def test_pass_plan(ci):
    off = ci.plan_passes(False, ["-x"])
    assert len(off) == 1 and off[0][1][:3] == ["-q", "-m", "not slow"] and ci.REAL_TRACE_SUITE in off[0][1]
    on = ci.plan_passes(True, ["-x"])
    assert len(on) == 2
    assert ci.REAL_TRACE_SUITE not in on[0][1] and on[0][1][-1] == "-x"
    label, args, env = on[1]
    assert args == ["-q", ci.REAL_TRACE_SUITE]  # no -m filter: slow tests included
    assert env == {"BLOONSIM_REQUIRE_TRACES": "1"}


@pytest.mark.parametrize("differ", [False, True])
def test_main_runs_the_real_trace_pass_only_when_goldens_differ(ci, monkeypatch, differ: bool):
    calls = []
    monkeypatch.setattr(ci, "goldens_differ", lambda root, base: (differ, "planted"))
    monkeypatch.setattr(ci, "run_pytest", lambda label, args, env, frac: calls.append((args, env)) or True)
    assert ci.main([]) == 0
    real = [c for c in calls if c[0] == ["-q", ci.REAL_TRACE_SUITE]]
    assert len(calls) == (2 if differ else 1) and len(real) == (1 if differ else 0)
    monkeypatch.setattr(ci, "run_pytest", lambda label, args, env, frac: args != ["-q", ci.REAL_TRACE_SUITE])
    assert ci.main([]) == (1 if differ else 0)  # a failing real-trace pass fails the run
