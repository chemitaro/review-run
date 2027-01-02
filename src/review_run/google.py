"""Google review series, distinct from the retrying provider loop."""

import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from . import review_queue, snapshot
from .backends import gemini_web as web
from .backends.gemini_web import (
    Stop,
    digest,
    encode,
    local,
    require,
    strict,
    verified,
    write,
)
from .contracts import PriorObligationsError, run_validate_review, schema_path_for
from .runner import prepare_prior_context, render_prior_obligations
from .spec_loader import BindingError, InputError


def artifacts(cfg, row, latest=True):
    paths = [local(cfg.review_dir, p, 20) for p in row["outputs"]]
    result, meta, check = [strict(verified(p, h)) for p, h in zip(paths, row["hashes"], strict=True)]
    if latest:
        verified(cfg.review_dir / "latest.meta.json", row["hashes"][1])
    code = meta["validation_exit_code"]
    require(
        type(code) is int
        and code in (0, 10)
        and code == row["exit"]
        and meta["provider"] == "google"
        and meta["backend"] == "gemini-web"
        and meta["request_id"] == row["req"]
        and meta["output_path"] == str(paths[0])
        and meta["kind"] == check["kind"] == cfg.kind
        and check["valid"] is True
        and check["status"] == ("pass" if code == 0 else "fail")
        and result["reviewed_sha"] == meta["reviewed_sha"] == check["reviewed_sha"] == row["head"],
        "invalid_prior",
        20,
    )
    return result, meta


def prior(cfg, state, data):
    n = state["latest"]
    if n is None:
        require(not os.path.lexists(cfg.review_dir / "latest.meta.json"), "invalid_prior", 20)
        return dict(round=None, obligations=[], verified=False)
    row = state["rounds"][n - 1]
    result, meta = artifacts(cfg, row)
    require(meta["round"] == n and row["phase"] == "committed", "invalid_prior", 20)
    if cfg.kind == "quality-gate":
        with tempfile.TemporaryDirectory(dir=cfg.review_dir) as tmp:
            ctx = prepare_prior_context(cfg, meta, True, validation_campaign(data), data.fixed["tree"]["head"], Path(tmp))
            require(ctx.sha256 == row["hashes"][0], "invalid_prior", 20)
            return dict(
                round=n,
                verified=True,
                obligations=ctx.obligations,
                meta=ctx.meta_record(),
                instructions=render_prior_obligations(ctx.obligations, ctx.details),
            )
    obligations = [
        dict(obligation_id=f"r{n}-f{i}", kind="finding", value=f)
        for i, f in enumerate(result["findings"])
        if f["priority"] in (0, 1)
    ]
    return dict(
        round=n,
        verified=True,
        obligations=obligations,
        meta=dict(
            source_path=meta["output_path"],
            sha256=row["hashes"][0],
            obligation_ids=[o["obligation_id"] for o in obligations],
        ),
    )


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


class Series:
    def __init__(self, path):
        self.path = path
        marker = path / "snapshot-series"
        self.state = None
        if os.path.lexists(marker):
            state_file = path / "state.json"
            require(
                marker.is_file()
                and state_file.is_file()
                and not marker.is_symlink()
                and not state_file.is_symlink(),
                "ledger_missing",
                20,
            )
            state = strict(state_file.read_bytes())
            checksum = state.pop("checksum")
            require(
                checksum == digest(encode(state)) and marker.read_text() == state["uuid"], "ledger_corrupt", 20
            )
            self.state = state
            self.check()
        else:
            require(
                all(p.name in ("lock", "review-response.md") for p in path.iterdir()), "review_dir_not_empty", 20
            )

    def check(self):
        s = self.state
        require(type(s.get("snapshot_version")) is int and s["snapshot_version"] == 1, "legacy_series", 20)
        rows = s["rounds"]
        pending, latest, count = None, None, 0
        for n, r in enumerate(rows, 1):
            require(r["n"] == n and r["req"] == request_id(s, n) and pending is None, "ledger_corrupt", 20)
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

    def initialize(self, identity, uid):
        write(self.path / "snapshot-series", uid.encode())
        sync_dir(self.path)
        self.state = dict(
            snapshot_version=1,
            uuid=uid,
            identity=identity,
            rounds=[],
            pending=None,
            latest=None,
            count=0,
            conversation=None,
            answered_sha=None,
        )
        self.save()


@contextmanager
def locked(path):
    require(not os.path.lexists(path / "series"), "legacy_series", 20)
    path.mkdir(parents=True, exist_ok=True)
    with os.fdopen(os.open(path / "lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Stop("series_busy") from None
        yield Series(path)


def request_id(state, n):
    return f"rr-{state['uuid']}-{state['identity']['kind']}-r{n}-google"


def requests(row):
    """Every request ID of the round. A split review has one more for each later question."""
    later = row.get("manifest", {}).get("followups", [])
    return [row["req"], *(f"{row['req']}-part{n}" for n in range(2, len(later) + 2))]


def repair_id(row):
    return f"{row['req']}-repair"


def owns(row, request):
    """A crash can leave the lease at the format repair before the ledger knows of it."""
    return request in (*requests(row), repair_id(row))


def current(row):
    """The round as its request in flight sees it. Only a split review or a format repair moves past the first."""
    part = row.get("part")
    if not part:
        return row
    return dict(row, **part, manifest=dict(row["manifest"], prompt=part["prompt"], prompt_hash=part["prompt_hash"]))


def progress(row):
    """Return the number of the request in flight and the total."""
    return len(row.get("parts", [])) + 1, len(requests(row))


def unfinished(row):
    number, total = progress(row)
    return number < total


def position(state, resume):
    if resume is None:
        return None, 1
    last = state["conversation"]
    require(last and resume in ("latest", last["id"]) and last["turn"] < web.MAX_TURNS, "invalid_resume")
    return last["id"], last["turn"] + 1


def runtime(cfg):
    home = Path(os.environ.get("GEMINI_WEB_CLI_HOME") or "~/.gemini-web-cli").expanduser().resolve()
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
        try:
            version = subprocess.run(
                [cmd[0], "--version"], capture_output=True, timeout=10, env={"PATH": os.environ.get("PATH", "")}
            )
        except (OSError, subprocess.SubprocessError):
            raise Stop("node_24_required", 64) from None
        match = re.match(rb"v([0-9]+)\.", version.stdout)
        require(version.returncode == 0 and match and int(match[1]) >= 24, "node_24_required")
    return dict(home=str(home), cmd=cmd)


def output_paths(cfg, n):
    out = cfg.output_path or cfg.review_dir / f"round-{n}.json"
    require(
        out.parent == cfg.review_dir
        and out.suffix == ".json"
        and out.stem.casefold() not in {"latest", "latest.meta", "state"}
        and (not out.name.casefold().startswith("round-") or out.name == f"round-{n}.json"),
        "reserved_output",
    )
    paths = [out, out.with_suffix(".meta.json"), out.with_suffix(".check.json")]
    for p in paths:
        local(cfg.repo_root, p)
        require(not os.path.lexists(p), "output_exists", 20)
    return list(map(str, paths))


def canonical_evidence(row, *, save=False, discard=False):
    manifest = row["manifest"]
    require(digest(encode(manifest)) == row["token"], "invalid_prior", 20)
    docs = manifest["fixed"]["bindings"]["spec_bindings"]
    bodies = {}
    copies = web.source_copies(manifest["files"])
    for i, doc in enumerate(docs):
        if "canonical_head" not in doc:
            continue
        name = f"canonical-{i}.txt"
        with snapshot.folder(directory(row).parent, mode=0o700) as fd:
            if save:
                body = "".join("\n".join(web.copy_lines(entry)[1:-1]) for entry in copies[i]).encode()
                snapshot.put(fd, name, body)
                os.fsync(fd)
            if discard and name not in os.listdir(fd):
                continue
            body = snapshot.get(fd, name)
            require(copies[i][0]["source"] == doc["real_path"] and digest(body) == doc["sha256"], "invalid_prior", 20)
            if discard:
                os.unlink(name, dir_fd=fd)
                os.fsync(fd)
            else:
                bodies[doc["real_path"]] = body
    return bodies


def compare_canonical(cfg, state, data):
    """Compare only approved documents, never the entire shared catalog history."""
    latest = state["latest"]
    answered = next((r["n"] for r in reversed(state["rounds"]) if r.get("answer_hash")), None)
    current = {k: v for k, v in data.files.items() if Path(k).is_absolute()}
    for n in dict.fromkeys((latest, answered)):
        if not n:
            continue
        row = state["rounds"][n - 1]
        manifest = row["manifest"]
        bindings = manifest["fixed"]["bindings"]["spec_bindings"]
        if not current and not any("canonical_head" in b for b in bindings):
            continue
        catalog = web.Canonical.registered(cfg.repo_root)
        old = canonical_evidence(row)
        for name in old:
            catalog.document(name)
        changes = []
        for name in sorted(old.keys() | current.keys()):
            if old.get(name) != current.get(name):
                changes.append(
                    dict(
                        path=name,
                        before=old[name].decode() if name in old else None,
                        after=current[name].decode() if name in current else None,
                    )
                )
        if changes:
            label = f"canonical-round-{n}.json"
            require(label not in data.files, "ambiguous_patch", 20)
            raw = encode(dict(previous_round=n, changes=changes))
            if len(raw.decode()) > web.COPY_CHARS:
                # One JSON line cannot be split. List the document lines on separate lines.
                for change in changes:
                    for key in ("before", "after"):
                        if change[key] is not None:
                            change[key] = re.findall(r"[^\n]*\n|[^\n]+", change[key])
                raw = json.dumps(dict(previous_round=n, changes=changes), ensure_ascii=False, indent=0).encode()
            data.files[label] = raw
            data.fixed.setdefault("canonical_comparisons", {})[label] = dict(
                head=catalog.head, sha256=digest(raw)
            )


def prepare(cfg, series, ticket=None):
    if not cfg.preview:
        return prepare_input(cfg, series, ticket)
    uid = series.state["uuid"] if series.state else uuid.uuid4().hex
    with snapshot.allocation(cfg, uid) as (owner, summary):
        result = prepare_input(cfg, series, ticket, owner)
        summary.update(token=result["sha256"], bytes=result["bytes"])
        return result


def load_snapshot(cfg, state):
    token = cfg.approve_input
    with snapshot.allocations(review_queue.home()) as entries:
        matches = [e for e in entries.values() if e.get("token") == token]
    require(len(matches) == 1, "stale_preview", 20)
    entry = matches[0]
    require(entry["series"] == state["uuid"] and entry["review_dir"] == str(cfg.review_dir)
            and entry["repo"] == str(cfg.repo_root) and entry["state"] == "sealed"
            and time.time() < entry["created"] + 86400, "stale_preview", 20)
    parent = cfg.review_dir / "previews" / entry["id"]
    manifest = snapshot.verify(parent, token)
    require(web.readable(manifest), "stale_preview", 20)
    with snapshot.folder(parent, mode=0o700) as fd:
        index = strict(snapshot.get(fd, "index.json"))
    # A previously sealed preview may still be bound to the old, private key.
    bound = manifest["candidate"]["ticket"]
    require(bound in (cfg.queue_ticket, review_queue.ticket_ref(cfg.queue_ticket))
            and index == dict(token=token, generation=digest(encode(state)), ticket=bound)
            and manifest["series"] == state["uuid"], "stale_preview", 20)
    fixed = manifest["fixed"]
    require(cfg.kind == fixed["kind"] and cfg.expected_sha in (None, fixed["tree"]["head"]),
            "binding_mismatch", 20)
    check_controls(cfg, fixed, cfg.no_response_note)
    check_comparisons(cfg, state, fixed)
    binding = fixed["bindings"]["spec_binding_source"]
    require(str(cfg.campaign_path or cfg.packet_path) == binding["path"], "binding_mismatch", 20)
    source = web.load_control(Path(binding["path"]), binding["type"])
    require(source.sha256 == binding["sha256"], "control_changed", 20)
    return web.Inputs(source, fixed, {}, ""), manifest


def validation_campaign(data):
    changes = data.fixed.get("authority_map", {})
    if not changes:
        return data.source
    obj = data.source.obj.copy()
    obj["authority_paths"] = [changes.get(a["path"], a) if isinstance(a, dict) else a
                              for a in obj["authority_paths"]]
    raw = encode(obj)
    return web.LoadedInput("campaign", data.source.path, raw, raw.decode(), obj, digest(raw))


def prepare_input(cfg, series, ticket, owner=None, *, inspect_only=False):
    state = series.state
    require(not state or not state["pending"], "recover_required", 20)
    require(cfg.preview != (cfg.approve_input is not None), "preview_or_approval_required")
    previous = []
    if state:
        if state["latest"]:
            previous.append(state["rounds"][state["latest"] - 1]["head"])
        if state["answered_sha"]:
            previous.append(state["answered_sha"])
    if cfg.preview:
        data = web.collect(cfg, previous)
        if state and cfg.kind != "quality-gate":
            compare_canonical(cfg, state, data)
        if cfg.campaign_path:
            data.fixed["authority_map"] = {
                item["path"]: str(Path(item["real_path"]).relative_to(cfg.repo_root))
                for item in data.fixed["bindings"]["spec_bindings"]
                if "canonical_head" not in item and Path(item["path"]).is_absolute()
            }
    else:
        require(state, "stale_preview", 20)
        data, manifest = load_snapshot(cfg, state)
    fixed = data.fixed
    identity = dict(
        kind=cfg.kind,
        repo=str(cfg.repo_root),
        review_dir=str(series.path),
        branch=fixed["tree"]["branch"],
        base=fixed["base"],
        campaign=data.source.sha256 if cfg.campaign_path else None,
        campaign_id=data.source.obj.get("campaign_id") if cfg.campaign_path else None,
    )
    if not state:
        require(cfg.preview and cfg.resume_target is None, "new_series_requires_preview")
        series.initialize(identity, owner["series"])
        state = series.state
    require(state["identity"] == identity, "different_series")
    require(
        all(r["phase"] != "abandoned" or r["target"] != fixed["target"] for r in state["rounds"]),
        "abandoned_target",
        20,
    )
    n = len(state["rounds"]) + 1
    conv, turn = position(state, cfg.resume_target)
    outputs = output_paths(cfg, n)
    if "output_path" in data.source.obj:
        require(data.source.obj["output_path"] == outputs[0], "binding_mismatch", 20)
    req = request_id(state, n)
    candidate = dict(
        n=n,
        req=req,
        conv=conv,
        turn=turn,
        outputs=outputs,
        prior=prior(cfg, state, data),
        head=fixed["tree"]["head"],
        target=fixed["target"],
        previous=previous,
        generation=digest(encode(state)),
        arguments=cfg.google_arguments,
        ticket=review_queue.ticket_ref(cfg.queue_ticket) if cfg.preview else manifest["candidate"]["ticket"],
        contract_dir=str(cfg.contract_dir),
        expected_sha=cfg.expected_sha,
        model="neon",
        resume=cfg.resume_target,
        with_prior=cfg.with_prior,
        no_note=cfg.no_response_note,
        billing=cfg.billing,
        provider_billing=cfg.provider_billing.get("google", "sub-only"),
        **runtime(cfg),
    )
    snapshots = {}
    if cfg.campaign_path:
        snapshots["campaign.json"] = validation_campaign(data).raw
    if state["latest"]:
        prev = state["rounds"][state["latest"] - 1]
        snapshots["prior.json"] = verified(Path(prev["outputs"][0]), prev["hashes"][0])
    if cfg.preview:
        result = web.preview(cfg, data, candidate, owner=owner, snapshots=snapshots)
        check_controls(cfg, fixed, cfg.no_response_note)
        check_comparisons(cfg, state, fixed)
        return result
    require(encode(manifest["candidate"]) == encode(candidate)
            and manifest["snapshots"] == {k: digest(v) for k, v in snapshots.items()},
            "stale_preview", 20)
    if inspect_only:
        return dict(head=candidate["head"], questions=len(manifest.get("followups", [])) + 1)
    prompt = verified(Path(manifest["prompt"]), manifest["prompt_hash"]).decode()
    row = dict(
        candidate,
        started=time.time(),
        phase="reserved",
        sent="unknown",
        attempts=[],
        manifest=manifest,
        token=cfg.approve_input,
        snapshots={k: digest(v) for k, v in snapshots.items()},
        record=str(Path(candidate["home"]) / "requests" / digest(req.encode())[:16]),
        request_hash=web.request_hash(prompt, conv, turn),
    )
    if ticket:
        row["queue_ticket"] = row["original_ticket"] = review_queue.ticket_ref(ticket)
    state["rounds"].append(row)
    state["pending"] = n
    series.save()
    canonical_evidence(row, save=True)
    return row


# No verdict depends on this score, so its absence alone must not discard a whole review.
OPTIONAL_SCORE = "overall_confidence_score"
MISSING_SCORE = dict(
    code="missing_overall_confidence_score",
    message="Gemini omitted overall_confidence_score. The result is published without it; everything else is valid.",
)


# A pass without findings loses nothing when its reason is null. Any other answer needs the reason.
NULL_REASON = "Gemini は合格・指摘0件の理由を null で返した。この文は review-run が補った。"
CORRECTED_REASON = dict(
    code="corrected_null_review_status_reason",
    message="Gemini returned null as the reason of a pass without findings. review-run filled in a fixed sentence.",
)
# The contract lets a reviewer report unread scope in free text. Such an answer needs its own reason.
UNVERIFIED = re.compile(
    r"未(?:確認|検証|実行|読|レビュー)|確認でき(?:ず|ない|ません|なかった)"
    r"|not (?:verified|reviewed|read|tested)|unverified|unreviewed|untested", re.I)


def null_pass_reason(kind, result):
    return (
        kind in ("spec", "code")
        and "review_status_reason" in result
        and result["review_status_reason"] is None
        and result.get("review_status") == "pass"
        and result.get("findings") == []
        and (kind == "spec" or result.get("overall_correctness") == "patch is correct")
        and not any(UNVERIFIED.search(str(result.get(key, "")))
                    for key in ("overall_explanation", "review_scope_summary"))
    )


# Only names that Gemini really used, as (wrong name, contract name): the location of a code finding, and a
# perspective of a quality gate.
MISNAMED = {
    "code": [("absolute_file_path", "repository_relative_path")],
    "quality-gate": [("perspective", "id"), ("name", "id")],
}


def correct_field_names(cfg, manifest, campaign, result):
    """Normalize unambiguous fields before validation; the contract check follows."""
    names = MISNAMED.get(cfg.kind)
    items = result.get("findings" if cfg.kind == "code" else "perspectives") if isinstance(result, dict) else None
    if not names or not isinstance(items, list):
        return []
    schema = strict(schema_path_for(cfg.contract_dir, cfg.kind).read_bytes())
    if cfg.kind == "code":
        node = schema.get("$defs", {}).get("code_location", {})
        fixed = manifest["fixed"]
        # Diffs and the response note are listed copies, but not places in the reviewed tree.
        other = {label for *_, label in fixed["ranges"]}
        if note := fixed["response_note"]:
            other.add(os.path.relpath(note["path"], cfg.repo_root))
        sources = {f["source"] for f in manifest["files"]} - other
    else:
        node = schema.get("properties", {}).get("perspectives", {}).get("items", {})
        active = strict(campaign.read_bytes())["active_perspectives"]
    corrected = []
    for i, item in enumerate(items):
        place = f"perspectives[{i}]"
        if cfg.kind == "code":
            place = f"findings[{i}].code_location"
            item = item.get("code_location") if isinstance(item, dict) else None
        if not isinstance(item, dict):
            continue
        if (cfg.kind == "quality-gate" and item.get("status") == "pass"
                and item.get("coverage") == "complete" and "coverage" not in node.get("properties", {})):
            item["status"] = item.pop("coverage")
            corrected.append({"field": place, "from": "coverage", "to": "status"})
        missing = set(node.get("required", [])) - item.keys()
        extra = item.keys() - node.get("properties", {}).keys()
        for wrong, right in names:
            if missing != {right} or extra != {wrong}:
                continue
            value = item[wrong]
            if isinstance(value, str) and (
                value in sources and not value.startswith("/") if cfg.kind == "code" else active[i:i + 1] == [value]
            ):
                item[right] = item.pop(wrong)
                corrected.append({"field": place, "from": wrong, "to": right})
    return corrected


def entries(result, name):
    value = result.get(name)
    return value if isinstance(value, list) else []


def correct_priorities(result):
    corrected = []
    for i, item in enumerate(entries(result, "findings")):
        value = item.get("priority") if isinstance(item, dict) else None
        if isinstance(value, str) and re.fullmatch(r"[Pp]?[0-3]", value.strip()):
            item["priority"] = int(value.strip()[-1])
            corrected.append({"field": f"findings[{i}].priority", "from": value, "to": item["priority"]})
    return corrected


def copied_example(kind, result):
    """Find values of the prompt's example that came back as if they were a real entry."""
    def walk(shown, value, place):
        if isinstance(shown, dict):
            for key, item in shown.items():
                yield from walk(item, value.get(key) if isinstance(value, dict) else None, f"{place}.{key}")
        elif isinstance(shown, str) and isinstance(value, str) and not re.fullmatch(r"P\d|complete", shown):
            # The path stays an example with any line number, and the title with any priority.
            if (web.EXAMPLE_PATH in shown and web.EXAMPLE_PATH in value
                    or re.sub(r"^\[P\d\] ", "", shown) == re.sub(r"^\[P\d\] ", "", value).strip()):
                yield dict(field=place, problem="example")

    return [error for name, shown in web.EXAMPLES[kind].items()
            for i, item in enumerate(entries(result, name)) for error in walk(shown, item, f"{name}[{i}]")]


def validation_diagnostic(contract_dir, kind, check):
    """Name the rejected fields and the kind of each error. Messages can quote the answer, so drop them."""
    known = set(strict(schema_path_for(contract_dir, kind).read_bytes()).get("properties", {}))
    kinds = (
        ("missing required property", "missing"), ("unexpected property", "unexpected"), ("expected ", "type"),
        ("not one of ", "value"), ("less than ", "range"), ("greater than ", "range"), ("shorter than ", "length"),
        ("longer than ", "length"), ("fewer than ", "length"), ("does not match ", "format"), ("not ", "value"),
    )
    errors = []
    messages = check.get("errors")
    for message in "; ".join(map(str, messages if isinstance(messages, list) else [])).split("; "):
        # Schema errors start with a path of contract names. Other rules start with a field name.
        if path := re.match(r"\$((?:\.\w+|\[\d+\])*): ", message):
            field, rest = path[1].lstrip("."), message[path.end():]
            problem = next((name for prefix, name in kinds if rest.startswith(prefix)), "invalid")
            if problem == "missing" and (name := re.search(r"'(\w+)'$", rest)):
                field = f"{field}.{name[1]}".lstrip(".")
        elif (path := re.match(r"(\w+)(?:\[\d+\])?(?:\.\w+)?(?= )", message)) and path[1] in known:
            field = path[0]
            problem = next((name for word, name in (("contradicts", "contradiction"), ("match", "mismatch"))
                            if word in message), "invalid")
        else:
            continue
        if (error := dict(field=field, problem=problem)) not in errors:
            errors.append(error)
    return dict(check="validation", source="result", errors=errors)


def parse_answer(answer):
    match = re.fullmatch(r"```json\r?\n(.*?)\r?\n```", answer.strip(), re.S)
    require(match, "invalid_answer", 20)
    return strict(match[1].encode())


def within_two_edits(a, b, remaining=2):
    """Try substitution, deletion and insertion at the first mismatch."""
    if abs(len(a) - len(b)) > remaining:
        return False
    if not remaining:
        return a == b
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            return (within_two_edits(a[i + 1:], b[i + 1:], remaining - 1)
                    or within_two_edits(a[i + 1:], b[i:], remaining - 1)
                    or within_two_edits(a[i:], b[i + 1:], remaining - 1))
    return True


def mark_problem(mark, right, marks):
    """Compare a returned mark with the right one. Only a typo still proves the reading."""
    if mark == right:
        return None
    if not isinstance(mark, str):
        return "unknown"
    if mark in marks:
        return "other_mark"
    if not within_two_edits(mark, right):
        return "unknown"
    return "ambiguous" if any(within_two_edits(mark, m) for m in marks if m != right) else "typo"


def read_diagnostic(expected, obj, marks):
    """Say which documents lack a proof and how, without any mark, text or free-form words."""
    def rows(value):
        return [r for r in value if isinstance(r, dict) and type(r.get("id")) is int] if isinstance(value, list) else []

    ids = [e["id"] for e in expected]
    reads = rows(obj["reads"])
    reported = {r["id"] for r in rows(obj["read_errors"])}
    given = [r["id"] for r in reads]
    # Compare the order only when every document appears once.
    order = given if sorted(given) == ids else ids
    items = []
    for e, at in zip(expected, order):
        found = [r for r in reads if r["id"] == e["id"]]
        item = {}
        if not found:
            item["missing"] = True
        elif len(found) > 1:
            item["duplicate"] = True
        for key in ("first", "last"):
            if found and (problem := mark_problem(found[0].get(key), e[key], marks)) not in (None, "typo"):
                item[key] = problem
        if at != e["id"]:
            item["order"] = True
        if e["id"] in reported:
            item["read_error"] = True
        if item:
            items.append(dict(id=e["id"], **item))
    extra = len([i for i in given if i not in ids])
    return dict(check="reads", source="copy", total=len(expected), mismatched=len(items), items=items,
                **({"unexpected": extra} if extra else {}))


def check_reads(files, obj, number=None):
    """Check the reading proof of all documents, or of one question. Return the accepted typos."""
    expected = []
    for item in files:
        lines = web.copy_lines(item)
        expected.append(dict(id=item["id"], first=lines[0], last=lines[-1]))
    # A typo must be clear among the marks of the whole review, not only of this question.
    marks = {e[key] for e in expected for key in ("first", "last")}
    if number is not None:
        expected = [e for e, item in zip(expected, files) if item["request"] == number]
    reads = obj["reads"]
    typos = []
    valid = obj["read_errors"] == [] and isinstance(reads, list) and len(expected) == len(reads)
    for r, e in zip(reads, expected) if valid else ():
        if not (isinstance(r, dict) and r.keys() == e.keys() and type(r["id"]) is int and r["id"] == e["id"]):
            valid = False
            break
        problems = {key: mark_problem(r[key], e[key], marks) for key in ("first", "last")}
        valid = valid and set(problems.values()) <= {None, "typo"}
        if wrong := [key for key, problem in problems.items() if problem]:
            typos.append(dict(id=e["id"], marks=wrong))
    if not valid:
        raise Stop("read_incomplete", 20, read_diagnostic(expected, obj, marks))
    return typos


def partial_reads(row):
    """Check the reading proof of a question that carries no verdict."""
    try:
        obj = parse_answer(row["answer"])
        check_reads(row["manifest"]["files"], obj, progress(row)[0])
        return obj["reads"]
    except (ValueError, TypeError, KeyError, OSError):
        raise Stop("invalid_answer") from None


# The user-visible verdict, the identity and the place of each entry. A repair may restate them, never decide them.
KEPT = {
    "review_status", "overall_correctness", "status", "coverage_complete", "severity", "priority", "title", "body",
    "id", "perspective", "obligation_id", "kind", "current_index", "location", "repository_relative_path",
    "section_or_line", "line_range", "start", "end",
}
DISPOSITION = dict(obligation_id=str, kind=str, status=str, evidence=str, current_index=(int, type(None)))


def loose_answer(answer):
    """Read an answer whose only possible fault is the code block around one JSON object."""
    try:
        return parse_answer(answer), []
    except (Stop, ValueError):
        start, end = answer.find("{"), answer.rfind("}")
        require(0 <= start < end, "invalid_answer", 20)
        return strict(answer[start:end + 1].encode()), [dict(field="answer", problem="block")]


def disposition_errors(items):
    if not isinstance(items, list):
        return [dict(field="dispositions", problem="missing" if items is None else "type")]
    errors = []
    for i, item in enumerate(items):
        place = f"dispositions[{i}]"
        if not isinstance(item, dict):
            errors.append(dict(field=place, problem="type"))
            continue
        errors += [dict(field=f"{place}.{k}", problem="missing") for k in DISPOSITION if k not in item]
        errors += [dict(field=f"{place}.{k}", problem="type") for k, t in DISPOSITION.items()
                   if k in item and (not isinstance(item[k], t) or isinstance(item[k], bool))]
        if item.keys() - DISPOSITION:
            errors.append(dict(field=place, problem="unexpected"))
    return errors


def declares_gap(kind, result):
    """Whether the reviewer reports unread scope or contradicts itself. No repair of the format may hide that."""
    if kind == "quality-gate":
        return bool(result.get("unreviewed_areas") or result.get("unresolved_items")
                    or result.get("coverage_complete") is False
                    or any(isinstance(p, dict) and p.get("status") == "incomplete"
                           for p in entries(result, "perspectives")))
    for finding in entries(result, "findings"):
        if isinstance(finding, dict) and (label := re.match(r"\[P(\d)\]", str(finding.get("title")))):
            if type(finding.get("priority")) is int and str(finding["priority"]) != label[1]:
                return True
    return any(UNVERIFIED.search(str(result.get(key, ""))) for key in ("overall_explanation", "review_scope_summary"))


def format_errors(cfg, row):
    """Return what to repair, when the form is the only fault of a fully read answer. Otherwise return nothing."""
    try:
        obj, errors = loose_answer(row["answer"])
        result = obj.get("result")
        if not isinstance(result, dict) or not {"reads", "read_errors"} <= obj.keys():
            return []
        if result.get("reviewed_sha", row["head"]) != row["head"] or declares_gap(cfg.kind, result) \
                or copied_example(cfg.kind, result):
            return []
        if obj.keys() - {"result", "reads", "read_errors", "dispositions"}:
            errors.append(dict(field="answer", problem="unexpected"))
        wrong = disposition_errors(obj.get("dispositions"))
        if wrong:
            errors += wrong
            # Stand-ins let the other checks run. They are never published.
            obj["dispositions"] = [] if cfg.kind == "quality-gate" else [
                dict(obligation_id=o["obligation_id"], kind=o["kind"], status="closed", evidence="-", current_index=None)
                for o in row["prior"]["obligations"]]
        probe = {key: obj[key] for key in ("result", "reads", "read_errors", "dispositions")}
        try:
            validate(cfg, row, f"```json\n{encode(probe).decode()}\n```")
        except Stop as exc:
            if not getattr(exc, "form", False):
                return []
            errors += exc.diagnostic["errors"]
        return errors
    except (Stop, ValueError, TypeError, KeyError, AttributeError, OSError):
        return []


def alike(old, new, root):
    """Whether a value only changed its form: its type, line breaks, title label or absolute path."""
    if old is None or isinstance(old, (dict, list)) or isinstance(new, (dict, list)):
        return False
    a, b = (" ".join(str(v).split()) for v in (old, new))
    return (a == b or a == f"{root}/{b}" or a == f"./{b}" or re.fullmatch(r"P[0-3]", a) and a[1:] == b
            or re.fullmatch(r"P[0-3]", b) and b[1:] == a or bool(re.match(r"\[P\d\] ", b)) and a == b[5:])


def changed_places(old, new, root, place=""):
    """List the places where a repaired answer says something else than the original."""
    if isinstance(old, dict) and isinstance(new, dict):
        dropped = {key: value for key, value in old.items() if key not in new}
        for key, value in dropped.items():
            if key == OPTIONAL_SCORE or value and UNVERIFIED.search(f"{key} {value}".replace("_", " ")):
                yield place
        for key, value in new.items():
            where = f"{place}.{key}".lstrip(".")
            if key in old:
                # An empty text carried nothing, so its replacement changes nothing.
                if not (key not in KEPT and old[key] in (None, "") and isinstance(value, str)):
                    yield from changed_places(old[key], value, root, where)
            elif key in KEPT and dropped and not any(v == value or alike(v, value, root) for v in dropped.values()):
                yield where
    elif isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        for i, pair in enumerate(zip(old, new)):
            yield from changed_places(*pair, root, f"{place}[{i}]")
    elif encode([old]) != encode([new]) and not alike(old, new, root):
        yield place


def validate(cfg, row, answer):
    try:
        obj = parse_answer(answer)
        asked = row.get("repair")
        if asked:
            # The proof of reading comes from the original answer. The repair reads nothing again.
            old, _ = loose_answer(asked["answer"])
            require({"result", "dispositions"} <= obj.keys() and obj.get("read_errors", []) == [], "invalid_answer", 20)
            require(obj.keys() <= {"result", "reads", "read_errors", "dispositions"}, "invalid_answer", 20)
            obj.update(reads=old["reads"], read_errors=old["read_errors"])
        require(obj.keys() == {"result", "reads", "read_errors", "dispositions"}, "invalid_answer", 20)
        require(not unfinished(row), "split_interrupted", 20)
        if row.get("parts"):
            require(isinstance(obj["reads"], list), "read_incomplete", 20)
            obj["reads"] = [r for part in row["parts"] for r in part["reads"]] + obj["reads"]
        typos = check_reads(row["manifest"]["files"], obj)
        result = obj["result"]
        directory = Path(row["manifest"]["prompt"]).parent
        snapshots = {}
        for name, h in row["snapshots"].items():
            verified(directory / name, h)
            snapshots[name] = directory / name
        # The dispositions compare findings with earlier ones, so the names come first.
        renamed = correct_field_names(cfg, row["manifest"], snapshots.get("campaign.json"), result)
        priorities = correct_priorities(result)
        if asked:
            correct_priorities(old["result"])
            original = correct_field_names(cfg, row["manifest"], snapshots.get("campaign.json"), old["result"])
            renamed.extend(change for change in original if change not in renamed)
            places = list(dict.fromkeys(changed_places(
                {k: old[k] for k in ("result", "dispositions") if old.get(k) is not None},
                {k: obj[k] for k in ("result", "dispositions")}, cfg.repo_root)))
            if places:
                raise Stop("repair_changed", 20, dict(
                    check="repair", source="result", errors=[dict(field=p, problem="changed") for p in places]))
        corrected_kind = check_dispositions(cfg.kind, row["prior"]["obligations"], obj)
        with tempfile.TemporaryDirectory(dir=cfg.review_dir) as tmp:
            path = Path(tmp) / "result.json"
            null_reason = null_pass_reason(cfg.kind, result)
            if null_reason:
                result["review_status_reason"] = NULL_REASON
            missing_score = cfg.kind in ("spec", "code") and OPTIONAL_SCORE not in result
            # The contract requires the score. The stand-in reaches only this temporary file, never the outputs.
            write(path, encode(dict(result, **{OPTIONAL_SCORE: 0}) if missing_score else result))
            code, _, raw = run_validate_review(
                cfg.contract_dir,
                cfg.kind,
                path,
                row["head"],
                snapshots.get("campaign.json"),
                snapshots.get("prior.json"),
                stdout_only=True,
            )
        check = strict(raw.encode(), True)
        if not (
            code in (0, 10)
            and check["valid"] is True
            and check["kind"] == cfg.kind
            and check["reviewed_sha"] == result["reviewed_sha"] == row["head"]
            and check["status"] == ("pass" if code == 0 else "fail")
        ):
            error = Stop("validation_failed", 20, validation_diagnostic(cfg.contract_dir, cfg.kind, check))
            messages = "; ".join(map(str, check.get("errors") or [])).split("; ")
            error.form = all(m.startswith("$") for m in messages) and bool(error.diagnostic["errors"]) and {
                e["problem"] for e in error.diagnostic["errors"]} <= {"missing", "unexpected", "type", "format"}
            raise error
        if copied := copied_example(cfg.kind, result):
            raise Stop("validation_failed", 20, dict(check="validation", source="result", errors=copied))
        if missing_score:
            check["warnings"] = [MISSING_SCORE]
        if typos:
            check.setdefault("warnings", []).append(dict(
                code="accepted_read_mark_typo",
                message="Gemini miscopied up to two characters of a reading mark. Each mark still identifies its document.",
                items=typos,
            ))
        if null_reason:
            check.setdefault("warnings", []).append(CORRECTED_REASON)
        if renamed:
            check.setdefault("warnings", []).append(dict(
                code="corrected_field_name",
                message="review-run normalized the listed fields to match the contract.",
                items=renamed,
            ))
        if priorities:
            check.setdefault("warnings", []).append(dict(
                code="corrected_priority",
                message="Gemini returned finding priorities as strings. review-run converted them to integers.",
                items=priorities,
            ))
        if corrected_kind:
            check.setdefault("warnings", []).append(dict(
                code="corrected_disposition_kind",
                message="Gemini returned an incorrect disposition kind. Restored it from the prior obligations.",
            ))
        if asked:
            check.setdefault("warnings", []).append(dict(
                code="repaired_format",
                message="Gemini restated its verdict once in the contract's form. Every value it had given is unchanged.",
                items=asked["errors"],
            ))
            obj["repair"] = dict(errors=asked["errors"], original=asked["answer"], repaired=answer)
        return code, obj, check
    except (ValueError, TypeError, KeyError, AttributeError, OSError):
        raise Stop("invalid_answer") from None


def check_dispositions(kind, obligations, obj):
    ds = obj["dispositions"]
    if kind == "quality-gate":
        require(ds == [], "invalid_dispositions", 20)
        return False
    findings = obj["result"]["findings"]
    used = set()
    unchanged = []
    require(isinstance(ds, list) and len(ds) == len(obligations), "invalid_dispositions", 20)
    for item, prior_item in zip(ds, obligations):
        require(
            isinstance(item, dict)
            and item.keys() == {"obligation_id", "kind", "status", "evidence", "current_index"}
            and item["obligation_id"] == prior_item["obligation_id"]
            and isinstance(item["kind"], str)
            and isinstance(item["evidence"], str)
            and item["evidence"].strip(),
            "invalid_dispositions",
            20,
        )
        i = item["current_index"]
        if item["status"] == "still_open":
            require(
                type(i) is int and 0 <= i < len(findings) and i not in used and findings[i]["priority"] in (0, 1),
                "invalid_dispositions",
                20,
            )
            used.add(i)
            if findings[i] == prior_item["value"]:
                unchanged.append(findings[i])
        else:
            require(
                i is None and item["status"] in ("closed", "disproved", "superseded"), "invalid_dispositions", 20
            )
    old = [o["value"] for o in obligations]
    for f in old:
        require(unchanged.count(f) == min(old.count(f), findings.count(f)), "unchanged_blocker", 20)

    corrected = False
    for item, prior_item in zip(ds, obligations):
        if item["kind"] != prior_item["kind"]:
            item["kind"] = prior_item["kind"]
            corrected = True
    return corrected


def directory(row):
    return Path(row["manifest"]["prompt"]).parent


def summary(cfg, series, row):
    if row["phase"] == "committed":
        _, meta = artifacts(cfg, row)
        return row["exit"], dict(
            meta,
            ok=row["exit"] == 0,
            validated=True,
            exit_code=row["exit"],
            meta_path=row["outputs"][1],
            check_path=row["outputs"][2],
            recoverable=False,
            validated_count=series.state["count"],
        )
    return 20, dict(
        ok=False,
        validated=False,
        exit_code=20,
        request_id=row["req"],
        sent=row["sent"],
        late=row.get("late", False),
        follow_up=row.get("follow_up", []),
        phase=row["phase"],
        error=row.get("rejected") or row.get("reason", "recover_required"),
        detail=row.get("rejection_detail") or (row["attempts"][-1].get("message") if row.get("attempts") else None),
        **({"next_action": "backup"} if row.get("reason") == "model_mismatch" else {}),
        **({"diagnostic": row["diagnostic"]} if row.get("diagnostic") else {}),
        **(dict(split=dict(zip(("number", "total"), progress(row)))) if len(requests(row)) > 1 else {}),
        recoverable=series.state["pending"] is not None,
        state=str(series.path / "state.json"),
        failed_run=row.get("failed_run"),
        validated_count=series.state["count"],
    )


def follow_up(row):
    # Never trust a late answer as a verdict. Point to possible blockers by index only.
    result = []
    match = re.fullmatch(r"```json\r?\n(.*?)\r?\n```", row.get("answer", "").strip(), re.S)
    if match:
        try:
            findings = strict(match[1].encode())["result"]["findings"]
            for i, finding in enumerate(findings):
                if not isinstance(finding, dict):
                    continue
                severity = finding.get("severity", f"P{finding.get('priority')}")
                if severity in ("P0", "P1"):
                    result.append(dict(index=i, severity=severity))
        except (ValueError, KeyError, TypeError):
            pass
    return result


def failed(cfg, series, row, reason, terminal=None):
    if row.get("queue_ticket") and terminal != "not_sent" and (row.get("rejected") or reason == "late"):
        row.update(late=True, sent="unknown", follow_up=follow_up(row))
    if reason == "model_mismatch":
        terminal = "invalid"
    row["reason"] = reason
    if terminal:
        row["phase"] = terminal
        series.state["pending"] = None
    root = local(cfg.repo_root, series.path / "failed-runs", 20)
    root.mkdir(exist_ok=True)
    row["failed_run"] = str(root / f"{row['req']}-{uuid.uuid4().hex}.json")
    series.save()
    rc, info = summary(cfg, series, row)
    write(Path(row["failed_run"]), encode(dict(info, attempts=route_attempts(row), **snapshot_bindings(row))))
    return rc, info


def observe(series, row, op):
    try:
        obs = web.invoke(current(row), op)
    except Stop as exc:
        row["attempts"].append(dict(op=op, error=str(exc)))
        series.save()
        raise
    body = obs.pop("answer")
    row["attempts"].append(dict(op=op, **obs))
    target = row.get("part", row)
    for key in ("baseline", "mentions", "confirmed"):
        if obs.get(key) is not None:
            target[key] = obs[key]
    if obs["sent"] == "sent":
        row["sent"] = "sent"
    if body and op != "status":
        row.update(phase="answered", answer=body, answer_hash=digest(body.encode()))
    if row["phase"] == "answered" or obs.get("answer_body"):
        series.state["conversation"] = dict(id=row["confirmed"], turn=target["turn"])
        series.state["answered_sha"] = row["head"]
    series.save()
    return obs


def snapshot_bindings(row):
    bindings = row["manifest"]["fixed"]["bindings"]
    docs = [
        dict(doc, delivery="snapshot", snapshot_path=copies[0]["path"],
             **({"snapshot_paths": [c["path"] for c in copies]} if len(copies) > 1 else {}))
        for doc, copies in zip(bindings["spec_bindings"], web.source_copies(row["manifest"]["files"]))
    ]
    return dict(bindings, spec_bindings=docs)


def route_attempts(row):
    return [
        dict(
            a,
            provider="google",
            backend="gemini-web",
            billing_tier="subscription",
            model="neon",
            effort=None,
            mode=a["op"],
            **({"model_report": a["model"]} if a.get("model") else {}),
            outcome="success" if a.get("code") == 0 else "failed",
            reason_code=a.get("reason", a.get("error")),
            cli_exit_code=a.get("cli_exit_code"),
        )
        for a in row["attempts"]
    ]


def metadata(cfg, row, code, proof, proof_hash, warnings):
    fixed = row["manifest"]["fixed"]
    last = current(row)
    asked = [*row.get("parts", []), *([row["repair"]] if "repair" in row else []), dict(request_id=last["req"], turn=last["turn"], request_hash=last["request_hash"])]
    return dict(
        round=row["n"],
        kind=cfg.kind,
        provider="google",
        backend="gemini-web",
        billing_tier="subscription",
        model="neon",
        effort=None,
        usage=row["attempts"][-1]["model"]["usage"],
        observed=row["attempts"][-1]["model"]["observed"],
        fallback=False,
        fallback_reason=None,
        attempts=route_attempts(row),
        resumed=bool(row["conv"]),
        session_id=row["confirmed"],
        resume_requested=row["resume"],
        home_dir=row["home"],
        reviewed_sha=row["head"],
        **snapshot_bindings(row),
        response_note=fixed["response_note"],
        output_path=row["outputs"][0],
        duration_sec=round(time.time() - row["started"], 2),
        timestamp=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        validation_exit_code=code,
        prior_obligations=row["prior"].get("meta"),
        request_id=row["req"],
        sent=row["sent"],
        turn=last["turn"],
        request_hash=last["request_hash"],
        **({"requests": [{k: a[k] for k in ("request_id", "turn", "request_hash")} for a in asked]}
           if len(asked) > 1 else {}),
        evidence_path=str(proof),
        evidence_sha256=proof_hash,
        warnings=warnings,
    )


def publish(cfg, series, row):
    code, obj, check = validate(cfg, row, row["answer"])
    guard(cfg, series, row)
    if "queue_ticket" not in row:
        return commit_result(cfg, series, row, code, obj, check)
    queue = review_queue.Queue(row["home"])
    with queue.edit() as state:
        key = row["queue_ticket"]
        item = queue.lookup(state, key, str(series.path))
        require(item["phase"] == "running" and item["request"] == current(row)["req"], "wrong_request", 20)
        if not item.get("closed"):
            if queue.clock() < item["deadline"]:
                result = commit_result(cfg, series, row, code, obj, check)
                queue.end(item, "committed")
                return result
            item["closed"] = "queue_timeout"
            queue.event(item, "gate_closed")
    # Queue.edit persists changes only on normal exit.
    row["rejected"] = "late"
    raise Stop("late")


def commit_result(cfg, series, row, code, obj, check):
    latest = series.path / "latest.meta.json"
    if row["phase"] == "answered":
        stage = directory(row).parent / uuid.uuid4().hex
        stage.mkdir()
        proof = stage / "evidence.json"
        raw = encode({k: v for k, v in obj.items() if k != "result"})
        write(proof, raw)
        meta = metadata(cfg, row, code, proof, digest(raw), check.get("warnings", []))
        hashes = []
        for i, value in enumerate([obj["result"], meta, check]):
            write(stage / str(i), encode(value))
            hashes.append(digest(encode(value)))
        sync_dir(stage)
        previous = series.state["latest"]
        old = series.state["rounds"][previous - 1]["hashes"][1] if previous else None
        row.update(phase="publishing", stage=str(stage), hashes=hashes, old_latest=old, exit=code)
        series.save()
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
    sync_dir(series.path)
    if current != row["hashes"][1]:
        if current is not None:
            verified(latest, current)
        else:
            require(not os.path.lexists(latest), "latest_collision", 20)
        replace(latest, verified(sources[1], row["hashes"][1]))
    artifacts(cfg, row)
    row["phase"] = "committed"
    series.state.update(latest=row["n"], pending=None, count=series.state["count"] + 1)
    series.save()
    return summary(cfg, series, row)


def rollback_publication(cfg, series, row):
    """Undo only this reservation's publication, including a replaced latest."""
    stage = local(cfg.repo_root, row["stage"], 20)
    owned = []
    for i, name in enumerate(row["outputs"]):
        out = local(series.path, name, 20)
        if os.path.lexists(out):
            src = stage / str(i)
            verified(src, row["hashes"][i])
            require(not out.is_symlink() and out.samefile(src), "output_collision", 20)
            owned.append(out)
    latest = series.path / "latest.meta.json"
    current = None
    if os.path.lexists(latest):
        require(not latest.is_symlink() and latest.is_file(), "latest_collision", 20)
        current = digest(latest.read_bytes())
    require(current in (row["old_latest"], row["hashes"][1]), "latest_collision", 20)
    if current == row["hashes"][1]:
        if row["old_latest"] is None:
            latest.unlink()
        else:
            prior = series.state["rounds"][series.state["latest"] - 1]
            old_meta = local(series.path, prior["outputs"][1], 20)
            replace(latest, verified(old_meta, row["old_latest"]))
    for out in owned:
        out.unlink()
    sync_dir(series.path)


def check_comparisons(cfg, state, fixed):
    for name in fixed.get("canonical_comparisons", {}):
        n = int(re.fullmatch(r"canonical-round-(\d+)\.json", name)[1])
        old = state["rounds"][n - 1]
        canonical_evidence(old)


def verify_control(path, expected, reason):
    try:
        return verified(web.bounded(path), expected)
    except (Stop, OSError):
        raise Stop(reason) from None


def check_controls(cfg, fixed, no_note):
    root = cfg.repo_root
    web.checked_review_dir(root, cfg.review_dir)
    for sha in {fixed["tree"]["head"], *(r[0] for r in fixed["ranges"])}:
        require(web.git(root, "cat-file", "-t", sha) == b"commit\n", "missing_commit", 20)
    for path, h in fixed["contracts"].items():
        verify_control(Path(path), h, "contract_changed")
    source = fixed["bindings"]["spec_binding_source"]
    verify_control(web.control_file(root, source["path"], 20), source["sha256"], "control_changed")
    note = fixed["response_note"]
    if note:
        verify_control(web.control_file(root, note["path"], 20), note["sha256"], "note_changed")
    elif not no_note:
        require(not os.path.lexists(cfg.review_dir / "review-response.md"), "note_changed", 20)
    canonical = [b for b in fixed["bindings"]["spec_bindings"] if "canonical_head" in b]
    comparisons = fixed.get("canonical_comparisons", {})
    if canonical or comparisons:
        catalog = web.Canonical.registered(root)
        # Historical comparison bodies are pinned by check_comparisons.
        # Only current inputs must still match the live catalog.
        for doc in canonical:
            path = catalog.document(doc["real_path"])
            blob = web.read_git_blob(root, catalog.head, str(path.relative_to(catalog.root)))
            require(blob and blob[0] == doc["git_blob"] and digest(blob[1]) == doc["sha256"],
                    "catalog_changed", 20)
            verify_control(path, doc["sha256"], "catalog_changed")


def guard(cfg, series, row, *, recovering=False):
    m = row["manifest"]
    if recovering:
        records = [(r, review_queue.home() / "requests" / digest(r["req"].encode())[:16]) for r in (row, current(row))]
        require(all(r["record"] == str(record) and record.resolve() == record for r, record in records)
                and row["home"] == str(review_queue.home())
                and digest(encode(m)) == row["token"]
                and all(encode(row[k]) == encode(v) for k, v in m["candidate"].items()),
                "unsafe_recovery", 20)
    try:
        require(directory(row).parent.parent == series.path / "previews" and
                encode(snapshot.verify(directory(row).parent, row["token"])) == encode(m) and
                m["series"] == series.state["uuid"] and row["req"] == request_id(series.state, row["n"])
                and all(encode(row[k]) == encode(v) for k, v in m["candidate"].items())
                and row["snapshots"] == m["snapshots"], "reservation_changed", 20)
        asked = (row, current(row))
        prompts = [verified(Path(r["manifest"]["prompt"]), r["manifest"]["prompt_hash"]).decode() for r in asked]
        require(all(web.request_hash(prompt, r["conv"], r["turn"]) == r["request_hash"]
                    for r, prompt in zip(asked, prompts))
                and ("answer" not in row or digest(row["answer"].encode()) == row["answer_hash"]),
                "request_changed", 20)
        check_controls(cfg, m["fixed"], row["no_note"])
        check_comparisons(cfg, series.state, m["fixed"])
        canonical_evidence(row)
        if row["prior"]["round"]:
            artifacts(cfg, series.state["rounds"][row["prior"]["round"] - 1], latest=row["phase"] != "publishing")
    except (Stop, OSError, ValueError, KeyError, TypeError, BindingError) as exc:
        row["rejection_detail"] = str(exc) if isinstance(exc, Stop) else "snapshot_io"
        row["rejected"] = "worktree_changed"
        series.save()
        if recovering and row["phase"] == "reserved":
            return
        raise Stop(row["rejected"]) from None
    if row.get("rejected") and row["phase"] != "reserved":
        raise Stop(row["rejected"])


def communicate(cfg, series, row, op):
    try:
        return observe(series, row, op)
    finally:
        guard(cfg, series, row, recovering=op != "run")


def follow(series, row, queue):
    """Reserve the next question of a split review. Nothing is sent before the ledger is saved."""
    reads = partial_reads(row)
    asked = current(row)
    number, _ = progress(row)
    req = requests(row)[number]
    item = row["manifest"]["followups"][number - 1]
    prompt = verified(Path(item["prompt"]), item["prompt_hash"]).decode()
    queue.relaunch(row["queue_ticket"], str(series.path), asked["req"], req)
    row.setdefault("parts", []).append(dict(request_id=asked["req"], turn=asked["turn"],
                                            request_hash=asked["request_hash"], answer=row["answer"], reads=reads))
    turn = asked["turn"] + 1
    row["part"] = dict(
        **item,
        req=req,
        conv=row["confirmed"],
        turn=turn,
        record=str(Path(row["home"]) / "requests" / digest(req.encode())[:16]),
        request_hash=web.request_hash(prompt, row["confirmed"], turn),
        baseline=None,
        mentions=None,
        confirmed=None,
    )
    row["phase"] = "reserved"
    series.save()


def repair(cfg, series, row, queue):
    """Ask once, in the same conversation, for the same verdict in the contract's form. Return whether it was reserved."""
    asked = current(row)
    turn = asked["turn"] + 1
    if "repair" in row or turn > web.MAX_TURNS:
        return False
    errors = format_errors(cfg, row)
    if not errors:
        return False
    req = repair_id(row)
    prompt = web.repair_prompt(cfg.kind, schema_path_for(cfg.contract_dir, cfg.kind).read_text(), errors)
    path = directory(row).parent / "repair.md"
    write(path, prompt.encode())
    try:
        queue.relaunch(row["queue_ticket"], str(series.path), asked["req"], req, extend=True)
    except Stop:
        return False  # The gate closed meanwhile. The original answer keeps its own reason.
    row["repair"] = dict(request_id=asked["req"], turn=asked["turn"], request_hash=asked["request_hash"],
                         answer=row["answer"], errors=errors)
    row["diagnostic"] = dict(check="validation", source="result", errors=errors)
    row["part"] = dict(
        prompt=str(path),
        prompt_hash=digest(prompt.encode()),
        req=req,
        conv=row["confirmed"],
        turn=turn,
        record=str(Path(row["home"]) / "requests" / digest(req.encode())[:16]),
        request_hash=web.request_hash(prompt, row["confirmed"], turn),
        baseline=None,
        mentions=None,
        confirmed=None,
    )
    row["phase"] = "reserved"
    series.save()
    return True


def recover(cfg, series, row, abandon, reason):
    before = row.get("recovery_status")
    if abandon is not None:
        require(before and abandon == row["req"] and reason and reason.strip(), "abandon_not_allowed", 20)
    status = communicate(cfg, series, row, "status")
    row.pop("recovery_status", None)
    series.save()
    if status["reason"] == "REQUEST_IN_PROGRESS":
        raise Stop("in_progress")
    if abandon is not None:
        require(status == before and status["code"] != 0 and not status.get("answer_ref"), "status_changed", 20)
        if row["sent"] != "sent":
            row["sent"] = "unknown"
        row["abandon_reason"] = reason
        row["blocked_conversation"] = series.state["conversation"]
        series.state["conversation"] = None
        return failed(cfg, series, row, "abandoned", "abandoned")
    obs = status
    if (
        status["sent"] in ("sent", "unknown")
        and status["code"] not in (2, 11)
        and status["reason"] != "REQUEST_CONFLICT"
    ):
        obs = communicate(cfg, series, row, "recover")
        if row["phase"] == "answered":
            return None
    if obs["reason"] != "REQUEST_IN_PROGRESS" and status["code"] and not obs.get("answer_ref"):
        # An unsuccessful recover may itself become the latest U1 run. A readable
        # status returns that result unchanged, with process exit zero.
        row["recovery_status"] = status if obs is status else dict(obs, cli_exit_code=0)
    return failed(cfg, series, row, obs["reason"] or "recover_required")


def advance(cfg, series, start=False, abandon=None, reason=None, queue=None):
    require(series.state and series.state["rounds"], "no_reservation")
    row = series.state["rounds"][-1]
    if abandon is not None:
        require(row["phase"] == "reserved" and row["req"] == abandon, "abandon_not_allowed", 20)
    if not series.state["pending"]:
        return summary(cfg, series, row)
    try:
        guard(cfg, series, row, recovering=not start and row["phase"] == "reserved")
        if row["phase"] == "reserved" and not start:
            result = recover(cfg, series, row, abandon, reason)
            if result:
                return result
        if start:
            require(
                row["phase"] == "reserved" and not row["attempts"] and not row.get("rejected"),
                "recover_required",
                20,
            )
            obs = communicate(cfg, series, row, "run")
            while row["phase"] == "answered" and unfinished(row):
                follow(series, row, queue)
                obs = communicate(cfg, series, row, "run")
            if row["phase"] == "answered" and repair(cfg, series, row, queue):
                obs = communicate(cfg, series, row, "run")
            if (
                obs["sent"] == "not_sent"
                and not obs.get("replayed")
                and obs["code"] in (3, 4, 5, 6, 7, 8, 10, 13)
            ):
                if "part" in row:  # Earlier questions of this round were sent and answered.
                    return failed(cfg, series, row, obs["reason"], "invalid")
                row["sent"] = "not_sent"
                return failed(cfg, series, row, obs["reason"], "not_sent")
        if row["phase"] == "reserved":
            return failed(cfg, series, row, obs["reason"] or "recover_required")
        # Recovery only collects answers. It never sends the next question.
        require(not unfinished(row), "split_interrupted", 20)
        if row.get("queue_ticket"):
            if review_queue.Queue(row["home"]).status(row["queue_ticket"], str(series.path)).get("closed"):
                row["rejected"] = "late"
                raise Stop("late")
        return publish(cfg, series, row)
    except (Stop, OSError) as exc:
        reason = str(exc) if isinstance(exc, Stop) else "publication_failed"
        if reason in ("read_incomplete", "validation_failed", "repair_changed"):
            row["diagnostic"] = exc.diagnostic
        if reason == "queue_closed" and "part" in row:
            return failed(cfg, series, row, reason, "invalid")
        if reason == "queue_closed" or (start and not row["attempts"] and row.get("rejected")):
            row["sent"] = "not_sent"
            return failed(cfg, series, row, reason, "not_sent")
        terminal = "invalid" if row["phase"] == "answered" else None
        if row["phase"] == "publishing" and row.get("rejected"):
            try:
                rollback_publication(cfg, series, row)
                terminal = "invalid"
            except (Stop, OSError):
                # Foreign or inconsistent files must stay pending for inspection.
                pass
        return failed(cfg, series, row, reason, terminal)


def error_result(exc, approved=False):
    if isinstance(exc, Stop):
        code, reason = exc.code, str(exc)
    elif isinstance(exc, (InputError, PriorObligationsError)):
        code, reason = getattr(exc, "exit_code", 64), "invalid_input"
    else:
        code, reason = 20, "state_or_input_unavailable"
    if (
        approved
        and code == 64
        and reason not in ("invalid_resume", "different_series", "preview_or_approval_required")
    ):
        code = 20
    info = dict(ok=False, validated=False, error=reason, exit_code=code)
    if isinstance(exc, Stop) and exc.diagnostic:
        info["diagnostic"] = exc.diagnostic
        try:
            print(encode(exc.diagnostic).decode(), file=sys.stderr, flush=True)
        except Exception:
            pass  # A broken diagnostic stream must not change the rejection.
    return code, info


ERROR_TYPES = (
    OSError,
    ValueError,
    KeyError,
    TypeError,
    IndexError,
    Stop,
    InputError,
    BindingError,
    PriorObligationsError,
)


def queued_approval(cfg, series):
    require(series.state and not series.state["pending"], "recover_required", 20)
    queue = review_queue.Queue(review_queue.home())
    path = str(series.path)
    key = cfg.queue_ticket
    row = None
    try:
        if key:
            item = queue.status(key, path)
            require(item["phase"] == "waiting" and not item.get("recovery") and not item.get("browser"),
                    item.get("outcome", "not_waiting"), 20)
        planned = prepare_input(cfg, series, key, inspect_only=True)
        head, questions = planned["head"], planned["questions"]
        if key:
            queue.bind_review(key, path, head, cfg.kind, questions=questions)
        else:
            key = queue.register(path, head, kind=cfg.kind, questions=questions)
        item = queue.wait(key, path)
        row = prepare(cfg, series, key)
        require(not item["head"] or item["head"] == row["head"], "worktree_changed", 20)
        guard(cfg, series, row)
        queue.launch(key, path, row["req"])
    except BaseException as exc:
        if row is not None and queue.status(key, path)["phase"] != "running":
            row["sent"] = "not_sent"
            failed(cfg, series, row, "stale", "not_sent")
        if not isinstance(exc, ERROR_TYPES):
            if key:
                queue.close(key, path)
            raise
        result = {"gemini": "stale"}
        if key:
            item = queue.status(key, path)
            if item["phase"] in ("waiting", "held", "done") and not item.get("recovery") and not item.get("browser"):
                result = queue.close(key, path, "stale")
        rc, info = error_result(exc, True)
        if result["gemini"] == "stale":
            root = local(cfg.repo_root, series.path / "failed-runs", 20)
            root.mkdir(exist_ok=True)
            failure = root / f"stale-{uuid.uuid4().hex}.json"
            write(failure, encode(dict(reason="stale", detail=info["error"], token=cfg.approve_input,
                                       ticket=review_queue.ticket_ref(key), time=time.time(),
                                       **({"diagnostic": info["diagnostic"]} if "diagnostic" in info else {}))))
            info["failed_run"] = str(failure)
        return rc, dict(info, ticket=review_queue.ticket_ref(key), gemini=result["gemini"])
    return queued_result(queue, series, row, advance(cfg, series, start=True, queue=queue))


def queued_result(queue, series, row, result):
    key = row["queue_ticket"]
    path = str(series.path)
    rc, info = result
    last = row["attempts"][-1] if row["attempts"] else {}
    if row.get("rejected") == "worktree_changed" and row["phase"] != "not_sent" and not row.get("logged_change"):
        with queue.edit() as state:
            original = queue.lookup(state, row["original_ticket"], path)
            require(owns(row, original["request"]), "wrong_request", 20)
            queue.event(original, "worktree_changed")
        row["logged_change"] = True
        series.save()
    if series.state["pending"] and last.get("reason") == "STALLED" and last["op"] in ("run", "recover"):
        # The transport has closed its tab. Keep the request recoverable, never resend.
        queue.finish(key, path, "stalled")
    elif not series.state["pending"] and queue.status(key, path)["phase"] == "running":
        queue.finish(key, path, "model_mismatch" if row.get("reason") == "model_mismatch" else row["phase"])
    return rc, dict(info, ticket=review_queue.ticket_ref(key), gemini=queue.report(queue.status(key, path))["gemini"])


def execute(cfg):
    approved = False
    try:
        web.checked_review_dir(cfg.repo_root, cfg.review_dir)
        if cfg.approve_input is not None:
            require(re.fullmatch("[0-9a-f]{64}", cfg.approve_input))
            approved = True
        with managed(cfg.repo_root, cfg.review_dir) as series:
            if cfg.preview:
                return 0, prepare(cfg, series)
            if approved:
                return queued_approval(cfg, series)
            raise Stop("preview_or_approval_required", 64)
    except ERROR_TYPES as exc:
        return error_result(exc, approved)


def reserve_recovery(queue, series, row, item):
    # Reaping returned only the browser slot. The original series and its no-resend
    # obligation survive. Recover in the direct-use class and never reopen a gate.
    path = str(series.path)
    require(owns(row, item["request"]), "wrong_request", 20)
    req = current(row)["req"]
    key = queue.register(path, row["head"], recovery=True, original_deadline=item["deadline"])
    try:
        reason = item.get("closed", item["outcome"])
        acquired = queue.wait(key, path, recovery=(req, reason))
        if acquired["phase"] == "held":
            queue.launch(key, path, req)
            queue.close(key, path, reason)
        else:
            require(acquired["phase"] == "running", "not_owner", 20)
        row["queue_ticket"] = review_queue.ticket_ref(key)
        series.save()
    except BaseException:
        if queue.status(key, path)["phase"] == "running":
            # Transport has not been invoked. Leave no new holder on a failed series save.
            queue.finish(key, path, "orphaned")
        else:
            queue.close(key, path)
        raise


def recover_command(args):
    try:
        require(
            (args.abandon is None and args.reason is None)
            or (args.abandon and args.reason and args.reason.strip()),
            "abandon_requires_reason",
        )
        root = Path(args.repo).expanduser().resolve()
        path = web.checked_review_dir(root, Path(args.review_dir).expanduser().absolute())
        require(path.is_dir(), "no_reservation")
        with managed(root, path) as series:
            require(series.state and series.state["rounds"], "no_reservation")
            identity = series.state["identity"]
            require(identity["review_dir"] == str(path) and identity["repo"] == str(root), "different_series")
            row = series.state["rounds"][-1]
            contracts = row["manifest"]["fixed"]["contracts"]
            script = next((p for p in contracts if Path(p).name == "validate-review.py"), None)
            require(script, "ledger_corrupt", 20)
            cfg = SimpleNamespace(
                repo_root=root,
                review_dir=path,
                kind=identity["kind"],
                contract_dir=Path(script).parent,
                expected_sha=row["head"],
            )
            if "queue_ticket" in row:
                queue = review_queue.Queue(row["home"])
                item = queue.status(row["queue_ticket"], str(path))
                if series.state["pending"] and item.get("outcome") in ("orphaned", "stalled"):
                    reserve_recovery(queue, series, row, item)
                elif series.state["pending"] and item["phase"] != "running":
                    require(row["phase"] == "reserved" and not row["attempts"], "wrong_request", 20)
                    queue.close(row["queue_ticket"], str(path))
                    row["sent"] = "not_sent"
                    return failed(cfg, series, row, "cancelled", "not_sent")
                if item["phase"] == "running":
                    # A crash can leave the lease one question ahead of the ledger. Nothing was sent then.
                    require(owns(row, item["request"]), "wrong_request", 20)
                    queue.takeover(row["queue_ticket"], str(path), item["request"])
                result = advance(cfg, series, abandon=args.abandon, reason=args.reason)
                return queued_result(queue, series, row, result)
            return advance(cfg, series, abandon=args.abandon, reason=args.reason)
    except ERROR_TYPES as exc:
        return error_result(exc)


def queue_terminal(series, row):
    if "queue_ticket" not in row:
        return
    require(row["home"] == str(review_queue.home()), "wrong_home", 20)
    q = review_queue.Queue(row["home"])
    key = row["queue_ticket"]
    path = str(series.path)
    with q.edit(blocking=False, only=key) as state:
        item = q.lookup(state, key, path).copy()
    require(owns(row, item.get("request")) or
            (row["phase"] == "not_sent" and "request" not in item), "wrong_request", 20)
    if item["phase"] == "running" and row["phase"] == "committed":
        require(review_queue.exited(item["pid"]), "owner_active", 20)
        cfg = SimpleNamespace(kind=series.state["identity"]["kind"], review_dir=series.path)
        artifacts(cfg, row, latest=series.state["latest"] == row["n"])
        with q.edit(blocking=False, only=key) as state:
            current = q.lookup(state, key, path)
            require(current == item, "queue_changed", 20)
            current.update(owner=q.owner, pid=os.getpid(), handover_active=review_queue.occupied(state))
            q.end(current, "committed")
    else:
        require(item["phase"] == "done", "recover_required", 20)


def reclaim(series, entry, discard):
    state = series.state
    key = entry["id"]
    require(re.fullmatch("[a-f0-9]{32}", key) and entry["series"] == state["uuid"], "snapshot_owner", 20)
    parent = series.path / "previews" / key
    owner = {k: v for k, v in entry.items() if k not in ("bytes", "token")}
    owner["state"] = "building"
    token = entry.get("token")
    rows = [r for r in state["rounds"] if directory(r).parent == parent or r["token"] == token]
    require(len(rows) <= 1, "snapshot_conflict", 20)
    if rows:
        row = rows[0]
        require(directory(row).parent == parent and row["token"] == token and
                digest(encode(row["manifest"])) == token, "snapshot_conflict", 20)
        require(row["phase"] in ("committed", "not_sent", "invalid", "abandoned"), "recover_required", 20)
        require(not row.get("late") or row.get("ack_late"), "ack_late_required", 20)
        queue_terminal(series, row)
    if entry["state"] == "building":
        require(not rows, "snapshot_conflict", 20)
        if not os.path.lexists(parent):
            return
    else:
        require(entry["state"] == "sealed" and token, "snapshot_conflict", 20)
        with snapshot.folder(parent, mode=0o700) as fd:
            index = strict(snapshot.get(fd, "index.json"))
            names = os.listdir(fd)
        require(index["token"] == token, "snapshot_conflict", 20)
        if rows:
            require(index["generation"] == row["generation"] and index["ticket"] == row["ticket"],
                    "snapshot_conflict", 20)
        if not rows:
            ticket = index["ticket"]
            if ticket:
                q = review_queue.Queue(review_queue.home())
                with q.edit(blocking=False, only=ticket) as queue:
                    item = q.lookup(queue, ticket, str(series.path))
                    require(item["phase"] in ("waiting", "done"), "ticket_active", 20)
                    expired = item["phase"] == "done"
                    require(discard != token or expired, "ticket_active", 20)
            else:
                expired = time.time() >= entry["created"] + 86400
            require(discard == token or expired or index["generation"] != digest(encode(state)),
                    "awaiting_approval", 20)
        if "input" in names:
            m = snapshot.verify(parent, token)
            require(m["series"] == state["uuid"] and index["generation"] == m["candidate"]["generation"]
                    and index["ticket"] == m["candidate"]["ticket"], "snapshot_conflict", 20)
    snapshot.remove_input(parent, owner, partial=entry["state"] == "building")


def collect_garbage(root, series, *, discard=None, ack=None):
    state = series.state
    path = str(series.path)
    home = review_queue.home()
    with snapshot.allocations(home) as entries:
        targets = []
        for k, e in entries.items():
            if e["review_dir"] == path:
                require(e["id"] == k, "snapshot_conflict", 20)
                targets.append(e.copy())
    if state:
        require(state["identity"]["repo"] == str(root) and state["identity"]["review_dir"] == path,
                "different_series", 20)
    if discard:
        require(state and any(e.get("token") == discard for e in targets)
                and not any(r["token"] == discard for r in state["rounds"]), "cannot_discard", 20)
    if ack:
        row = next((r for r in state["rounds"] if r["req"] == ack), None) if state else None
        require(row and row["phase"] in ("invalid", "abandoned") and row.get("late"),
                "not_late", 20)
        row["ack_late"] = True
        series.save()
    pending = []
    removed = 0
    for entry in targets:
        key = entry["id"]
        try:
            require(entry["repo"] == str(root), "snapshot_owner", 20)
            if not state:
                require(entry["state"] == "building" and re.fullmatch("[a-f0-9]{32}", key)
                        and not os.path.lexists(series.path / "previews" / key), "snapshot_owner", 20)
            else:
                reclaim(series, entry, discard)
            with snapshot.allocations(home) as entries:
                require(entries.get(key) == entry, "snapshot_conflict", 20)
                del entries[key]
            removed += 1
        except ERROR_TYPES as exc:
            pending.append(dict(id=key, reason=str(exc) if isinstance(exc, Stop) else "snapshot_io"))
    if state and not state["pending"]:
        answered = next((r["n"] for r in reversed(state["rounds"]) if r.get("answer_hash")), None)
        for row in state["rounds"]:
            if row["n"] not in (answered, state["latest"]):
                try:
                    canonical_evidence(row, discard=True)
                except ERROR_TYPES:
                    pending.append(dict(id=row["req"], reason="canonical_evidence"))
    return dict(removed=removed, pending=pending)


@contextmanager
def managed(root, path):
    with locked(path) as series:
        collect_garbage(root, series)
        yield series
        try:
            collect_garbage(root, series)
        except ERROR_TYPES:
            # A durable verdict survives cleanup failure. The allocation remains visible to gc.
            pass


def snapshot_command(args):
    try:
        if args.action == "list":
            require(not (args.review_dir or args.ack_late or args.discard), "invalid_arguments")
            with snapshot.allocations(review_queue.home()) as entries:
                return 0, dict(snapshots=[{k: e[k] for k in ("id", "repo", "review_dir", "created", "state")}
                                          for e in entries.values()])
        require(args.review_dir and args.discard != "" and args.ack_late != "", "review_dir_required")
        root = Path(args.repo).expanduser().resolve()
        path = web.checked_review_dir(root, Path(args.review_dir).expanduser().absolute())
        require(path.is_dir(), "no_series", 20)
        with locked(path) as series:
            result = collect_garbage(root, series, discard=args.discard, ack=args.ack_late)
            return (20 if result["pending"] else 0), result
    except ERROR_TYPES as exc:
        return error_result(exc)
