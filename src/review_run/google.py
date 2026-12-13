"""Google review series, distinct from the retrying provider loop."""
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
    row = dict(candidate, phase="reserved", sent="unknown", attempts=[], manifest=manifest,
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
