"""Google review series, distinct from the retrying provider loop."""
import time
from datetime import datetime, timezone
import re
from .contracts import run_validate_review
import fcntl
import uuid
import shutil
from contextlib import contextmanager
from .backends import gemini_web as web
from .backends.gemini_web import Stop, digest, encode, write
import os
import tempfile
from pathlib import Path

from .backends.gemini_web import require, verified, strict, local
from .runner import prepare_prior_context, render_prior_obligations


def artifacts(cfg, row, latest=True):
    paths = [local(cfg.review_dir, p, 20) for p in row["outputs"]]
    result, meta, check = [strict(verified(p, h)) for p, h in zip(paths, row["hashes"], strict=True)]
    if latest:
        verified(cfg.review_dir / "latest.meta.json", row["hashes"][1])
    code = meta["validation_exit_code"]
    require(type(code) is int and code in (0, 10) and code == row["exit"]
            and meta["provider"] == "google" and meta["backend"] == "gemini-web"
            and meta["request_id"] == row["req"] and meta["output_path"] == str(paths[0])
            and meta["kind"] == check["kind"] == cfg.kind and check["valid"] is True
            and check["status"] == ("pass" if code == 0 else "fail")
            and result["reviewed_sha"] == meta["reviewed_sha"] == check["reviewed_sha"] == row["head"],
            "invalid_prior", 20)
    return result, meta


def prior(cfg, state, data):
    n = state["latest"]
    if n is None:
        require(not os.path.lexists(cfg.review_dir / "latest.meta.json"), "invalid_prior", 20)
        return dict(round=None, obligations=[], verified=False)
    row = state["rounds"][n-1]
    result, meta = artifacts(cfg, row)
    require(meta["round"] == n and row["phase"] == "committed", "invalid_prior", 20)
    if cfg.kind == "quality-gate":
        with tempfile.TemporaryDirectory(dir=cfg.review_dir) as tmp:
            ctx = prepare_prior_context(cfg, meta, True, data.source, data.fixed["tree"]["head"], Path(tmp))
            require(ctx.sha256 == row["hashes"][0], "invalid_prior", 20)
            return dict(round=n, verified=True, obligations=ctx.obligations, meta=ctx.meta_record(),
                        instructions=render_prior_obligations(ctx.obligations, ctx.details))
    obligations = [dict(obligation_id=f"r{n}-f{i}", kind="finding", value=f)
                   for i, f in enumerate(result["findings"]) if f["priority"] in (0, 1)]
    return dict(round=n, verified=True, obligations=obligations,
                meta=dict(source_path=meta["output_path"], sha256=row["hashes"][0],
                          obligation_ids=[o["obligation_id"] for o in obligations]))


def sync_dir(directory):
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def replace(path, raw):
    temp = path.with_name(".tmp-" + uuid.uuid4().hex)
    write(temp, raw)
    os.replace(temp, path)
    sync_dir(path.parent)


class Lane:
    def __init__(self, path):
        self.path = path
        marker = path / "series"
        self.state = None
        if os.path.lexists(marker):
            state_file = path / "state.json"
            require(marker.is_file() and state_file.is_file() and not marker.is_symlink()
                    and not state_file.is_symlink(), "ledger_missing", 20)
            state = strict(state_file.read_bytes())
            checksum = state.pop("checksum")
            require(checksum == digest(encode(state)) and marker.read_text() == state["uuid"],
                    "ledger_corrupt", 20)
            self.state = state
            self.check()
        else:
            require(all(p.name in ("lock", "review-response.md") for p in path.iterdir()),
                    "lane_not_empty", 20)

    def check(self):
        s = self.state
        rows = s["rounds"]
        pending, latest, count = None, None, 0
        for n, r in enumerate(rows, 1):
            require(r["n"] == n and r["req"] == request_id(s, n) and pending is None,
                    "ledger_corrupt", 20)
            if r["phase"] == "committed":
                latest, count = n, count + 1
            elif r["phase"] in ("reserved", "answered", "publishing"):
                pending = n
            else:
                require(r["phase"] in ("invalid", "abandoned", "not_sent"), "ledger_corrupt", 20)
        require((pending, latest, count) == (s["pending"], s["latest"], s["count"]), "ledger_corrupt", 20)

    def save(self):
        self.check()
        replace(self.path / "state.json", encode(dict(self.state, checksum=digest(encode(self.state)))))

    def initialize(self, identity):
        uid = uuid.uuid4().hex
        write(self.path / "series", uid.encode())
        sync_dir(self.path)
        self.state = dict(uuid=uid, identity=identity, rounds=[], pending=None, latest=None, count=0,
                          conversation=None, answered_sha=None)
        self.save()


@contextmanager
def locked(path):
    path.mkdir(parents=True, exist_ok=True)
    with os.fdopen(os.open(path / "lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Stop("lane_busy") from None
        yield Lane(path)


def request_id(state, n):
    return f"rr-{state['uuid']}-{state['identity']['kind']}-r{n}-google"


def position(state, resume):
    if resume is None:
        return None, 1
    last = state["conversation"]
    require(last and resume in ("latest", last["id"]) and last["turn"] < 3, "invalid_resume")
    return last["id"], last["turn"] + 1


def runtime(cfg):
    home = Path(os.environ.get("GEMINI_WEB_CLI_HOME", "~/.gemini-web-cli")).expanduser().resolve()
    if cfg.gemini_cmd is not None:
        exe = shutil.which(cfg.gemini_cmd)
        require(exe, "missing_gemini_cmd")
        cmd = [str(Path(exe).resolve())]
    else:
        node = shutil.which(os.environ.get("GEMINI_WEB_CLI_NODE", "node"))
        root = Path(os.getenv("GEMINI_WEB_CLI_REPO", "/Volumes/990p2t/workspace/tools/gemini-web-cli"))
        script = root.expanduser().resolve() / "src/main.ts"
        require(node and script.is_file(), "missing_gemini_cli")
        cmd = [str(Path(node).resolve()), str(script)]
    return dict(home=str(home), cmd=cmd)


def output_paths(cfg, n):
    out = cfg.output_path or cfg.review_dir / f"round-{n}.json"
    require(out.parent == cfg.review_dir and out.suffix == ".json" and out.stem.casefold() != "latest"
            and (not out.name.casefold().startswith("round-") or out.name == f"round-{n}.json"),
            "reserved_output")
    paths = [out, out.with_suffix(".meta.json"), out.with_suffix(".check.json")]
    for p in paths:
        local(cfg.repo_root, p)
        require(not os.path.lexists(p), "output_exists", 20)
    return list(map(str, paths))


def prepare(cfg, lane):
    state = lane.state
    require(not state or not state["pending"], "recover_required", 20)
    require(cfg.preview != (cfg.approve_input is not None), "preview_or_approval_required")
    previous = []
    if state:
        if state["latest"]:
            previous.append(state["rounds"][state["latest"]-1]["head"])
        if state["answered_sha"]:
            previous.append(state["answered_sha"])
    data = web.collect(cfg, previous)
    fixed = data.fixed
    identity = dict(kind=cfg.kind, repo=str(cfg.repo_root), lane=str(lane.path), branch=fixed["tree"]["branch"],
                    base=fixed["base"], campaign=data.source.sha256 if cfg.campaign_path else None,
                    campaign_id=data.source.obj.get("campaign_id") if cfg.campaign_path else None)
    if not state:
        require(cfg.preview and cfg.resume_target is None, "new_series_requires_preview")
        lane.initialize(identity)
        state = lane.state
    require(state["identity"] == identity, "different_series")
    require(all(r["phase"] != "abandoned" or r["target"] != fixed["target"] for r in state["rounds"]),
            "abandoned_target", 20)
    n = len(state["rounds"]) + 1
    conv, turn = position(state, cfg.resume_target)
    outputs = output_paths(cfg, n)
    if "output_path" in data.source.obj:
        require(data.source.obj["output_path"] == outputs[0], "binding_mismatch", 20)
    req = request_id(state, n)
    candidate = dict(n=n, req=req, conv=conv, turn=turn, outputs=outputs, prior=prior(cfg, state, data),
                     head=fixed["tree"]["head"], target=fixed["target"], previous=previous,
                     generation=digest(encode(state)), model="neon", resume=cfg.resume_target,
                     with_prior=cfg.with_prior, no_note=cfg.no_response_note, billing=cfg.billing,
                     provider_billing=cfg.provider_billing.get("google", "sub-only"), **runtime(cfg))
    if cfg.preview:
        return web.preview(cfg, data, candidate)
    manifest = web.approve(cfg, data, candidate, cfg.approve_input)
    directory = Path(manifest["prompt"]).parent
    snapshots = {}
    if cfg.campaign_path:
        snapshots["campaign.json"] = data.source.raw
    if state["latest"]:
        prev = state["rounds"][state["latest"]-1]
        snapshots["prior.json"] = verified(Path(prev["outputs"][0]), prev["hashes"][0])
    for name, raw in snapshots.items():
        write(directory / name, raw)
    sync_dir(directory)
    prompt = verified(Path(manifest["prompt"]), manifest["prompt_hash"]).decode()
    row = dict(candidate, started=time.time(), phase="reserved", sent="unknown", attempts=[], manifest=manifest,
               token=cfg.approve_input, snapshots={k: digest(v) for k, v in snapshots.items()},
               record=str(Path(candidate["home"]) / "requests" / digest(req.encode())[:16]),
               request_hash=web.request_hash(prompt, conv, turn))
    state["rounds"].append(row)
    state["pending"] = n
    lane.save()
    return row


def validate(cfg, row, answer):
    try:
        match = re.fullmatch(r"```json\r?\n(.*?)\r?\n```", answer.strip(), re.S)
        require(match, "invalid_answer", 20)
        obj = strict(match[1].encode())
        require(obj.keys() == {"result", "reads", "read_errors", "dispositions"}, "invalid_answer", 20)
        expected = []
        for item in row["manifest"]["files"]:
            lines = verified(Path(item["path"]), item["sha256"]).decode().split("\n")
            expected.append(dict(id=item["id"], first=lines[0], last=lines[-1]))
        require(obj["read_errors"] == [] and isinstance(obj["reads"], list)
                and len(expected) == len(obj["reads"]) and all(type(r["id"]) is int and r == e
                    for r, e in zip(obj["reads"], expected)), "read_incomplete", 20)
        result = obj["result"]
        check_dispositions(cfg.kind, row["prior"]["obligations"], obj)
        directory = Path(row["manifest"]["prompt"]).parent
        snapshots = {}
        for name, h in row["snapshots"].items():
            verified(directory / name, h)
            snapshots[name] = directory / name
        with tempfile.TemporaryDirectory(dir=cfg.review_dir) as tmp:
            path = Path(tmp) / "result.json"
            write(path, encode(result))
            code, _, raw = run_validate_review(cfg.contract_dir, cfg.kind, path, row["head"],
                snapshots.get("campaign.json"), snapshots.get("prior.json"), stdout_only=True)
        check = strict(raw.encode(), True)
        require(code in (0, 10) and check["valid"] is True and check["kind"] == cfg.kind
                and check["reviewed_sha"] == result["reviewed_sha"] == row["head"]
                and check["status"] == ("pass" if code == 0 else "fail"), "validation_failed", 20)
        return code, obj, check
    except (ValueError, TypeError, KeyError, OSError):
        raise Stop("invalid_answer") from None


def check_dispositions(kind, obligations, obj):
    ds = obj["dispositions"]
    if kind == "quality-gate":
        require(ds == [], "invalid_dispositions", 20)
        return
    findings = obj["result"]["findings"]
    used = set()
    unchanged = []
    require(isinstance(ds, list) and len(ds) == len(obligations), "invalid_dispositions", 20)
    for item, prior_item in zip(ds, obligations):
        require(isinstance(item, dict) and item.keys() == {"obligation_id", "kind", "status", "evidence", "current_index"}
                and item["obligation_id"] == prior_item["obligation_id"] and item["kind"] == "finding"
                and isinstance(item["evidence"], str) and item["evidence"].strip(), "invalid_dispositions", 20)
        i = item["current_index"]
        if item["status"] == "still_open":
            require(type(i) is int and 0 <= i < len(findings) and i not in used and findings[i]["priority"] in (0, 1),
                    "invalid_dispositions", 20)
            used.add(i)
            if findings[i] == prior_item["value"]:
                unchanged.append(findings[i])
        else:
            require(i is None and item["status"] in ("closed", "disproved", "superseded"), "invalid_dispositions", 20)
    old = [o["value"] for o in obligations]
    for f in old:
        require(unchanged.count(f) == min(old.count(f), findings.count(f)), "unchanged_blocker", 20)


def directory(row):
    return Path(row["manifest"]["prompt"]).parent


def summary(cfg, lane, row):
    if row["phase"] == "committed":
        _, meta = artifacts(cfg, row)
        return row["exit"], dict(meta, ok=row["exit"] == 0, validated=True, exit_code=row["exit"],
                                 meta_path=row["outputs"][1], check_path=row["outputs"][2],
                                 recoverable=False, validated_count=lane.state["count"])
    return 20, dict(ok=False, validated=False, exit_code=20, request_id=row["req"], sent=row["sent"],
                    phase=row["phase"], error=row.get("rejected") or row.get("reason", "recover_required"),
                    recoverable=lane.state["pending"] is not None, state=str(lane.path / "state.json"),
                    failed_run=row.get("failed_run"), validated_count=lane.state["count"])


def failed(cfg, lane, row, reason, terminal=None):
    row["reason"] = reason
    if terminal:
        row["phase"] = terminal
        lane.state["pending"] = None
    root = local(cfg.repo_root, lane.path / "failed-runs", 20)
    root.mkdir(exist_ok=True)
    row["failed_run"] = str(root / f"{row['req']}-{uuid.uuid4().hex}.json")
    lane.save()
    rc, info = summary(cfg, lane, row)
    write(Path(row["failed_run"]), encode(dict(info, attempts=row["attempts"], **row["manifest"]["fixed"]["bindings"])))
    return rc, info


def observe(lane, row, op):
    try:
        obs = web.invoke(row, op)
    except Stop as exc:
        row["attempts"].append(dict(op=op, error=str(exc)))
        lane.save()
        raise
    body = obs.pop("answer")
    row["attempts"].append(dict(op=op, **obs))
    for key in ("baseline", "mentions", "confirmed"):
        if obs.get(key) is not None:
            row[key] = obs[key]
    if obs["sent"] == "sent" or (op == "run" and obs["sent"] == "not_sent" and not obs.get("replayed")
                                  and obs["code"] in (3, 4, 5, 6, 7, 8, 10, 13)):
        row["sent"] = obs["sent"]
    if body and op != "status":
        row.update(phase="answered", answer=body, answer_hash=digest(body.encode()))
        lane.state["conversation"] = dict(id=row["confirmed"], turn=row["turn"])
        lane.state["answered_sha"] = row["head"]
    lane.save()
    return obs


def metadata(cfg, row, code, proof, proof_hash):
    fixed = row["manifest"]["fixed"]
    return dict(round=row["n"], kind=cfg.kind, provider="google", backend="gemini-web",
                billing_tier="subscription", model="neon", effort=None, usage="unavailable", observed=None,
                fallback=False, fallback_reason=None, attempts=row["attempts"], resumed=bool(row["conv"]),
                session_id=row["confirmed"], resume_requested=row["resume"], home_dir=row["home"],
                reviewed_sha=row["head"], **fixed["bindings"], response_note=fixed["response_note"],
                output_path=row["outputs"][0], duration_sec=round(time.time()-row["started"], 2),
                timestamp=datetime.now(timezone.utc).isoformat(timespec="seconds"), validation_exit_code=code,
                prior_obligations=row["prior"].get("meta"), request_id=row["req"], sent=row["sent"],
                turn=row["turn"], request_hash=row["request_hash"], evidence_path=str(proof), evidence_sha256=proof_hash)


def publish(cfg, lane, row):
    code, obj, check = validate(cfg, row, row["answer"])
    guard(cfg, lane, row)
    latest = lane.path / "latest.meta.json"
    if row["phase"] == "answered":
        stage = directory(row) / uuid.uuid4().hex
        stage.mkdir()
        proof = stage / "evidence.json"
        raw = encode({k: v for k, v in obj.items() if k != "result"})
        write(proof, raw)
        meta = metadata(cfg, row, code, proof, digest(raw))
        hashes = []
        for i, value in enumerate([obj["result"], meta, check]):
            write(stage / str(i), encode(value))
            hashes.append(digest(encode(value)))
        sync_dir(stage)
        previous = lane.state["latest"]
        old = lane.state["rounds"][previous-1]["hashes"][1] if previous else None
        row.update(phase="publishing", stage=str(stage), hashes=hashes, old_latest=old, exit=code)
        lane.save()
    stage = local(cfg.repo_root, row["stage"], 20)
    sources = [stage / str(i) for i in range(3)]
    values = [strict(verified(p, h)) for p, h in zip(sources, row["hashes"], strict=True)]
    require(row["exit"] == code and obj["result"] == values[0] and check == values[2], "publish_changed", 20)
    verified(stage / "evidence.json", values[1]["evidence_sha256"])
    outputs = list(map(Path, row["outputs"]))
    if os.path.lexists(latest):
        require(not latest.is_symlink() and latest.is_file(), "latest_collision", 20)
        current = digest(latest.read_bytes())
    else:
        current = None
    require(current in (row["old_latest"], row["hashes"][1]), "latest_collision", 20)
    for src, out in zip(sources, outputs):
        if os.path.lexists(out):
            require(not out.is_symlink() and out.samefile(src), "output_collision", 20)
        else:
            require(current == row["old_latest"], "publish_changed", 20)
            os.link(src, out)
    sync_dir(lane.path)
    if current != row["hashes"][1]:
        if current is not None:
            verified(latest, current)
        else:
            require(not os.path.lexists(latest), "latest_collision", 20)
        replace(latest, verified(sources[1], row["hashes"][1]))
    artifacts(cfg, row)
    row["phase"] = "committed"
    lane.state.update(latest=row["n"], pending=None, count=lane.state["count"]+1)
    lane.save()
    return summary(cfg, lane, row)


def guard(cfg, lane, row):
    m = row["manifest"]
    fixed = m["fixed"]
    try:
        require(web.fingerprint(cfg) == fixed["tree"], "worktree_changed", 20)
        verified(local(cfg.repo_root, directory(row) / "manifest.json"), row["token"])
        verified(local(cfg.repo_root, m["prompt"]), m["prompt_hash"])
        for item in m["files"]:
            verified(local(cfg.repo_root, item["path"]), item["sha256"])
        for name, h in row["snapshots"].items():
            verified(directory(row) / name, h)
        for path, h in fixed["contracts"].items():
            verified(Path(path), h)
        source = fixed["bindings"]["spec_binding_source"]
        verified(local(cfg.repo_root, source["path"]), source["sha256"])
        patches = {r[2] for r in fixed["ranges"]}
        for path, h in fixed["sources"].items():
            if path not in patches:
                verified(local(cfg.repo_root, path), h)
        if not fixed["response_note"] and not row["no_note"]:
            require(not os.path.lexists(lane.path / "review-response.md"))
        if row["prior"]["round"]:
            artifacts(cfg, lane.state["rounds"][row["prior"]["round"]-1], latest=row["phase"] != "publishing")
    except (Stop, OSError, ValueError, KeyError, TypeError) as exc:
        reason = "worktree_digest_unavailable" if str(exc) == "worktree_digest_unavailable" else "worktree_changed"
        if not row.get("rejected") or reason == "worktree_changed":
            row["rejected"] = reason
        lane.save()
        raise Stop(row["rejected"]) from None
    if row.get("rejected") and row["phase"] != "reserved":
        raise Stop(row["rejected"])


def communicate(cfg, lane, row, op):
    try:
        return observe(lane, row, op)
    finally:
        guard(cfg, lane, row)


def recover(cfg, lane, row, abandon, reason):
    before = row.get("recovery_status")
    if abandon is not None:
        require(before and abandon == row["req"] and reason and reason.strip(), "abandon_not_allowed", 20)
    status = communicate(cfg, lane, row, "status")
    row.pop("recovery_status", None)
    lane.save()
    if status["reason"] == "REQUEST_IN_PROGRESS":
        raise Stop("in_progress")
    if abandon is not None:
        require(status == before and status["code"] != 0 and not status.get("answer_ref"),
                "status_changed", 20)
        row["abandon_reason"] = reason
        row["blocked_conversation"] = lane.state["conversation"]
        lane.state["conversation"] = None
        return failed(cfg, lane, row, "abandoned", "abandoned")
    obs = status
    if (status["sent"] in ("sent", "unknown") and status["code"] not in (2, 11)
            and status["reason"] != "REQUEST_CONFLICT"):
        obs = communicate(cfg, lane, row, "recover")
        if row["phase"] == "answered":
            return None
    if obs["reason"] != "REQUEST_IN_PROGRESS" and status["code"] and not status.get("answer_ref"):
        row["recovery_status"] = status
    return failed(cfg, lane, row, obs["reason"] or "recover_required")


def advance(cfg, lane, start=False, abandon=None, reason=None):
    require(lane.state and lane.state["rounds"], "no_reservation")
    row = lane.state["rounds"][-1]
    if abandon is not None:
        require(row["phase"] == "reserved" and row["req"] == abandon, "abandon_not_allowed", 20)
    if not lane.state["pending"]:
        return summary(cfg, lane, row)
    try:
        guard(cfg, lane, row)
        if row["phase"] == "reserved" and not start:
            result = recover(cfg, lane, row, abandon, reason)
            if result:
                return result
        if start:
            require(row["phase"] == "reserved" and not row["attempts"] and not row.get("rejected"),
                    "recover_required", 20)
            obs = communicate(cfg, lane, row, "run")
            if row["sent"] == "not_sent":
                return failed(cfg, lane, row, obs["reason"], "not_sent")
        if row["phase"] == "reserved":
            return failed(cfg, lane, row, obs["reason"] or "recover_required")
        return publish(cfg, lane, row)
    except (Stop, OSError) as exc:
        reason = str(exc) if isinstance(exc, Stop) else "publication_failed"
        terminal = "invalid" if row["phase"] == "answered" else None
        return failed(cfg, lane, row, reason, terminal)
