"""The public browser protocol runs outside Git and shares the review FIFO."""

import json
import os
import select
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from review_run.review_queue import Queue, metrics


def browser(home, request="private", kind="task"):
    return subprocess.Popen(
        [sys.executable, "-m", "review_run.cli", "queue", "browser",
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
            assert ready(child) == {"browser": 1, "lease": "owned"}
            key = queue.register("review", "sha")
            assert not queue.claim(key, "review")
        finally:
            child.communicate("release\n", timeout=5)
    assert child.returncode == 0
    assert queue.claim(key, "review")
    log = tmp_path / "review-queue.jsonl"
    assert "private" not in log.read_text()
    assert metrics(log)["attempts"] == 1


def test_review_child_borrows_only_its_request_and_never_releases_review(tmp_path):
    queue = Queue(tmp_path)
    key = queue.register("review", "sha")
    assert queue.claim(key, "review")
    queue.launch(key, "review", "private")
    with queue.edit() as state:
        state[key]["transport_pid"] = os.getpid()
    with browser(tmp_path) as child:
        try:
            assert ready(child) == {"browser": 1, "lease": "borrowed"}
        finally:
            child.communicate("release\n", timeout=5)
    assert child.returncode == 0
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
