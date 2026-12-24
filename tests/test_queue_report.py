"""Copyable reports must not expose control data, even on failures."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from review_run.cli import main
from review_run.review_queue import Queue


@pytest.fixture
def queue(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_WEB_CLI_HOME", str(tmp_path))
    monkeypatch.setenv("REVIEW_RUN_GEMINI_WAIT_SECONDS", "10")
    return Queue(tmp_path, clock=lambda: 100)


def test_report_during_parallel_review_and_after_late_answer(queue, capsys):
    (queue.home / "queue-limits.json").write_text('{"slots": 2, "starts_per_hour": 2}')
    key = queue.register("private", "sha", kind="code")
    other = queue.register("other", "sha", kind="spec")
    assert queue.claim(key, "private")
    queue.launch(key, "private", "private-request")
    assert queue.claim(other, "other")
    queue.launch(other, "other", "second-request")
    wait_id = queue.status(key, "private")["id"]

    def report():
        before = {p: p.read_bytes() for p in queue.home.iterdir()}
        assert main(["queue", "report", "--ticket", key]) == 0
        captured = capsys.readouterr()
        assert not captured.err
        assert key not in captured.out and other not in captured.out
        assert before == {p: p.read_bytes() for p in queue.home.iterdir()}
        return json.loads(captured.out)

    expected = dict(wait_id=wait_id, kind="code", state="running", start=100, deadline=110,
                    reason=None, outcome=None)
    assert report() == expected
    queue.clock = lambda: 111
    assert queue.gate(key, "private")["gemini"] == "queue_timeout"
    expected.update(reason="queue_timeout")
    assert report() == report() == expected
    queue.finish(key, "private", "committed")
    assert report() == dict(expected, state="done", outcome="committed")
    assert queue.status(other, "other")["phase"] == "running"
    queue.finish(other, "other", "committed")
    assert queue.status(other, "other")["outcome"] == "committed"


@pytest.mark.parametrize("field", ["id", "kind", "phase", "closed", "outcome", "start", "deadline"])
def test_report_rejects_free_text_and_ticket_aliases(queue, field, capsys):
    key = queue.register("private", "sha", kind="spec")
    other = queue.register("other", "sha")
    ledger = queue.home / "review-owners.json"
    original = ledger.read_bytes()
    for bad in ("private diagnostic", key, other):
        ledger.write_bytes(original)
        with queue.edit() as state:
            state[key][field] = bad
        assert main(["queue", "report", "--ticket", key]) == 20
        captured = capsys.readouterr()
        assert not captured.err
        assert json.loads(captured.out) == {"error": "report_unavailable"}


def test_report_never_echoes_errors_or_treats_unknown_as_absence(queue, capsys):
    key = queue.register("private", "sha")
    (queue.home / "review-owners.json").write_text("private diagnostic")
    for args in ([], ["--ticket", key], ["--ticket", key, "private diagnostic"],
                 ["--kind", "private diagnostic"], ["--ticket", "unknown"]):
        assert main(["queue", "report", *args]) == 20
        captured = capsys.readouterr()
        assert not captured.err
        assert json.loads(captured.out) == {"error": "report_unavailable"}


def test_missing_reservation_and_unknown_reason_do_not_imply_a_verdict(queue, capsys):
    from uuid import uuid4

    key = queue.register("private", "sha", kind="quality-gate")
    assert main(["queue", "report", "--ticket", str(uuid4())]) == 20
    assert json.loads(capsys.readouterr().out) == {"error": "report_unavailable"}
    queue.close(key, "private")
    assert main(["queue", "report", "--ticket=" + key]) == 0
    assert json.loads(capsys.readouterr().out) == dict(
        wait_id=queue.status(key, "private")["id"], kind="quality-gate", state="done",
        start=100, deadline=110, reason="cancelled", outcome="cancelled",
    )
