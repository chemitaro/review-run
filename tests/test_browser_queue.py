"""The public browser protocol runs outside Git and shares the review queue."""

import json
import os
import select
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from review_run.review_queue import Queue, metrics


def browser(home, request="private", kind="task", *, fixed_clock=False):
    command = ["-m", "review_run.cli"]
    if fixed_clock:
        command = ["-c", """
from functools import partial
from review_run import review_queue
from review_run.cli import main
review_queue.Queue = partial(review_queue.Queue, clock=lambda: 100)
raise SystemExit(main())
"""]
    return subprocess.Popen(
        [sys.executable, *command, "queue", "browser",
         "--request-id", request, "--kind", kind],
        cwd=home, env={**os.environ, "GEMINI_WEB_CLI_HOME": str(home),
                       "PYTHONPATH": str(Path(__file__).parents[1] / "src")},
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )


def ready(child):
    assert select.select([child.stdout], [], [], 5)[0]
    line = child.stdout.readline()
    assert line, child.poll()
    return json.loads(line)


def test_browser_serializes_with_reviews_until_release(tmp_path):
    queue = Queue(tmp_path)
    with browser(tmp_path) as child:
        try:
            reply = ready(child)
            assert type(reply["wait_ms"]) is int and reply["wait_ms"] >= 0
            assert reply == {"browser": 1, "lease": "owned", "wait_ms": reply["wait_ms"], "active": 1}
            key = queue.register("review", "sha")
            assert not queue.claim(key, "review")
        finally:
            child.communicate("release\n", timeout=5)
    assert child.returncode == 0
    assert queue.claim(key, "review")
    log = tmp_path / "review-queue.jsonl"
    assert "private" not in log.read_text()
    assert metrics(log)["attempts"] == 1


@pytest.mark.parametrize("hold", ["off", "hold_recovery_before_launch", "hold_recovery_after_launch"])
def test_review_child_borrows_only_its_request_and_never_releases_review(tmp_path, hold):
    now = [100]
    queue = Queue(tmp_path, clock=lambda: now[0])
    key = queue.register("review", "sha")
    now[0] += 3
    assert queue.claim(key, "review")
    if hold == "hold_recovery_before_launch":
        (tmp_path / "queue-hold").touch()
    queue.launch(key, "review", "private")
    with queue.edit() as state:
        state[key]["transport_pid"] = os.getpid()
    if hold == "hold_recovery_after_launch":
        (tmp_path / "queue-hold").touch()
    with browser(tmp_path) as child:
        try:
            assert ready(child) == {"browser": 1, "lease": "borrowed", "wait_ms": 3000, "active": 1}
        finally:
            child.communicate("release\n", timeout=5)
    assert child.returncode == 0
    with browser(tmp_path, kind="chat") as child:
        out, _ = child.communicate(timeout=5)
        assert child.returncode == 20
        assert json.loads(out)["error"] == "wrong_request"
    with browser(tmp_path, "other") as child:
        out, _ = child.communicate(timeout=5)
        assert child.returncode == 20
        assert json.loads(out)["error"] == "wrong_request"
    assert queue.status(key, "review")["phase"] == "running"
    assert len(json.loads((tmp_path / "review-owners.json").read_text())) == 1


def test_disconnect_while_waiting_and_deep_research_visibility(tmp_path):
    queue = Queue(tmp_path)
    key = queue.register("review", "sha")
    assert queue.claim(key, "review")
    queue.launch(key, "review", "private")
    with queue.edit() as state:
        state[key]["transport_pid"] = os.getppid()
    # Knowing the request ID is insufficient when a different process owns it.
    with browser(tmp_path) as child:
        out, _ = child.communicate(timeout=4)
        assert child.returncode == 20
        assert json.loads(out)["error"] == "disconnected"
    queue.finish(key, "review", "not_sent")
    with browser(tmp_path, kind="deep-research") as child:
        try:
            assert ready(child)["lease"] == "owned"
            assert "deep_research_held" in (tmp_path / "review-queue.jsonl").read_text()
        finally:
            child.communicate("release\n", timeout=5)


def test_broker_crash_protects_live_client_then_releases_dead_pair(tmp_path):
    client = subprocess.Popen(
        [sys.executable, "-c", """
import subprocess, sys
p = subprocess.Popen([sys.executable, '-m', 'review_run.cli', 'queue', 'browser',
                      '--kind', 'task', '--request-id', 'other'], stdin=subprocess.PIPE,
                     stdout=subprocess.PIPE)
assert p.stdout.readline()
p.kill()
p.wait()
print('ready', flush=True)
sys.stdin.readline()
"""], cwd=tmp_path, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        env={**os.environ, "GEMINI_WEB_CLI_HOME": str(tmp_path),
             "PYTHONPATH": str(Path(__file__).parents[1] / "src")},
    )
    queue = Queue(tmp_path)
    with client:
        try:
            assert select.select([client.stdout], [], [], 5)[0]
            assert client.stdout.readline() == "ready\n"
            key = queue.register("review", "sha")
            assert not queue.claim(key, "review")
        finally:
            client.communicate(timeout=5)
    assert queue.claim(key, "review")


def test_review_marker_cannot_acquire_or_authorize_a_lease(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_WEB_CLI_REVIEW", "1")
    with browser(tmp_path) as child:
        out, _ = child.communicate(timeout=5)
        assert child.returncode == 20
        assert json.loads(out)["error"] == "wrong_request"
    assert not (tmp_path / "review-owners.json").exists()


def test_owned_release_leaves_other_lease_running_and_spends_a_start(tmp_path):
    queue = Queue(tmp_path, clock=lambda: 100)
    (tmp_path / "queue-limits.json").write_text('{"slots":2,"starts_per_hour":2}')
    first = queue.register("review", "sha")
    assert queue.claim(first, "review")
    queue.launch(first, "review", "first")
    with browser(tmp_path, kind="deep-research", fixed_clock=True) as child:
        try:
            reply = ready(child)
            assert reply["lease"] == "owned" and reply["active"] == 2
        finally:
            child.communicate("release\n", timeout=5)
    assert child.returncode == 0
    assert queue.status(first, "review")["phase"] == "running"
    next_ticket = queue.register("gate", "sha", kind="quality-gate")
    assert not queue.claim(next_ticket, "gate")
    events = (tmp_path / "review-queue.jsonl").read_text()
    assert events.count('"released"') == 1 and events.count('"acquired"') == 2


def test_hold_admission_disconnect_without_lease(tmp_path):
    (tmp_path / "queue-hold").touch()
    (tmp_path / "queue-limits.json").write_text('{"slots":3,"starts_per_hour":5}')
    for kind in ("task", "chat", "deep-research"):
        with browser(tmp_path, kind=kind) as child:
            out, _ = child.communicate(timeout=10)
            assert child.returncode == 20
            assert json.loads(out) == {"error": "disconnected"}
    items = json.loads((tmp_path / "review-owners.json").read_text()).values()
    assert len(items) == 3
    assert all(i["outcome"] == "cancelled" and "acquired_at" not in i for i in items)


def control(home, *args, rc=0):
    result = subprocess.run(
        [sys.executable, "-m", "review_run.cli", "queue", *args], cwd=home.parent,
        env=dict(os.environ, GEMINI_WEB_CLI_HOME=str(home),
                 PYTHONPATH=str(Path(__file__).parents[1] / "src")),
        capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == rc, result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize("settings", [None, b'{ "slots": 2, "starts_per_hour": 3 }\n'])
def test_hold_control_shared_home(tmp_path, settings):
    home = tmp_path / "shared"
    home.mkdir()
    limits = home / "queue-limits.json"
    if settings:
        limits.write_bytes(settings)
    assert control(home, "status") == {"hold": False}
    for action in ("hold", "hold", "release-hold", "release-hold"):
        value = action == "hold"
        assert control(home, action) == {"hold": value}
        assert control(home, "status") == {"hold": value}
        assert control(tmp_path / "other", "status") == {"hold": False}
        assert (limits.read_bytes() if limits.exists() else None) == settings
        assert not (home / "review-owners.json").exists()
        if value:
            assert (home / "queue-hold").stat().st_mode & 0o777 == 0o600


def test_hold_control_ticket_and_arguments(tmp_path, monkeypatch, capsys):
    from review_run.cli import main

    home = tmp_path / "shared"
    monkeypatch.setenv("GEMINI_WEB_CLI_HOME", str(home))
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".gitignore").write_text(".workbench/\n")
    path = tmp_path / ".workbench/gemini"
    q = Queue(home)
    key = q.register(str(path), "sha")
    options = ["--repo", str(tmp_path), "--review-dir", str(path)]
    for action in ("hold", "hold", "release-hold", "release-hold"):
        control(home, action)
        status = control(home, "status", *options, "--ticket", key)
        assert status["hold"] is (action == "hold")
        assert key not in json.dumps(status) and status["phase"] == "waiting"
        assert q.status(status["ticket"], str(path))["id"] == status["id"]
    for args in (options, ["--ticket", key], ["--ticket", ""], ["--review-dir", ""],
                 [*options, "--ticket", ""]):
        control(home, "status", *args, rc=64)
    for option in ("repo", "review-dir", "ticket", "expected-sha", "contract-dir", "kind",
                   "request-id", "since", "until"):
        for action in ("hold", "release-hold", "status"):
            q.control("hold" if action == "release-hold" else "release-hold")
            assert main(["queue", action, "--" + option, "task" if option == "kind" else "."]) == 64
            assert q.control("status") == {"hold": action == "release-hold"}
            capsys.readouterr()


@pytest.mark.parametrize("bad", ["link", "multiple", "data", "fifo", "directory"])
def test_hold_control_invalid_marker(tmp_path, bad):
    from review_run.backends.gemini_web import Stop

    q = Queue(tmp_path)
    live = q.register("s", "sha")
    assert q.claim(live, "s")
    marker = tmp_path / "queue-hold"
    if bad == "link":
        marker.symlink_to("missing")
    elif bad == "multiple":
        marker.touch()
        os.link(marker, tmp_path / "other")
    elif bad == "data":
        marker.write_text("invalid")
    elif bad == "fifo":
        os.mkfifo(marker)
    else:
        marker.mkdir()
    for action in ("status", "hold", "release-hold"):
        assert control(tmp_path, action, rc=20) == {"error": "invalid_queue_hold"}
    q.finish(live, "s", "committed")
    with pytest.raises(Stop, match="invalid_queue_hold"):
        q.claim(q.register("s", "sha"), "s")
    assert os.path.lexists(marker)


def test_hold_control_io_failure_and_concurrency(tmp_path, monkeypatch, capsys):
    from concurrent.futures import ThreadPoolExecutor
    from review_run.cli import main

    monkeypatch.setenv("GEMINI_WEB_CLI_HOME", str(tmp_path))
    marker = tmp_path / "queue-hold"
    with ThreadPoolExecutor(2) as pool:
        for action in ("hold", "release-hold"):
            results = list(pool.map(lambda _: control(tmp_path, action), range(2)))
            assert results == [{"hold": action == "hold"}] * 2
    marker.touch()
    with monkeypatch.context() as patch:
        def deny(path):
            raise PermissionError
        patch.setattr(Path, "unlink", deny)
        assert main(["queue", "release-hold"]) == 20
        assert json.loads(capsys.readouterr().out) == {"error": "queue_unavailable"}
    assert control(tmp_path, "status") == {"hold": True}


@pytest.mark.parametrize("action", ["hold", "release-hold"])
@pytest.mark.parametrize("after", [False, True])
def test_hold_control_interrupted(tmp_path, action, after):
    if action == "release-hold":
        control(tmp_path, "hold")
    script = """
import os, sys
from review_run.cli import main
action, after = sys.argv[1:]
name = "open" if action == "hold" else "unlink"
original = getattr(os, name)
def interrupt(path, *args, **kwargs):
    if os.path.basename(path) == "queue-hold":
        if after == "True":
            original(path, *args, **kwargs)
        os._exit(77)
    return original(path, *args, **kwargs)
setattr(os, name, interrupt)
main(["queue", action])
"""
    proc = subprocess.run([sys.executable, "-c", script, action, str(after)],
                          cwd=Path(__file__).parents[1] / "src",
                          env=dict(os.environ, GEMINI_WEB_CLI_HOME=str(tmp_path)))
    assert proc.returncode == 77
    assert control(tmp_path, "status") == {"hold": (after == (action == "hold"))}
    assert control(tmp_path, action) == {"hold": action == "hold"}


def test_hold_browser_timeout_without_lease(tmp_path):
    (tmp_path / "queue-hold").touch()
    script = """
from functools import partial
from types import SimpleNamespace
from review_run import review_queue as rq
from review_run.cli import main
now = [0]
rq.Queue = partial(rq.Queue, clock=lambda: now[0])
def tick(*args):
    assert now[0] == 0
    now[0] = 1800
    return [], [], []
rq.select = SimpleNamespace(select=tick)
raise SystemExit(main())
"""
    result = subprocess.run(
        [sys.executable, "-c", script, "queue", "browser", "--kind", "task", "--request-id", "test"],
        cwd=Path(__file__).parents[1] / "src", input="", capture_output=True, text=True,
        env=dict(os.environ, GEMINI_WEB_CLI_HOME=str(tmp_path), REVIEW_RUN_GEMINI_WAIT_SECONDS="1800"),
    )
    assert result.returncode == 20
    assert json.loads(result.stdout) == {"error": "queue_timeout"}
    assert "acquired" not in (tmp_path / "review-queue.jsonl").read_text()
