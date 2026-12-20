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
        attempts=2, acquired=1, rate=0.5, wait_p90=0, overtakes=0, unsent=1, invalid=1, timeouts=1,
        stale=0, worktree_changed=0, snapshot_enabled=2, worktree_unknown=0,
    )


def test_anonymous_log_is_not_a_ticket_and_cannot_cancel(tmp_path):
    import json
    import pytest
    from review_run.backends.gemini_web import Stop
    from review_run.review_queue import Queue

    queue = Queue(tmp_path)
    ticket = queue.register("one", "head")
    public = json.loads((tmp_path / "review-queue.jsonl").read_text().splitlines()[0])["id"]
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


def dead_running(home, now=0):
    """A separate owner exits after launch, as after an inconclusive CLI result."""
    import subprocess

    script = f"""from review_run.review_queue import Queue
q = Queue({str(home)!r}, clock=lambda: {now})
key = q.register('first', 'sha')
assert q.claim(key, 'first')
q.launch(key, 'first', 'request')
print(key)
"""
    return subprocess.check_output(
        [sys.executable, "-c", script], cwd=Path(__file__).parents[1] / "src", text=True
    ).strip()


def test_dead_running_with_finished_request_yields_to_next_waiter(tmp_path):
    import hashlib
    import json
    from review_run.review_queue import Queue, metrics

    first = dead_running(tmp_path)
    key = hashlib.sha256(b"request").hexdigest()[:16]
    record = tmp_path / "requests" / key
    record.mkdir(parents=True)
    meta = dict(schema=2, key=key, request_id="request", active=None,
                runs=[dict(run="r-1", status="failed", code=7, has_answer=False)])
    (record / "meta.json").write_text(json.dumps(meta))
    queue = Queue(tmp_path, clock=lambda: 20)
    second = queue.register("second", "sha")
    assert queue.claim(second, "second")
    assert queue.status(first, "first")["outcome"] == "orphaned"
    assert queue.status(second, "second")["phase"] == "held"
    assert metrics(tmp_path / "review-queue.jsonl")["unsent"] == 0


def test_orphan_timeout_cannot_override_live_request_or_transport(tmp_path):
    import hashlib
    import json
    import os
    import subprocess
    from review_run.review_queue import Queue

    first = dead_running(tmp_path)
    now = [1799]
    q = Queue(tmp_path, clock=lambda: now[0])
    second = q.register("second", "sha")
    assert not q.claim(second, "second")
    now[0] += 1
    key = hashlib.sha256(b"request").hexdigest()[:16]
    record = tmp_path / "requests" / key
    lock = record / "lock"
    lock.mkdir(parents=True)
    meta = dict(schema=2, key=key, request_id="request", active=dict(pid=os.getpid(), run="r-1"),
                runs=[dict(run="r-1", pid=os.getpid(), status="running")])
    (record / "meta.json").write_text(json.dumps(meta))
    assert not q.claim(second, "second")
    # A recovery can own the request lock before publishing a new active run.
    (lock / "owner.json").write_text(json.dumps(dict(pid=os.getpid())))
    (record / "meta.json").unlink()
    assert not q.claim(second, "second")
    (lock / "owner.json").unlink()
    lock.rmdir()
    with subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE) as proc:
        try:
            with q.edit() as state:
                state[first]["transport_pid"] = proc.pid
            assert not q.claim(second, "second")
        finally:
            proc.stdin.close()
    assert q.claim(second, "second")
    assert q.status(first, "first")["outcome"] == "orphaned"


def test_orphan_bound_preserves_live_owner_and_requires_inactive_evidence(tmp_path):
    import hashlib
    import json
    import os
    from review_run.review_queue import Queue

    first = dead_running(tmp_path)
    now = [1]
    q = Queue(tmp_path, clock=lambda: now[0])
    key = hashlib.sha256(b"request").hexdigest()[:16]
    record = tmp_path / "requests" / key
    record.mkdir(parents=True)
    meta = dict(schema=2, key=key, request_id="different", active=None, runs=[dict(status="failed", code=7)])
    (record / "meta.json").write_text(json.dumps(meta))
    second = q.register("second", "sha")
    assert not q.claim(second, "second")
    (record / "meta.json").write_text("broken")
    assert not q.claim(second, "second")
    now[0] = 1800
    assert q.claim(second, "second")
    assert q.status(first, "first")["outcome"] == "orphaned"
    q.launch(second, "second", "other")
    now[0] = 5000
    third = q.register("third", "sha")
    assert not q.claim(third, "third")
    assert q.status(second, "second")["pid"] == os.getpid()


def test_legacy_orphan_yields_once_and_cannot_be_taken_over(tmp_path):
    import json
    import pytest
    from review_run.backends.gemini_web import Stop
    from review_run.review_queue import Queue

    first = dead_running(tmp_path)
    queue = Queue(tmp_path, clock=lambda: 2000)
    with queue.edit() as ledger:
        del ledger[first]["launched"]
    second = queue.register("second", "sha")
    third = queue.register("third", "sha")
    assert not queue.claim(third, "third")
    assert queue.claim(second, "second")
    with pytest.raises(Stop, match="wrong_request"):
        queue.takeover(first, "first", "request")
    assert queue.status(second, "second")["phase"] == "held"
    events = [json.loads(line) for line in (tmp_path / "review-queue.jsonl").read_text().splitlines()]
    assert [e["event"] for e in events].count("orphaned") == 1
    assert [e["event"] for e in events].count("released") == 1


def test_shared_limits_across_worktrees(tmp_path):
    import os
    import subprocess
    from contextlib import ExitStack

    script = """
import sys
from review_run.review_queue import Queue, home
q = Queue(home(), clock=lambda: 100)
series = sys.argv[1]
ticket = q.register(series, 'sha')
print('ready', flush=True)
sys.stdin.readline()
if q.claim(ticket, series):
    print(q.status(ticket, series)['active'], flush=True)
else:
    print(0, flush=True)
sys.stdin.readline()
"""
    for slots in (1, 3, 5, 10, 20, 21):
        root = tmp_path / str(slots)
        root.mkdir()
        (root / "queue-limits.json").write_text(f'{{"slots":{slots},"starts_per_hour":100}}')
        env = {**os.environ, "GEMINI_WEB_CLI_HOME": str(root),
               "PYTHONPATH": str(Path(__file__).parents[1] / "src")}
        with ExitStack() as stack:
            children = []
            for i in range(slots + 1):
                cwd = root / f"worktree-{i}"
                cwd.mkdir()
                children.append(stack.enter_context(subprocess.Popen(
                    [sys.executable, "-c", script, str(cwd)], cwd=cwd, env=env, text=True,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                )))
            for child in children:
                assert child.stdout.readline() == "ready\n"
            for child in children:
                print("claim", file=child.stdin, flush=True)
            active = [int(child.stdout.readline()) for child in children]
            assert sorted(active) == list(range(slots + 1))


def test_sliding_hour_counts_released_future_and_closed_leases(tmp_path):
    from review_run.review_queue import Queue

    now = [100]
    q = Queue(tmp_path, clock=lambda: now[0])
    path = tmp_path / "queue-limits.json"
    path.write_text('{"slots":3,"starts_per_hour":2}')
    first = q.register("one", "sha")
    assert q.claim(first, "one")
    q.finish(first, "one", "not_sent")
    now[0] = 200
    second = q.register("two", "sha")
    assert q.claim(second, "two")
    q.launch(second, "two", "request")
    q.close(second, "two")
    now[0] = 50
    third = q.register("three", "sha")
    assert not q.claim(third, "three")
    q.close(third, "three")
    now[0] = 3699
    fourth = q.register("four", "sha")
    assert not q.claim(fourth, "four")
    now[0] += 1
    path.write_text('{"slots":1,"starts_per_hour":2}')
    assert not q.claim(fourth, "four")
    path.write_text('{"slots":3,"starts_per_hour":2}')
    assert q.claim(fourth, "four")
    assert q.status(fourth, "four")["active"] == 2
    assert q.status(first, "one")["acquired_at"] == 100


def test_bad_limits_block_only_new_claims(tmp_path):
    import pytest
    from review_run.backends.gemini_web import Stop
    from review_run.review_queue import Queue

    queue = Queue(tmp_path, clock=lambda: 10)
    first = queue.register("first", "sha")
    assert queue.claim(first, "first")
    path = tmp_path / "queue-limits.json"
    path.write_text("{")
    queue.finish(first, "first", "not_sent")
    ticket = queue.register("next", "sha")
    for raw in ("{", "{}", '{"slots":1,"slots":2,"starts_per_hour":1}',
                '{"slots":true,"starts_per_hour":1}', '{"slots":1,"starts_per_hour":0}',
                '{"slots":1.5,"starts_per_hour":2}', '{"slots":1,"starts_per_hour":9007199254740992}'):
        path.write_text(raw)
        with pytest.raises(Stop, match="invalid_queue_limits"):
            queue.claim(ticket, "next")
        assert queue.status(ticket, "next")["phase"] == "waiting"
    invalid = ("-1", "true", "1.5", "null", "9007199254740992")
    for key, values in (("min_start_interval_seconds", invalid), ("start_window_seconds", invalid + ("0",))):
        for value in values:
            path.write_text(f'{{"slots":1,"starts_per_hour":2,"{key}":{value}}}')
            with pytest.raises(Stop, match="invalid_queue_limits"):
                queue.claim(ticket, "next")
    path.unlink()
    assert queue.claim(ticket, "next")


def test_ready_waiters_use_priority_then_registration_order(tmp_path):
    from review_run.review_queue import Queue

    q = Queue(tmp_path, clock=lambda: 100)
    (tmp_path / "queue-limits.json").write_text('{"slots":2,"starts_per_hour":20}')
    running = [q.register("browser", None, browser="chat") for _ in range(2)]
    for key in running:
        assert q.claim(key, "browser")
    waiting = {
        "a": q.register("a", None, browser="chat"),
        "b": q.register("b", None, browser="task"),
        "recover": q.register("recover", "sha", kind="quality-gate", recovery=True),
        "spec": q.register("spec", "sha", kind="spec"),
        "g1": q.register("g1", "sha", kind="quality-gate"),
        "g2": q.register("g2", "sha", kind="quality-gate"),
    }
    for series in reversed(waiting):
        assert not q.claim(waiting[series], series)
    for key in running:
        q.finish(key, "browser", "browser_done")
    for expected in ("g1", "g2", "spec", "a", "b", "recover"):
        for series in reversed(waiting):
            if series != expected:
                assert not q.claim(waiting[series], series)
        key = waiting.pop(expected)
        assert q.claim(key, expected)
        q.finish(key, expected, "not_sent")


def test_each_unready_ticket_reserves_one_place_in_both_budgets(tmp_path):
    from review_run.review_queue import Queue

    q = Queue(tmp_path, clock=lambda: 10)
    path = tmp_path / "queue-limits.json"
    path.write_text('{"slots":3,"starts_per_hour":2}')
    a, b, c = [q.register(name, "sha") for name in "abc"]
    assert not q.claim(c, "c")
    path.write_text('{"slots":3,"starts_per_hour":3}')
    assert q.claim(c, "c")
    assert q.status(c, "c")["active"] == 1
    assert q.claim(b, "b")
    assert q.claim(a, "a")


def test_non_head_orphan_reclaimed_at_boundary_without_preempting_live_owner(tmp_path):
    from review_run.review_queue import Queue

    (tmp_path / "queue-limits.json").write_text('{"slots":2,"starts_per_hour":3}')
    now = [0]
    q = Queue(tmp_path, clock=lambda: now[0])
    live = q.register("live", "sha")
    assert q.claim(live, "live")
    q.launch(live, "live", "live-request")
    orphan = dead_running(tmp_path)
    now[0] = 1799
    gate = q.register("gate", "sha", kind="quality-gate")
    assert not q.claim(gate, "gate")
    now[0] = 1800
    assert q.claim(gate, "gate")
    assert q.status(orphan, "first")["outcome"] == "orphaned"
    assert q.status(live, "live")["phase"] == "running"
    assert q.status(gate, "gate")["active"] == 2


def test_legacy_reservation_promoted_at_approval(tmp_path):
    from review_run.review_queue import Queue

    q = Queue(tmp_path, clock=lambda: 10)
    ordinary = q.register("spec", "sha", kind="spec")
    gate = q.register("gate", "sha")
    with q.edit() as state:
        del state[gate]["kind"], state[gate]["recovery"]
    q.bind_review(gate, "gate", "sha", "quality-gate")
    assert not q.claim(ordinary, "spec")
    assert q.claim(gate, "gate")
    q.close(gate, "gate")
    assert q.claim(ordinary, "spec")


def test_snapshot_metrics_mixed_log(tmp_path):
    import json
    from review_run.review_queue import metrics

    log = tmp_path / "events"
    rows = {"old": ["wait_start", "stale"], "new": ["wait_start", "snapshot_enabled", "acquired",
            "worktree_changed", "worktree_changed", "invalid", "invalid"],
            "early": ["wait_start", "snapshot_enabled", "stale", "stale"],
            "later": ["recovery_wait", "acquired", "worktree_changed"]}
    log.write_text("".join(json.dumps(dict(id=key, time="2026-12-17T00:00:00+00:00", event=event)) + "\n"
                           for key, actions in rows.items() for event in actions))
    result = metrics(log)
    assert result["attempts"] == 3 and result["snapshot_enabled"] == 2
    assert result["worktree_unknown"] == 1
    assert result["stale"] == result["unsent"] == 2
    assert result["worktree_changed"] == result["invalid"] == 1


def test_hold_admission_keeps_order_and_budget(tmp_path, monkeypatch):
    from review_run.review_queue import Queue

    monkeypatch.setenv("REVIEW_RUN_GEMINI_WAIT_SECONDS", "4000")
    now = [0]
    q = Queue(tmp_path, clock=lambda: now[0])
    parked = q.register("s", "sha")
    first = q.register("s", "sha", kind="spec")
    assert not q.claim(first, "s")
    marker = tmp_path / "queue-hold"
    marker.touch()
    (tmp_path / "queue-limits.json").write_text('{"slots":2,"starts_per_hour":2}')
    code = q.register("s", "sha", kind="code")
    gate = q.register("s", "sha", kind="quality-gate")
    for key in (gate, code, first):
        assert not q.claim(key, "s")
        item = q.status(key, "s")
        assert item["ready"] and item["phase"] == "waiting"
        assert "acquired_at" not in item and item["deadline"] == 4000
    assert "acquired" not in (tmp_path / "review-queue.jsonl").read_text()
    marker.unlink()
    assert not q.claim(first, "s")
    assert q.claim(gate, "s")
    assert not q.claim(first, "s")
    q.finish(gate, "s", "committed")
    assert not q.claim(first, "s")
    q.close(parked, "s")
    assert not q.claim(code, "s")
    assert q.claim(first, "s")
    q.finish(first, "s", "committed")
    now[0] = 3599
    assert not q.claim(code, "s")
    now[0] = 3600
    marker.touch()
    assert not q.claim(code, "s")
    marker.unlink()
    assert q.claim(code, "s")


def test_hold_admission_expiry_during_claim(tmp_path, monkeypatch):
    from review_run import review_queue as rq

    now = [0]
    q = rq.Queue(tmp_path, clock=lambda: now[0])
    key = q.register("s", "sha")
    deadline = q.status(key, "s")["deadline"]

    original_limits = rq.limits

    def read_limits(home):
        now[0] = deadline
        return original_limits(home)

    monkeypatch.setattr(rq, "limits", read_limits)
    assert not q.claim(key, "s")
    assert q.gate(key, "s")["gemini"] == "queue_timeout"
    assert "acquired" not in (tmp_path / "review-queue.jsonl").read_text()


def test_hold_admission_lock_order(tmp_path):
    import subprocess
    from contextlib import contextmanager
    from review_run.review_queue import Queue

    script = """
import sys
from review_run.review_queue import Queue
q = Queue(sys.argv[1])
try:
    with q.locked(blocking=False):
        raise AssertionError("claim and hold must share the lock")
except BlockingIOError:
    print("blocked", flush=True)
with q.locked():
    (q.home / "queue-hold").touch()
"""
    class RacingQueue(Queue):
        @contextmanager
        def locked(self, **kwargs):
            with super().locked(**kwargs):
                child = subprocess.Popen([sys.executable, "-c", script, str(tmp_path)],
                                         cwd=Path(__file__).parents[1] / "src", stdout=subprocess.PIPE)
                assert child.stdout.readline() == b"blocked\n"
                yield
            assert child.wait(timeout=10) == 0

    q = Queue(tmp_path)
    key = q.register("s", "sha")
    assert RacingQueue(tmp_path).claim(key, "s")
    assert q.status(key, "s")["phase"] == "held"
    q.close(key, "s")
    assert not q.claim(q.register("s", "sha"), "s")


def test_hold_recovery_capacity_and_save_failure(tmp_path, monkeypatch):
    import pytest
    from types import SimpleNamespace
    from review_run import google, review_queue as rq

    monkeypatch.setenv("REVIEW_RUN_GEMINI_WAIT_SECONDS", "4000")
    now = [0]
    q = rq.Queue(tmp_path, clock=lambda: now[0])
    (tmp_path / "queue-limits.json").write_text('{"slots":1,"starts_per_hour":1}')
    live = q.register("s", "sha")
    assert q.claim(live, "s")
    q.launch(live, "s", "live")
    normal = q.register("s", "sha", kind="quality-gate")
    marker = tmp_path / "queue-hold"
    marker.touch()
    row = dict(head="sha", req="req")
    item = dict(request="req", outcome="stalled", closed="queue_timeout", deadline=0)

    def fail():
        current = q.status(row["queue_ticket"], "s")
        assert current["phase"] == "running" and current["active"] == 1
        assert current["closed"] == "queue_timeout" and current["request"] == "req"
        assert current["launched"] == current["acquired_at"] == 3600
        assert current["deadline"] == 0
        raise OSError("save")

    series = SimpleNamespace(path="s", save=fail)
    def tick(_):
        if now[0] == 0:
            q.finish(live, "s", "committed")
            marker.unlink()
            now[0] = 3599
        else:
            assert now[0] == 3599
            marker.touch()
            now[0] = 3600

    monkeypatch.setattr(rq.time, "sleep", tick)
    with pytest.raises(OSError, match="save"):
        google.reserve_recovery(q, series, row, item)
    assert q.status(row["queue_ticket"], "s")["outcome"] == "orphaned"
    assert q.status(normal, "s")["phase"] == "waiting"
    log = (tmp_path / "review-queue.jsonl").read_text()
    assert log.count('"acquired"') == 2 and log.count('"gate_closed"') == 1


def test_hold_recovery_takeover_and_timeout(tmp_path, monkeypatch):
    import pytest
    from review_run import review_queue as rq
    from review_run.backends.gemini_web import Stop

    now = [0]
    q = rq.Queue(tmp_path, clock=lambda: now[0])
    key = q.register("s", "sha")
    assert q.claim(key, "s")
    q.launch(key, "s", "req")
    (tmp_path / "queue-hold").touch()
    other = rq.Queue(tmp_path, clock=lambda: now[0])
    with pytest.raises(Stop, match="wrong_request"):
        other.takeover(key, "s", "other")
    other.takeover(key, "s", "req")
    parked = q.register("s", "sha", recovery=True)
    monkeypatch.setattr(rq.time, "sleep", lambda _: now.__setitem__(0, 1800))
    with pytest.raises(Stop, match="queue_timeout"):
        q.wait(parked, "s", recovery=("old", "stalled"))
    other.finish(key, "s", "committed")
    assert (tmp_path / "review-queue.jsonl").read_text().count('"acquired"') == 1


def test_hold_recovery_dead_owner_reaped_without_admission(tmp_path):
    from review_run.review_queue import Queue

    dead = dead_running(tmp_path)
    (tmp_path / "queue-hold").touch()
    q = Queue(tmp_path, clock=lambda: 1800)
    assert not q.claim(q.register("s", "sha"), "s")
    assert q.status(dead, "first")["outcome"] == "orphaned"


def test_start_interval_uses_latest_grant_even_after_release_and_clock_rollback(tmp_path):
    from review_run.review_queue import Queue

    now = [100]
    queue = Queue(tmp_path, clock=lambda: now[0])
    path = tmp_path / "queue-limits.json"
    path.write_text('{"slots":3,"starts_per_hour":10,"min_start_interval_seconds":15}')
    first = queue.register("first", "sha")
    assert queue.claim(first, "first")
    second = queue.register("second", "sha")
    now[0] = 114
    assert not queue.claim(second, "second")
    now[0] = 115
    assert queue.claim(second, "second")
    queue.finish(second, "second", "not_sent")
    third = queue.register("third", "sha")
    for timestamp in (90, 129):
        now[0] = timestamp
        assert not queue.claim(third, "third")
    now[0] = 130
    assert queue.claim(third, "third")


def test_custom_start_window_and_disabled_interval(tmp_path):
    from review_run.review_queue import Queue

    now = [100]
    queue = Queue(tmp_path, clock=lambda: now[0])
    path = tmp_path / "queue-limits.json"
    path.write_text('{"slots":4,"starts_per_hour":3,"start_window_seconds":30}')
    for name in ("one", "two"):
        assert queue.claim(queue.register(name, "sha"), name)
    path.write_text('{"slots":4,"starts_per_hour":3,"start_window_seconds":30,"min_start_interval_seconds":0}')
    now[0] = 99
    assert queue.claim(queue.register("three", "sha"), "three")
    fourth = queue.register("four", "sha")
    now[0] = 128
    assert not queue.claim(fourth, "four")
    now[0] = 129
    assert queue.claim(fourth, "four")


def test_human_check_preserves_waiting_order(tmp_path):
    import os
    from review_run.review_queue import Queue

    q = Queue(tmp_path)
    first = q.register("one", "sha")
    second = q.register("two", "sha")
    marker = tmp_path / f"human-verification-{os.getpid()}"
    marker.touch()
    assert not q.claim(first, "one")
    assert q.status(first, "one")["ready"]
    assert not q.claim(second, "two")
    marker.unlink()
    assert not q.claim(second, "two")
    assert q.claim(first, "one")
    q.finish(first, "one", "not_sent")
    assert q.claim(second, "two")


def test_human_check_blocks_hold_recovery_until_wait_deadline(tmp_path, monkeypatch):
    import os
    from review_run.review_queue import Queue

    monkeypatch.setenv("REVIEW_RUN_GEMINI_WAIT_SECONDS", "30")
    now = [10]
    q = Queue(tmp_path, clock=lambda: now[0])
    key = q.register("s", "sha", recovery=True, original_deadline=5)
    q.control("hold")
    (tmp_path / f"human-verification-{os.getpid()}").touch()
    now[0] = 39
    assert not q.claim(key, "s", recovery=("req", "stalled"))
    item = q.status(key, "s")
    assert (item["phase"], item["deadline"], item["wait_deadline"]) == ("waiting", 5, 40)
    now[0] = 40
    assert q.status(key, "s")["outcome"] == "queue_timeout"


def test_human_check_ignores_bad_markers_without_removing_them(tmp_path, monkeypatch):
    import os
    from review_run.review_queue import Queue

    q = Queue(tmp_path)
    key = q.register("s", "sha")
    for suffix in ("123", "0", "-1", "+123", "123.tmp", "9" * 50):
        (tmp_path / f"human-verification-{suffix}").touch()
    (tmp_path / "human-verification-456").mkdir()
    (tmp_path / "human-verification-789").symlink_to("human-verification-123")
    markers = set(tmp_path.glob("human-verification-*"))
    kill = os.kill

    def probe(pid, signal):
        if pid == 123:
            raise ProcessLookupError
        if pid == os.getpid() or pid > 2**31:
            return kill(pid, signal)
        raise PermissionError

    monkeypatch.setattr(os, "kill", probe)
    denied = tmp_path / "human-verification-321"
    denied.touch()
    assert not q.claim(key, "s")
    denied.unlink()
    assert q.claim(key, "s")
    assert set(tmp_path.glob("human-verification-*")) == markers
