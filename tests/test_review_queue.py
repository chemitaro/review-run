"""The browser is shared across series, including direct Google approvals."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def test_only_head_can_claim_and_release(tmp_path):
    from review_run.review_queue import Queue

    a = Queue(tmp_path)
    b = Queue(tmp_path)
    first = a.register("one", "sha")
    second = b.register("two", "sha")
    assert not b.claim(second, "two")
    assert a.claim(first, "one")
    assert not b.claim(second, "two")
    a.finish(first, "one", "not_sent")
    assert b.claim(second, "two")
    assert not a.claim(first, "one")


def test_cancel_head_does_not_cancel_new_owner(tmp_path):
    import pytest
    from review_run.backends.gemini_web import Stop
    from review_run.review_queue import Queue

    a, b = Queue(tmp_path), Queue(tmp_path)
    first, second = a.register("one", "sha"), b.register("two", "sha")
    assert a.close(first, "one")["gemini"] == "cancelled"
    assert b.claim(second, "two")
    with pytest.raises(Stop, match="not_owner"):
        a.finish(second, "two", "not_sent")
    assert a.close(first, "one")["gemini"] == "cancelled"
    assert b.status(second, "two")["phase"] == "held"


def test_dead_waiter_and_prelaunch_holder_leave_but_launched_owner_needs_recovery(tmp_path):
    import subprocess
    import pytest
    from review_run.backends.gemini_web import Stop
    from review_run.review_queue import Queue

    def child(action):
        code = f"""from review_run.review_queue import Queue
q=Queue({str(tmp_path)!r})
key=q.register('one','sha')
print(key,flush=True)
{action}
"""
        return subprocess.check_output(
            [sys.executable, "-c", code], cwd=Path(__file__).parents[1] / "src", text=True
        ).strip()

    q = Queue(tmp_path)
    dead = child("assert q.claim(key,'one')")
    sent = child("assert q.claim(key,'one'); q.launch(key,'one','req')")
    assert q.status(dead, "one")["outcome"] == "owner_died"
    waiting = child("assert not q.claim(key,'one')")
    other = q.register("two", "sha")
    assert not q.claim(other, "two")
    assert q.close(sent, "one")["phase"] == "running"
    with pytest.raises(Stop):
        q.takeover(sent, "one", "wrong")
    q.takeover(sent, "one", "req")
    q.finish(sent, "one", "invalid")
    assert q.status(waiting, "one")["outcome"] == "owner_died"
    assert q.claim(other, "two")


def test_one_budget_congestion_and_anonymous_metrics(tmp_path, monkeypatch, capsys):
    import json
    from review_run.review_queue import Queue, metrics

    monkeypatch.setenv("REVIEW_RUN_GEMINI_WAIT_SECONDS", "400")
    now = [1000]
    q = Queue(tmp_path, clock=lambda: now[0])
    first = q.register("secret", "private")
    assert q.claim(first, "secret")
    q.launch(first, "secret", "secret-req")
    second = q.register("waiting", "private")
    now[0] += 300
    assert not q.claim(second, "waiting")
    assert not q.claim(second, "waiting")
    assert capsys.readouterr().err.count("congested") == 1
    now[0] += 100
    assert q.gate(second, "waiting")["gemini"] == "queue_timeout"
    assert q.gate(first, "secret")["gemini"] == "queue_timeout"
    q.finish(first, "secret", "invalid")
    assert q.gate(first, "secret")["gemini"] == "queue_timeout"
    log = tmp_path / "review-queue.jsonl"
    assert all(set(json.loads(line)) == {"time", "event", "id"} for line in log.read_text().splitlines())
    assert not any(x in log.read_text() for x in ("secret", "private", "waiting"))
    assert metrics(log) == dict(
        attempts=2, acquired=1, rate=0.5, wait_p90=0, overtakes=0, unsent=1, invalid=1, timeouts=1
    )


def test_anonymous_log_is_not_a_ticket_and_cannot_cancel(tmp_path):
    import json
    import pytest
    from review_run.backends.gemini_web import Stop
    from review_run.review_queue import Queue

    queue = Queue(tmp_path)
    ticket = queue.register("one", "head")
    public = json.loads((tmp_path / "review-queue.jsonl").read_text())["id"]
    assert public != ticket
    with pytest.raises(Stop):
        queue.close(public, "one")
    assert queue.claim(ticket, "one")


def test_parked_ticket_reports_congestion_to_gate_then_expires(tmp_path, capsys, monkeypatch):
    from review_run import review_queue as rq

    now = [0]
    queue = rq.Queue(tmp_path, clock=lambda: now[0])
    ticket = queue.register("gate", "sha")
    now[0] = 301

    def expire(_):
        now[0] = 1800

    monkeypatch.setattr(rq.time, "sleep", expire)
    assert queue.gate(ticket, "gate")["gemini"] == "queue_timeout"
    assert "congested" in capsys.readouterr().err
    assert (tmp_path / "review-queue.jsonl").read_text().count("congested") == 1
