"""One browser FIFO. Serialize only short transitions, never waiting or transport."""

import fcntl
import json
import math
import os
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .backends.gemini_web import require


def home():
    return Path(os.environ.get("GEMINI_WEB_CLI_HOME") or "~/.gemini-web-cli").expanduser().resolve()


def metrics(path, since=None, until=None):
    """Cohorts by registration. The historical log contains no post-answer outcomes."""
    waiting, admitted, elapsed = {}, set(), []
    counts = dict(attempts=0, acquired=0, overtakes=0, unsent=0, invalid=0, timeouts=0)
    for line in path.read_text().splitlines() if path.exists() else ():
        event = json.loads(line)
        key, action = event["id"], event["event"]
        at = datetime.fromisoformat(event["time"]).timestamp()
        if until is not None and at >= until:
            continue
        if action == "wait_start" and (since is None or at >= since):
            waiting[key] = at
            admitted.add(key)
            counts["attempts"] += 1
        elif key in admitted:
            if action == "acquired" and key in waiting:
                counts["overtakes"] += int(next(iter(waiting)) != key)
                elapsed.append(max(0, at - waiting.pop(key)))
                counts["acquired"] += 1
            elif action in ("gave_up", "cancelled", "owner_died"):
                waiting.pop(key, None)
                counts["timeouts"] += int(action == "gave_up")
                counts["unsent"] += 1
            elif action in ("not_sent", "stale", "invalid"):
                counts["invalid" if action == "invalid" else "unsent"] += 1
    return dict(
        counts,
        rate=counts["acquired"] / counts["attempts"] if admitted else None,
        wait_p90=sorted(elapsed)[math.ceil(len(elapsed) * 0.9) - 1] if elapsed else None,
    )


class Queue:
    def __init__(self, directory, clock=time.time):
        self.home = Path(directory)
        self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.owner = uuid.uuid4().hex
        self.clock = clock

    def event(self, item, name):
        self.events.append(
            dict(
                time=datetime.fromtimestamp(self.clock(), timezone.utc).isoformat(), id=item["id"], event=name
            )
        )

    @contextmanager
    def edit(self):
        path = self.home / "review-owners.json"
        fd = os.open(self.home / "review-owners.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "r+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            state = json.loads(path.read_bytes()) if path.exists() else {}
            before = json.dumps(state)
            self.events = []
            for key, item in state.items():
                if item["phase"] not in ("waiting", "held"):
                    continue
                if item.get("pid"):
                    try:
                        os.kill(item["pid"], 0)
                    except ProcessLookupError:
                        self.end(item, "owner_died")
                        continue
                if self.clock() >= item["deadline"]:
                    self.end(item, "queue_timeout")
            yield state
            after = json.dumps(state)
            if before != after:
                with tempfile.NamedTemporaryFile("w", dir=self.home, delete=False) as out:
                    out.write(after)
                    out.flush()
                    os.fsync(out)
                os.replace(out.name, path)
            if self.events:
                try:
                    log = self.home / "review-queue.jsonl"
                    with os.fdopen(
                        os.open(log, os.O_CREAT | os.O_APPEND | os.O_WRONLY | os.O_NOFOLLOW, 0o600), "a"
                    ) as stream:
                        for event in self.events:
                            print(json.dumps(event), file=stream)
                except OSError:
                    print("review queue: metrics unavailable", file=sys.stderr)

    def register(self, series, head):
        key = str(uuid.uuid4())
        limit = int(os.getenv("REVIEW_RUN_GEMINI_WAIT_SECONDS", "1800"))
        require(limit > 0, "invalid_queue_timeout")
        with self.edit() as state:
            now = self.clock()
            item = state[key] = dict(
                id=str(uuid.uuid4()),
                series=series,
                head=head,
                phase="waiting",
                start=now,
                deadline=now + limit,
            )
            self.event(item, "wait_start")
        return key

    @staticmethod
    def lookup(state, key, series):
        require(key in state and state[key]["series"] == series, "wrong_series", 20)
        return state[key]

    def notify(self, item):
        if not item.get("notified") and self.clock() - item["start"] >= 300:
            print(f"gemini: congested {item['id']}", file=sys.stderr, flush=True)
            self.event(item, "congested")
            item["notified"] = True

    def status(self, key, series):
        with self.edit() as state:
            item = self.lookup(state, key, series)
            if item["phase"] == "waiting":
                self.notify(item)
            return item.copy()

    def claim(self, key, series):
        with self.edit() as state:
            item = self.lookup(state, key, series)
            if item["phase"] != "waiting":
                return False
            require(item.get("owner", self.owner) == self.owner, "not_owner", 20)
            item.update(owner=self.owner, pid=os.getpid())
            self.notify(item)
            if next(k for k, v in state.items() if v["phase"] != "done") != key:
                return False
            self.event(item, "acquired")
            item.update(phase="held")
            return True

    def end(self, item, outcome):
        self.event(item, "gave_up" if outcome == "queue_timeout" else outcome)
        if item["phase"] != "waiting":
            self.event(item, "released")
        item.update(phase="done", outcome=outcome)

    def finish(self, key, series, outcome):
        with self.edit() as state:
            item = self.lookup(state, key, series)
            require(item.get("owner") == self.owner and item["phase"] in ("held", "running"), "not_owner", 20)
            self.end(item, outcome)

    def close(self, key, series, reason="cancelled"):
        with self.edit() as state:
            item = self.lookup(state, key, series)
            if item["phase"] == "running":
                if "closed" not in item:
                    item["closed"] = reason
                    self.event(item, "gate_closed")
            elif item["phase"] != "done":
                self.end(item, reason)
            return self.report(item)

    @staticmethod
    def report(item):
        return dict(
            id=item["id"],
            phase=item["phase"],
            gemini=item.get("closed", item.get("outcome")),
            outcome=item.get("outcome"),
            deadline=item["deadline"],
        )

    def gate(self, key, series):
        while True:
            item = self.status(key, series)
            if item["phase"] == "done" or item.get("closed"):
                return self.report(item)
            if self.clock() >= item["deadline"]:
                return self.close(key, series, "queue_timeout")
            time.sleep(1)

    def launch(self, key, series, request):
        with self.edit() as state:
            item = self.lookup(state, key, series)
            require(item["phase"] == "held" and item["owner"] == self.owner, "not_owner", 20)
            item.update(phase="running", request=request)

    def takeover(self, key, series, request):
        # Caller holds the exclusive series lock; a PID alone never authorizes recovery.
        with self.edit() as state:
            item = self.lookup(state, key, series)
            require(item["phase"] == "running" and item["request"] == request, "wrong_request", 20)
            item.update(owner=self.owner, pid=os.getpid())

    def wait(self, key, series):
        while not self.claim(key, series):
            item = self.status(key, series)
            require(item["phase"] == "waiting", item.get("outcome", "not_waiting"), 20)
            time.sleep(1)
        return self.status(key, series)


def command(args):
    from types import SimpleNamespace
    from .backends.gemini_web import checked_review_dir, fingerprint, Stop
    from .contracts import resolve_contract_dir

    try:
        if args.action == "metrics":
            bounds = [datetime.fromisoformat(v).timestamp() if v else None for v in (args.since, args.until)]
            return 0, metrics(home() / "review-queue.jsonl", *bounds)
        require(args.review_dir, "review_dir_required")
        root = Path(args.repo).expanduser().resolve()
        path = str(checked_review_dir(root, Path(args.review_dir).expanduser().absolute()))
        queue = Queue(home())
        if args.action == "register":
            require(args.expected_sha, "expected_sha_required")
            pin = fingerprint(
                SimpleNamespace(
                    repo_root=root,
                    expected_sha=args.expected_sha,
                    contract_dir=resolve_contract_dir(args.contract_dir),
                )
            )
            key = queue.register(path, pin["head"])
        else:
            key = args.ticket
            require(key, "ticket_required")
        if args.action == "gate":
            info = queue.gate(key, path)
        elif args.action == "cancel":
            info = queue.close(key, path)
        else:
            info = queue.report(queue.status(key, path))
        return 0, dict(info, ticket=key)
    except Stop as exc:
        return exc.code, dict(error=str(exc))
    except (OSError, ValueError, KeyError, TypeError):
        return 20, dict(error="queue_unavailable")
