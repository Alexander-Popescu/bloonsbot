"""``--resume`` of the label tools (``tools/batch_forks.py label``, ``tools/counter_table.py label``): an existing
``--out`` keeps the positions it already labels, the rest are labelled and appended, the summary's ``file`` block
counts the whole file, and without the flag an existing file is overwritten as before. ``run_forks`` is replaced by a
stub that writes two fork rows per position through the same writer / sink, so no engine runs."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from bloonsim.decision import positions as P
from bloonsim.decision.declog import JsonlWriter, PositionRecord, iter_log, read_log
from bloonsim.match import forks as F

TOOLS = Path(__file__).resolve().parents[2] / "tools"


def _tool(name):
    spec = importlib.util.spec_from_file_location(f"_t_resume_{name}", TOOLS / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


POS = [PositionRecord(kind="match", map="park", side=i % 2, params={"match": i // 2, "round": 10}, tick=100 + i)
       for i in range(6)]
PIDS = [P.position_id(p) for p in POS]


def _rows(w, pos, kinds=("kill", "vuln")):
    for k in kinds:
        w.write({"type": "fork", "kind": k, "ids": {"position_id": P.position_id(pos),
                                                    "query_id": f"batch:{k}:cash@{P.position_id(pos)}"},
                 "answer": {"verdict": "none"}, "context": {"round": 10}})


@pytest.fixture
def stub(monkeypatch):
    calls: list[list[str]] = []

    def run_forks(positions, specs, workers=16, batch=48, *, out=None, sink=None, **kw):
        calls.append([P.position_id(p) for p in positions])
        w = sink if sink is not None else JsonlWriter(out)
        w.write({"type": "header", "batch": {"positions": len(positions)}})
        st = F.BatchStats(positions=len(positions))
        for p in positions:
            _rows(w, p)
            st.records += 2
        w.write({"type": "summary", "batch": st.as_dict()})
        w.close()
        return st

    monkeypatch.setattr(F, "run_forks", run_forks)
    monkeypatch.setattr(P, "read_positions", lambda path: (list(POS), ["stream"]))
    import bloonsim.data.gamedata as G

    monkeypatch.setattr(G, "load_game_data", lambda: None)
    return calls


def _killed_file(path: Path, n_full: int) -> None:
    """A label file as a killed run leaves it: header, ``n_full`` complete positions, one row of the next, no gzip
    end-of-stream (the writer was flushed but never closed)."""
    w = JsonlWriter(path)
    w.write({"type": "header", "batch": {"positions": len(POS)}})
    for p in POS[:n_full]:
        _rows(w, p)
    _rows(w, POS[n_full], kinds=("kill",))
    w.flush()
    data = path.read_bytes()
    w.close()
    path.write_bytes(data)


def _forks(path):
    return [r for r in read_log(path) if r.get("type") == "fork"]


def _per_position(path):
    by: dict[str, int] = {}
    for r in _forks(path):
        by[r["ids"]["position_id"]] = by.get(r["ids"]["position_id"], 0) + 1
    return by


def test_truncated_file_is_read_up_to_the_cut(tmp_path):
    out = tmp_path / "x.forks.jsonl.gz"
    _killed_file(out, 3)
    with pytest.raises(EOFError):
        read_log(out)
    sc = F.scan_fork_file(out)
    assert sc["records"] == 7 and sc["positions"] == 4 and sc["last"] == PIDS[3] and sc["before_cut"] == 6


def test_batch_forks_resume_skips_labelled_and_appends(tmp_path, stub):
    bf = _tool("batch_forks")
    out, summ = tmp_path / "x.forks.jsonl.gz", tmp_path / "x.summary.json"
    _killed_file(out, 3)
    assert bf.main(["label", "--positions", str(tmp_path / "s.positions.jsonl"), "--out", str(out), "--workers",
                    "0", "--resume", "--summary", str(summ)]) == 0
    assert stub == [PIDS[3:]]  # the last (cut) position is relabelled, the complete ones are skipped
    assert _per_position(out) == {pid: 2 for pid in PIDS}  # every position once, no duplicate rows
    recs = list(iter_log(out))  # the repo reader reads the appended gzip member
    assert recs[0]["type"] == "header" and recs[-1]["type"] == "summary"
    s = json.loads(summ.read_text())
    assert s["file"]["records"] == 12 and s["file"]["positions"] == 6
    assert s["file"]["resumed"] == {"records": 6, "positions": 3}
    assert s["stats"]["records"] == 6 and s["args"]["resume"] is True


def test_counter_table_no_resume_overwrites_then_resume_appends(tmp_path, stub):
    ct = _tool("counter_table")
    out, summ = tmp_path / "x.fixforks.jsonl.gz", tmp_path / "x.summary.json"
    _killed_file(out, 3)
    base = ["label", "--positions", str(tmp_path / "s.positions.jsonl"), "--out", str(out), "--workers", "0",
            "--summary", str(summ)]
    assert ct.main(base) == 0  # no --resume: the old file is overwritten, every position labelled
    assert stub == [PIDS]
    assert _per_position(out) == {pid: 2 for pid in PIDS}
    s = json.loads(summ.read_text())
    assert "file" not in s and "resume" not in s["args"]  # the summary as before the flag existed
    assert ct.main(base + ["--resume"]) == 0  # a finished file: only its last position is relabelled
    assert stub[1] == [PIDS[-1]]
    assert _per_position(out) == {pid: 2 for pid in PIDS}
    assert sum(1 for r in read_log(out) if r.get("type") == "summary") == 1  # the old summary row is dropped
    s = json.loads(summ.read_text())
    assert s["file"]["records"] == 12 and s["file"]["positions"] == 6 and s["stats"]["records"] == 2


def test_resume_without_an_out_file_labels_everything(tmp_path, stub):
    bf = _tool("batch_forks")
    out = tmp_path / "new.forks.jsonl.gz"
    assert bf.main(["label", "--positions", "p.jsonl", "--out", str(out), "--workers", "0", "--resume"]) == 0
    assert stub == [PIDS] and _per_position(out) == {pid: 2 for pid in PIDS}
    assert bf.main(["label", "--positions", "p.jsonl", "--workers", "0", "--resume"]) == 2  # --resume needs --out
