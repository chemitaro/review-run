"""Shared browser leases. Serialize only short transitions, never waiting or transport."""

import fcntl
import hashlib
import hmac
import json
import math
import os
import select
import stat
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .backends.gemini_web import Stop, require, strict


def home():
    return Path(os.environ.get("GEMINI_WEB_CLI_HOME") or "~/.gemini-web-cli").expanduser().resolve()


def metrics(path, since=None, until=None):
    """Cohorts by registration. The historical log contains no post-answer outcomes."""
    waiting, admitted, elapsed = {}, set(), []
    counts = dict(attempts=0, acquired=0, overtakes=0, unsent=0, invalid=0, timeouts=0)
    seen = {name: set() for name in ("snapshot_enabled", "worktree_changed", "stale", "unsent", "invalid")}
    for line in path.read_text().splitlines() if path.exists() else ():
        event = json.loads(line)
        key, action = event["id"], event["event"]
        at = datetime.fromisoformat(event["time"]).timestamp()
        if until is not None and at >= until:
            continue
        if action == "wait_start" and key not in admitted and (since is None or at >= since):
            waiting[key] = at
            admitted.add(key)
            counts["attempts"] += 1
        elif key in admitted:
            if action in ("snapshot_enabled", "worktree_changed", "stale"):
                seen[action].add(key)
            if action == "acquired" and key in waiting:
                counts["overtakes"] += int(next(iter(waiting)) != key)
                elapsed.append(max(0, at - waiting.pop(key)))
                counts["acquired"] += 1
            elif action in ("gave_up", "cancelled", "owner_died"):
                waiting.pop(key, None)
                counts["timeouts"] += int(action == "gave_up")
                seen["unsent"].add(key)
            elif action in ("not_sent", "stale", "invalid"):
                waiting.pop(key, None)
                seen["invalid" if action == "invalid" else "unsent"].add(key)
    seen["worktree_changed"] &= seen["snapshot_enabled"]
    counts.update({k: len(v) for k, v in seen.items()})
    counts["worktree_unknown"] = len(admitted - seen["snapshot_enabled"])
    return dict(
        counts,
        rate=counts["acquired"] / counts["attempts"] if admitted else None,
        wait_p90=sorted(elapsed)[math.ceil(len(elapsed) * 0.9) - 1] if elapsed else None,
    )


def exited(pid):
    if type(pid) is not int or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except (OSError, OverflowError):
        pass
    return False


ORPHAN_LIMIT = 1800
DEFAULT_WAIT = 1800  # From registration to the verdict, for each question of a review.


def record_json(path):
    # The queue lock is held: only bounded local metadata, no browser, subprocess or series lock.
    try:
        if path.resolve() != path:
            return {}
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if stat.S_ISREG(info.st_mode) and info.st_size <= 1024 * 1024:
                return strict(stream.read(1024 * 1024))
    except (OSError, ValueError, RecursionError, RuntimeError):
        pass
    return {}


def reclaimable(home, item, now):
    if not exited(item["pid"]) or ("transport_pid" in item and not exited(item["transport_pid"])):
        return False
    # A direct lease has exactly two processes and no review series to recover.
    if item.get("browser") and "transport_pid" in item:
        return True
    key = hashlib.sha256(item["request"].encode()).hexdigest()[:16]
    record = home / "requests" / key
    lock = record / "lock"
    owner = record_json(lock / "owner.json")
    meta = record_json(record / "meta.json")
    runs = meta.get("runs")
    last = runs[-1] if isinstance(runs, list) and runs and isinstance(runs[-1], dict) else {}
    # A child can outlive review-run. The CLI takes its lock before updating active.
    for source in (owner, meta.get("active"), last if last.get("status") == "running" else None):
        pid = source.get("pid") if isinstance(source, dict) else None
        if type(pid) is int and pid > 0 and not exited(pid):
            return False
    if (
        not os.path.lexists(lock)
        and meta.get("schema") == 2 and meta.get("key") == key and meta.get("request_id") == item["request"]
        and "active" in meta and meta["active"] is None
        and last.get("status") in ("completed", "failed", "aborted") and type(last.get("code")) is int
        and last["code"] != 9
    ):
        return True
    # Old ledgers have only registration time. A missing record is never evidence of non-delivery.
    return now - item.get("launched", item["start"]) >= ORPHAN_LIMIT


def limits(home):
    path = home / "queue-limits.json"
    try:
        path.lstat()
    except FileNotFoundError:
        return 1, None, 3600, 0
    except OSError:
        raise Stop("invalid_queue_limits") from None
    config = record_json(path.absolute())
    values = config.get("slots"), config.get("starts_per_hour"), config.get("start_window_seconds", 3600)
    require(all(type(n) is int and 0 < n < 2**53 for n in values), "invalid_queue_limits", 20)
    interval = config.get("min_start_interval_seconds", 0)
    require(type(interval) is int and 0 <= interval < 2**53, "invalid_queue_limits", 20)
    return *values, interval


def occupied(state):
    return sum(v["phase"] in ("held", "running") for v in state.values())


def lease_stats(item):
    if "handover_active" in item:
        return dict(wait_ms=0, active=item["handover_active"])
    wait = max(0, item["acquired_at"] - item["start"])
    return dict(wait_ms=int(wait * 1000), active=item["active"])


def priority(item):
    if item.get("browser") or item.get("recovery"):
        return 2
    return 0 if item.get("kind") == "quality-gate" else 1


def registration_id(ticket, pin):
    # The ticket is private. Bind the anonymous UUID to the clean registration
    # without putting the branch, digest or a new field in the shared ledger.
    raw = json.dumps(pin, sort_keys=True).encode()
    tag = hmac.digest(ticket.encode(), raw, "sha256")
    return str(uuid.UUID(bytes=tag[:16], version=4))


def ticket_ref(key):
    """A local reservation ID, independent of the wait ID in the public log."""
    if not key or key.startswith("local:"):
        return key
    return "local:" + hashlib.sha256(key.encode()).hexdigest()


def ticket_key(state, value):
    # Existing callers can still present the private key. New callers pass the
    # ticket field unchanged and only the local owner ledger resolves it.
    if not value or not value.startswith("local:"):
        return value
    return next((key for key in state if ticket_ref(key) == value), None)


def read_ledger(path):
    # Resolve local IDs only from the owner's private file, checked on the open descriptor.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600):
            raise ValueError("unsafe queue ledger")
        return stream.read()


class Queue:
    def __init__(self, directory, clock=time.time):
        self.home = Path(directory)
        self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.owner = uuid.uuid4().hex
        self.clock = clock
        self.pause = time.sleep

    def event(self, item, name):
        self.events.append(
            dict(
                time=datetime.fromtimestamp(self.clock(), timezone.utc).isoformat(), id=item["id"], event=name
            )
        )

    @contextmanager
    def locked(self, *, blocking=True):
        fd = os.open(self.home / "review-owners.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "r+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
            yield

    def held_back(self):
        """Read the marker under the owner lock, independently of the ledger."""
        try:
            info = (self.home / "queue-hold").lstat()
        except FileNotFoundError:
            return False
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size == 0,
                "invalid_queue_hold", 20)
        return True

    def human_check_pending(self):
        for marker in self.home.glob("human-verification-*"):
            suffix = marker.name.removeprefix("human-verification-")
            if not suffix.isascii() or not suffix.isdecimal() or suffix.startswith("0"):
                continue
            try:
                if not stat.S_ISREG(marker.lstat().st_mode):
                    continue
            except OSError:
                continue
            try:
                os.kill(int(suffix), 0)
            except PermissionError:
                return True
            except (OSError, OverflowError):
                continue
            return True
        return False

    def control(self, action):
        marker = self.home / "queue-hold"
        with self.locked():
            hold = self.held_back()
            if action == "hold" and not hold:
                os.close(os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600))
                hold = True
            elif action == "release-hold" and hold:
                marker.unlink()
                hold = False
            return dict(hold=hold)

    @contextmanager
    def edit(self, *, blocking=True, only=None):
        path = self.home / "review-owners.json"
        with self.locked(blocking=blocking):
            try:
                state = json.loads(read_ledger(path))
            except FileNotFoundError:
                state = {}
            if only is not None:
                only = ticket_key(state, only)
                require(only is not None, "wrong_series", 20)
            before = json.dumps(state)
            self.events = []
            for key, item in state.items():
                if only is not None and key != only:
                    continue
                if item["phase"] not in ("waiting", "held"):
                    continue
                if exited(item.get("pid")):
                    self.end(item, "owner_died")
                    continue
                if self.clock() >= item.get("wait_deadline", item["deadline"]):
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

    def register(self, series, head, *, kind=None, recovery=False, browser=None, pin=None, original_deadline=None,
                 questions=1):
        key = str(uuid.uuid4())
        explicit = os.getenv("REVIEW_RUN_GEMINI_WAIT_SECONDS")
        limit = DEFAULT_WAIT * questions if explicit is None else int(explicit)
        require(limit > 0, "invalid_queue_timeout")
        with self.edit() as state:
            now = self.clock()
            item = state[key] = dict(
                id=registration_id(key, pin),
                series=series,
                kind=kind,
                recovery=recovery,
                head=head,
                phase="waiting",
                start=now,
                deadline=now + limit,
            )
            if explicit is None:
                item["questions"] = questions
            if original_deadline is not None:
                # Recovery may wait for a browser even after the verdict deadline.
                item["wait_deadline"] = item["deadline"]
                item["deadline"] = original_deadline
            if browser:
                item.update(browser=browser, pid=os.getpid())
                self.event(item, "browser_wait")
            else:
                self.event(item, "recovery_wait" if recovery else "wait_start")
                if not recovery:
                    self.event(item, "snapshot_enabled")
        return key

    @staticmethod
    def lookup(state, key, series):
        key = ticket_key(state, key)
        require(key in state and state[key]["series"] == series, "wrong_series", 20)
        return state[key]

    def bind_review(self, key, series, head, kind, *, pin=None, questions=1):
        with self.edit() as state:
            key = ticket_key(state, key)
            item = self.lookup(state, key, series)
            require(item["phase"] == "waiting", item.get("outcome", "not_waiting"), 20)
            if pin is not None:
                require(item["id"] in (registration_id(key, pin), registration_id(key, None)),
                        "worktree_changed", 20)
            require(not item.get("browser") and not item.get("recovery"), "wrong_request", 20)
            require(item["head"] == head, "worktree_changed", 20)
            require(item.get("kind") in (None, kind), "wrong_kind", 20)
            item["kind"] = kind
            # Each question of a split review adds one default budget. A caller who chose the budget
            # has no "questions" here and keeps it.
            if item.get("questions", questions) != questions:
                item.update(questions=questions, deadline=item["start"] + DEFAULT_WAIT * questions)

    def notify(self, item):
        if not item.get("notified") and self.clock() - item["start"] >= 300:
            print(f"gemini: congested {item['id']}", file=sys.stderr, flush=True)
            self.event(item, "congested")
            item["notified"] = True

    def status(self, key, series, *, include_hold=False):
        with self.edit() as state:
            item = self.lookup(state, key, series)
            if item["phase"] == "waiting":
                self.notify(item)
            if include_hold:
                return dict(item, hold=self.held_back())
            return item.copy()

    def claim(self, key, series, *, recovery=None):
        with self.edit() as state:
            item = self.lookup(state, key, series)
            if item["phase"] != "waiting":
                return False
            require(item.get("owner", self.owner) == self.owner, "not_owner", 20)
            item.update(owner=self.owner, pid=os.getpid(), ready=True)
            self.notify(item)
            now = self.clock()
            for other in state.values():
                if other["phase"] == "running" and reclaimable(self.home, other, now):
                    self.end(other, "orphaned")
            slots, start_limit, window, interval = limits(self.home)
            hold = self.held_back()
            if self.human_check_pending():
                return False
            if hold and not (item.get("recovery") and recovery):
                return False
            active = occupied(state)
            available = slots - active
            if start_limit is not None:
                # Include future timestamps after a clock rollback, even for released leases.
                available = min(available, self.starts_left(state, now, start_limit, window, interval))
            if available <= 0:
                return False
            waiting = [v for v in state.values() if v["phase"] == "waiting"]
            if hold:
                waiting = [v for v in waiting if v.get("recovery")]
            # Stable sort keeps ledger insertion order. Each unready reservation
            # occupies one candidate position but never consumes a start.
            waiting.sort(key=priority)
            candidate = next((v for v in waiting[:available] if v.get("ready")), None)
            if candidate is not item:
                return False
            now = self.clock()
            if now >= item.get("wait_deadline", item["deadline"]):
                self.end(item, "queue_timeout")
                return False
            self.event(item, "acquired")
            item.update(acquired_at=now, active=active + 1)
            if hold:
                request, closed = recovery
                item.update(phase="running", request=request, launched=now, closed=closed)
                self.event(item, "gate_closed")
            else:
                item["phase"] = "held"
            return True

    @staticmethod
    def starts_left(state, now, start_limit, window, interval):
        # A split review starts again inside its lease, and Gemini sees each start.
        grants = [t for v in state.values() if "acquired_at" in v for t in (v["acquired_at"], *v.get("restarts", ()))]
        if interval and grants and now - max(grants) < interval:
            return 0
        return start_limit - sum(t > now - window for t in grants)

    def relaunch(self, key, series, previous, request, *, extend=False):
        """Move a running lease to the next question. Only a format repair, unknown at the start, adds its budget."""
        while True:
            with self.edit() as state:
                item = self.lookup(state, key, series)
                require(item["phase"] == "running" and item["owner"] == self.owner, "not_owner", 20)
                require(item["request"] == previous, "wrong_request", 20)
                now = self.clock()
                if not item.get("closed") and now >= item["deadline"]:
                    item["closed"] = "queue_timeout"
                    self.event(item, "gate_closed")
                reason = item.get("closed")
                _, start_limit, window, interval = limits(self.home)
                if not reason and (start_limit is None
                                   or self.starts_left(state, now, start_limit, window, interval) > 0):
                    item.update(request=request, launched=now, restarts=[*item.get("restarts", []), now])
                    item.pop("transport_pid", None)
                    if extend and "questions" in item:  # A caller who chose the budget keeps it.
                        item.update(questions=item["questions"] + 1, deadline=item["deadline"] + DEFAULT_WAIT)
                    return
            # Queue.edit persists changes only on normal exit.
            require(not reason, reason, 20)
            self.pause(1)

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
            item.update(phase="running", request=request, launched=self.clock())

    def takeover(self, key, series, request):
        # Caller holds the exclusive series lock; a PID alone never authorizes recovery.
        with self.edit() as state:
            item = self.lookup(state, key, series)
            require(item["phase"] == "running" and item["request"] == request, "wrong_request", 20)
            item.update(owner=self.owner, pid=os.getpid(), handover_active=occupied(state))

    def wait(self, key, series, *, recovery=None):
        while not self.claim(key, series, recovery=recovery):
            item = self.status(key, series)
            require(item["phase"] == "waiting", item.get("outcome", "not_waiting"), 20)
            time.sleep(1)
        return self.status(key, series)


def browser_lease(queue, request, kind):
    """Hold one lease over a private pipe for the lifetime of the browser operation."""
    require(request and kind in ("task", "chat", "deep-research"), "browser_arguments_required")
    parent = os.getppid()
    require(parent > 1, "disconnected", 20)
    with queue.edit() as state:
        for item in state.values():
            if item["phase"] == "running" and item.get("transport_pid") == parent:
                require(not item.get("browser") and kind == "task" and item["request"] == request,
                        "wrong_request", 20)
                # The review owns the ticket until it has inspected the transport result.
                return 0, dict(browser=1, lease="borrowed", **lease_stats(item))
        require(os.getenv("GEMINI_WEB_CLI_REVIEW") != "1", "wrong_request", 20)
    series = "browser"
    key = queue.register(series, None, browser=kind)
    while not queue.claim(key, series):
        item = queue.status(key, series)
        require(item["phase"] == "waiting", item.get("outcome", "not_waiting"), 20)
        if select.select([sys.stdin], [], [], 1)[0]:
            queue.close(key, series)
            require(False, "disconnected", 20)
    with queue.edit() as state:
        item = queue.lookup(state, key, series)
        require(item["phase"] == "held" and item["owner"] == queue.owner, "not_owner", 20)
        if kind == "deep-research":
            queue.event(item, "deep_research_held")
        item.update(phase="running", request=request, launched=queue.clock(), transport_pid=parent)
    print(json.dumps(dict(browser=1, lease="owned", **lease_stats(item))), flush=True)
    require(sys.stdin.readline(9) == "release\n", "disconnected", 20)
    queue.finish(key, series, "browser_done")
    return 0, dict(browser=1, released=True)


def public_report(ticket):
    """Read the last atomic snapshot without expiring leases or emitting diagnostics."""
    unavailable = 20, {"error": "report_unavailable"}
    reasons = (None, "cancelled", "queue_timeout", "owner_died", "orphaned", "stale",
               "not_sent", "invalid", "committed", "model_mismatch", "stalled", "abandoned")
    try:
        state = strict(read_ledger(home() / "review-owners.json"))
        ticket = ticket_key(state, ticket)
        if not ticket or str(uuid.UUID(ticket, version=4)) != ticket:
            return unavailable
        item = state[ticket]
        wait_id = item["id"]
        if wait_id in state or str(uuid.UUID(wait_id, version=4)) != wait_id:
            return unavailable
        kind, phase = item.get("kind"), item["phase"]
        if kind not in (None, "spec", "code", "quality-gate") or item.get("browser"):
            return unavailable
        if phase not in ("waiting", "held", "running", "done"):
            return unavailable
        outcome = item.get("outcome")
        reason = item.get("closed", outcome)
        if reason not in reasons or outcome not in reasons:
            return unavailable
        start, deadline = item["start"], item["deadline"]
        if not all(type(t) in (float, int) and math.isfinite(t) for t in (start, deadline)):
            return unavailable
        return 0, dict(wait_id=wait_id, kind=kind, state=phase, reason=reason,
                       outcome=outcome, start=start, deadline=deadline)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RuntimeError):
        return unavailable


def command(args):
    if args.action == "report":
        return public_report(args.ticket)

    from types import SimpleNamespace
    from .backends.gemini_web import checked_review_dir, fingerprint
    from .contracts import resolve_contract_dir

    try:
        if args.action in ("hold", "release-hold") or (
            args.action == "status" and args.review_dir is None and args.ticket is None
        ):
            options = (args.repo, args.review_dir, args.ticket, args.expected_sha, args.contract_dir,
                       args.kind, args.request_id, args.since, args.until)
            require(all(value is None for value in options), "unexpected_queue_arguments")
            return 0, Queue(home()).control(args.action)
        if args.action == "browser":
            return browser_lease(Queue(home()), args.request_id, args.kind)
        if args.action == "metrics":
            bounds = [datetime.fromisoformat(v).timestamp() if v else None for v in (args.since, args.until)]
            return 0, metrics(home() / "review-queue.jsonl", *bounds)
        require(args.review_dir, "review_dir_required")
        root = Path(args.repo or ".").expanduser().resolve()
        path = str(checked_review_dir(root, Path(args.review_dir).expanduser().absolute()))
        queue = Queue(home())
        if args.action == "register":
            require(args.kind in (None, "quality-gate", "spec", "code"), "wrong_kind")
            require(args.expected_sha, "expected_sha_required")
            pin = fingerprint(
                SimpleNamespace(
                    repo_root=root,
                    expected_sha=args.expected_sha,
                    contract_dir=resolve_contract_dir(args.contract_dir),
                )
            )
            key = queue.register(path, pin["head"], kind=args.kind, pin=pin)
        else:
            key = args.ticket
            require(key, "ticket_required")
        if args.action == "gate":
            info = queue.gate(key, path)
        elif args.action == "cancel":
            info = queue.close(key, path)
        else:
            item = queue.status(key, path, include_hold=args.action == "status")
            info = queue.report(item)
            if args.action == "status":
                info["hold"] = item["hold"]
        return 0, dict(info, ticket=ticket_ref(key))
    except Stop as exc:
        return exc.code, dict(error=str(exc))
    except (OSError, ValueError, KeyError, TypeError):
        return 20, dict(error="queue_unavailable")
