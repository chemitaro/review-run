import json
import subprocess
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from review_run.config import BILLING_CHOICES, load_user_config  # noqa: E402
from review_run.runner import RunConfig, Candidate, plan_attempts  # noqa: E402


def config(root, **kwargs):
    defaults = dict(kind="spec", repo_root=root, review_dir=root / ".workbench/gemini",
                    contract_dir=Path.home() / ".agents/libexec/review-contracts",
                    packet_path=root / ".workbench/packet.json", campaign_path=None,
                    output_path=None, provider="google", billing="auto", model="neon",
                    effort=None, default_effort="medium", provider_models={}, provider_efforts={},
                    fresh=True, resume_target=None, with_prior=False, response_note=None,
                    expected_sha=None, validate=True, claude_cmd="", codex_cmd="",
                    anthropic_key_env="", openai_key_env="")
    return RunConfig(**(defaults | kwargs))


@pytest.mark.parametrize("global_policy", BILLING_CHOICES)
@pytest.mark.parametrize("policy", BILLING_CHOICES)
def test_google_route(tmp_path, global_policy, policy):
    path = tmp_path / "config.toml"
    path.write_text(f'[providers.google]\nmodel="neon"\nbilling="{policy}"')
    user = load_user_config(path)
    cfg = config(tmp_path, billing=global_policy, model=None, provider_models=user.provider_models,
                 provider_billing=user.provider_billing)
    expected = [] if "api-only" in (global_policy, policy) else [
        Candidate("google", "subscription", "neon", None, "gemini-web")]
    assert plan_attempts(cfg, {}, {}) == expected
    cfg.provider = "auto"
    assert [c.provider for c in plan_attempts(cfg, {}, {})] == [
        "anthropic", "openai"] * (2 if global_policy == "auto" else 1)


@pytest.mark.parametrize("options", [dict(model=None), dict(model="other"), dict(effort="low"),
                                     dict(validate=False), dict(backend="pi")])
def test_google_route_reject(tmp_path, options):
    with pytest.raises(ValueError):
        plan_attempts(config(tmp_path, **options), {}, {})


@pytest.mark.parametrize("text", ['[defaults]\nprovider="google"', *[
    f'[providers.google]\n{key}="other"' for key in ("backend", "model", "effort", "api_backend")]])
def test_google_route_bad_config(tmp_path, text):
    path = tmp_path / "config.toml"
    path.write_text(text)
    with pytest.raises(RuntimeError):
        load_user_config(path)


def git(root, *args):
    return subprocess.check_output(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                                    *args], cwd=root).decode().strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    from test_prior_obligations_real_contract import setup_review
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    layout = setup_review(tmp_path)
    root = tmp_path / "repo"
    (root / ".gitignore").write_text(".workbench/\n")
    git(root, "add", ".gitignore")
    git(root, "commit", "-qm", "ignore")
    cfg = config(root, contract_dir=Path(os.getenv("REVIEW_CONTRACT_DIR", config(root).contract_dir)))
    cfg.review_dir.mkdir(parents=True)
    (root / ".workbench/campaign.json").write_bytes(layout["campaign"].read_bytes())
    cfg.packet_path.write_text(json.dumps(dict(packet_version=2, objective="review", private="omit-me",
        documents=[dict(role="spec", path="doc.md")], range=git(root, "rev-parse", "HEAD~") +
        ".." + git(root, "rev-parse", "HEAD"))))
    return cfg


@pytest.mark.parametrize("kind", ["spec", "code", "quality-gate"])
def test_google_input(repo, kind):
    from review_run.backends.gemini_web import collect, preview, approve, Stop
    repo.kind = kind
    if kind == "quality-gate":
        repo.campaign_path = repo.packet_path.with_name("campaign.json")
        repo.packet_path = None
    data = collect(repo)
    assert ("diff.patch" in data.files) == (kind != "spec")
    result = preview(repo, data, {"n": 1})
    m = approve(repo, collect(repo), {"n": 1}, result["sha256"])
    assert "omit-me" not in Path(m["prompt"]).read_text()
    Path(m["files"][-1]["path"]).write_text("changed")
    with pytest.raises(Stop):
        approve(repo, collect(repo), {"n": 1}, result["sha256"])


@pytest.mark.parametrize("name,body", [("id_RSA2", b"text"), ("a", b"a\0b"), ("b", b"\xff"),
                                       ("a.SECRET", b"text"), ("test.PEM", b"x")])
def test_google_input_removed(repo, name, body):
    from review_run.backends.gemini_web import collect, Stop
    root = repo.repo_root
    p = root / name
    p.write_bytes(body)
    git(root, "add", name)
    git(root, "commit", "-qm", "add")
    old = git(root, "rev-parse", "HEAD")
    p.rename(root / "safe")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "rename")
    with pytest.raises(Stop) as error:
        collect(repo, [old])
    assert error.value.code == 20


@pytest.mark.parametrize("path", ["../repo/doc.md", "doc.link", "/etc/hosts", "missing.key"])
def test_google_input_paths(repo, path):
    from review_run.backends.gemini_web import collect, Stop
    (repo.repo_root / ".workbench/doc.link").symlink_to(repo.repo_root / "doc.md")
    repo.response_note = repo.repo_root / ".workbench" / path
    with pytest.raises(Stop):
        collect(repo)


def test_google_input_note(repo):
    from review_run.backends.gemini_web import collect, preview, approve, Stop
    note = repo.review_dir / "review-response.md"
    note.write_text("first")
    token = preview(repo, collect(repo), {})["sha256"]
    note.write_text("second")
    with pytest.raises(Stop):
        approve(repo, collect(repo), {}, token)


@pytest.mark.parametrize("kind", ["spec", "code", "quality-gate"])
def test_google_prior(repo, kind, tmp_path):
    from test_prior_obligations_real_contract import prior_result
    from review_run.google import prior
    from review_run.backends.gemini_web import collect, Stop, digest
    repo.kind = kind
    gate = kind == "quality-gate"
    if gate:
        repo.campaign_path = repo.packet_path.with_name("campaign.json")
        repo.packet_path = None
    data = collect(repo)
    state = dict(latest=None, rounds=[])
    assert prior(repo, state, data)["obligations"] == []
    result = prior_result(repo.repo_root, True) if gate else dict(findings=[dict(priority=i) for i in (2, 1, 0)])
    result["reviewed_sha"] = head = data.fixed["tree"]["head"]
    out = repo.review_dir / "custom.json"
    meta = dict(kind=kind, round=1, reviewed_sha=head, output_path=str(out), validation_exit_code=10,
                request_id="req", provider="google", backend="gemini-web")
    check = dict(valid=True, reviewed_sha=head, kind=kind, status="fail")
    paths = [out, out.with_suffix(".meta.json"), out.with_suffix(".check.json")]
    hashes = []
    for path, value in zip(paths, (result, meta, check)):
        path.write_text(json.dumps(value))
        hashes.append(digest(path.read_bytes()))
    latest = repo.review_dir / "latest.meta.json"
    latest.write_bytes(paths[1].read_bytes())
    state.update(latest=1, rounds=[dict(req="req", head=head, outputs=list(map(str, paths)),
        hashes=hashes, phase="committed", exit=10), dict(phase="invalid")])
    obligations = prior(repo, state, data)["obligations"]
    if gate:
        assert {o["kind"] for o in obligations} == {"finding", "unresolved_item", "incomplete_perspective", "unreviewed_area"}
    else:
        assert [o["obligation_id"] for o in obligations] == ["r1-f1", "r1-f2"]
    for p in [latest, *paths]:
        raw = p.read_bytes()
        p.unlink()
        with pytest.raises(Stop):
            prior(repo, state, data)
        p.write_bytes(raw)


def test_google_reserve(repo, monkeypatch, tmp_path):
    from review_run.google import locked, prepare, Stop
    repo.gemini_cmd = sys.executable
    monkeypatch.setenv("GEMINI_WEB_CLI_HOME", str(tmp_path / "u1"))
    repo.preview = True
    with locked(repo.review_dir) as lane:
        result = prepare(repo, lane)
        script = """import fcntl, sys
with open(sys.argv[1], 'r') as f:
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit(42)
"""
        assert subprocess.run([sys.executable, "-c", script, repo.review_dir / "lock"]).returncode == 42
    repo.preview = False
    repo.approve_input = result["sha256"]
    with locked(repo.review_dir) as lane:
        row = prepare(repo, lane)
        assert row["turn"] == 1 and row["conv"] is None and row["req"].endswith("-spec-r1-google")
    with locked(repo.review_dir) as lane:
        assert lane.state["pending"] == 1
        for repo.output_path in (None, repo.review_dir / "custom.json"):
            with pytest.raises(Stop) as error:
                prepare(repo, lane)
            assert error.value.code == 20
    (repo.review_dir / "state.json").unlink()
    with pytest.raises(Stop):
        with locked(repo.review_dir):
            pass


@pytest.mark.parametrize("target,turn,expected", [("latest", 1, 2), ("conv", 2, 3), ("wrong", 1, None),
                                                   ("latest", 3, None), (None, 3, 1)])
def test_google_reserve_position(target, turn, expected):
    from review_run.google import position, Stop
    state = dict(conversation=dict(id="conv", turn=turn))
    if expected:
        assert position(state, target) == ("conv" if target else None, expected)
    else:
        with pytest.raises(Stop):
            position(state, target)


@pytest.fixture
def fake(tmp_path):
    path = tmp_path / "fake"
    path.write_bytes(Path(__file__).with_name("fake_gemini.py").read_bytes())
    path.chmod(0o700)
    (tmp_path / "body").write_text("日😀")
    (tmp_path / "control").write_text("{}")
    return path


@pytest.fixture
def reservation(fake, tmp_path):
    from hashlib import sha256
    from review_run.backends.gemini_web import request_hash
    path = tmp_path / "prompt"
    path.write_text("@Desktop Commander")
    return dict(cmd=[str(fake)], home=str(tmp_path), req="test", conv=None, turn=1,
                request_hash=request_hash(path.read_text(), None, 1), manifest=dict(prompt=str(path)),
                record=str(tmp_path / "requests" / sha256(b"test").hexdigest()[:16]))


def test_google_transport(reservation):
    from review_run.backends.gemini_web import invoke, request_hash
    assert request_hash('日"本\n語', None, 1) == "a88698f8d67302cdca92566a8c044f9999aed81aa9a8078ae130a562d2893dc9"
    for op in ("run", "status", "recover"):
        obs = invoke(reservation, op)
        assert obs["answer"] == "日😀" and obs["replayed"] == (op != "run")


@pytest.mark.parametrize("key,value", [
    ("schema", True), ("req", "other"), ("kind", "chat"), ("turn.version", 1),
    ("turn.target_conv", "x"), ("turn.index", True), ("turn.request_hash", "0"*64),
    ("turn.required_tool", None), ("turn.mentions", [dict(tool=False, text="@Desktop Commander")]),
    ("turn.baseline.user_queries", False), ("turn.baseline.model_responses", 1),
    ("turn.baseline.prefix_sha256", "0"*64), ("conv", "a/b"), ("model.requested", "other"),
    ("model.selected", None), ("model.usage", "matched"), ("model.observed", "neon"),
    ("record", "/other"), ("run", ".."), ("answer.path", "/dev/null"), ("answer.chars", 3),
    ("answer.sha256", "0"*64), ("answer.out", "/tmp"), ("status", "dry_run_completed"),
    ("ok", 1), ("replayed", 1), ("mentions", []), ("code", False)])
def test_google_transport_invalid(reservation, key, value, tmp_path):
    from review_run.backends.gemini_web import invoke, Stop
    (tmp_path / "control").write_text(json.dumps({key: value}))
    with pytest.raises(Stop):
        invoke(reservation, "run")


def failure(code, error, sent):
    return dict(code=code, error=dict(code=error, message="hidden", phase=None), sent=sent, ok=False,
                status="aborted" if code == 13 else "failed", answer=None, conv="ABC_1" if sent=="sent" else None)


@pytest.mark.parametrize("code,error,sent", [
    (2, "INVALID_ARGUMENT", "not_sent"), (3, "LOGIN_REQUIRED", "not_sent"),
    (4, "UI_CONTRACT_MISMATCH", "not_sent"), (5, "MODEL_UNAVAILABLE", "not_sent"),
    (6, "SUBMISSION_UNCONFIRMED", "unknown"), (7, "DEADLINE_EXCEEDED", "sent"),
    (8, "RATE_LIMITED", "sent"), (9, "REQUEST_IN_PROGRESS", "unknown"),
    (10, "ANSWER_EXTRACTION_FAILED", "sent"), (11, "MODEL_MISMATCH", "sent"),
    (12, "INTERNAL_ERROR", "unknown"), (13, "ABORTED", "unknown")])
def test_google_transport_failure(reservation, tmp_path, code, error, sent):
    from review_run.backends.gemini_web import invoke
    (tmp_path / "control").write_text(json.dumps(failure(code, error, sent)))
    for op in ("run", "status"):
        obs = invoke(reservation, op)
        assert obs["code"] == code and obs["sent"] == sent and obs["answer"] is None


def payload(cfg, m, fail=False):
    from test_prior_obligations_real_contract import prior_result
    kind = cfg.kind
    gate = kind == "quality-gate"
    current = m["fixed"]["tree"]["head"]
    result = dict(reviewed_sha=current, findings=[], review_status="fail" if fail else "pass",
                  review_status_reason="tested", overall_confidence_score=1)
    issue = dict(title="[P1] issue", body="broken", confidence_score=1, priority=1)
    if kind == "spec":
        result["review_scope_summary"] = "scope"
        issue["artifact_location"] = dict(repository_relative_path="doc.md", section_or_line="1")
    elif kind == "code":
        result.update(overall_correctness="patch is incorrect" if fail else "patch is correct",
                      overall_explanation="review")
        issue["code_location"] = dict(repository_relative_path="doc.md", line_range=dict(start=1, end=1))
    else:
        result = prior_result(cfg.repo_root, fail)
        result["reviewed_sha"] = current
    if not gate and fail:
        result["findings"].append(issue)
    reads = []
    for f in m["files"]:
        lines = Path(f["path"]).read_text().splitlines()
        reads.append(dict(id=f["id"], first=lines[0], last=lines[-1]))
    dispositions = []
    for o in m["candidate"]["prior"]["obligations"]:
        d = dict(obligation_id=o["obligation_id"], kind=o["kind"], status="closed", evidence="fixed "+current)
        if gate:
            result["prior_obligation_dispositions"].append(d)
        else:
            dispositions.append(dict(d, current_index=None))
    return dict(result=result, reads=reads, read_errors=[], dispositions=dispositions)


def fence(obj):
    return "```json\n" + json.dumps(obj) + "\n```"


def reserve(cfg, fake):
    from review_run.google import locked, prepare
    cfg.gemini_cmd = str(fake)
    cfg.preview = True
    with locked(cfg.review_dir) as lane:
        cfg.approve_input = prepare(cfg, lane)["sha256"]
        cfg.preview = False
        return prepare(cfg, lane)


def test_google_answer(repo, fake):
    from review_run.google import validate, Stop
    row = reserve(repo, fake)
    for fail in [False, True]:
        obj = payload(repo, row["manifest"], fail)
        raw = fence(obj)
        assert validate(repo, row, raw)[0] == (10 if fail else 0)
    for bad in ["", raw+raw, raw[:-1], raw+"extra", fence(dict(obj, read_errors=["short"])),
                fence(dict(obj, reads=[])), fence(dict(obj, reads=obj["reads"]*2)),
                fence(dict(obj, result=dict(obj["result"], reviewed_sha="1"*40))),
                fence(dict(obj, reads=[dict(obj["reads"][0], first="old")]))]:
        with pytest.raises(Stop):
            validate(repo, row, bad)


@pytest.mark.parametrize("kind", ["spec", "code"])
def test_google_answer_dispositions(repo, fake, kind):
    from review_run.google import validate, Stop
    repo.kind = kind
    row = reserve(repo, fake)
    obj = payload(repo, row["manifest"], True)
    finding = obj["result"]["findings"][0]
    row["prior"]["obligations"] = [dict(obligation_id=f"r1-f{i}", kind="finding", value=finding) for i in (1, 2)]
    row["manifest"]["candidate"]["prior"] = row["prior"]
    a, b = payload(repo, row["manifest"])["dispositions"]
    opened = dict(a, status="still_open", current_index=0)
    for ds in [[], [a, b], [opened], [opened, opened], [b, opened], [opened, dict(b, evidence=" ")],
               [opened, dict(b, status="bad")], [opened, dict(b, current_index=0)],
               [opened, dict(b, status="still_open", current_index=0)],
               [dict(opened, current_index=True), b], [dict(opened, current_index=-1), b]]:
        with pytest.raises(Stop):
            validate(repo, row, fence(dict(obj, dispositions=ds)))
    for status in ("closed", "disproved", "superseded"):
        assert validate(repo, row, fence(dict(obj, dispositions=[opened, dict(b, status=status)])))[0] == 10


@pytest.mark.parametrize("point", ["answered", "result", "meta", "check", "latest"])
def test_google_publish(repo, fake, tmp_path, monkeypatch, point):
    from review_run import google
    monkeypatch.setenv("GEMINI_WEB_CLI_HOME", str(tmp_path / "u1"))
    row = reserve(repo, fake)
    (tmp_path / "body").write_text(fence(payload(repo, row["manifest"])))
    paths = [Path(p) for p in row["outputs"]]
    latest = repo.review_dir / "latest.meta.json"

    def stop_after(name):
        if name == point:
            raise KeyboardInterrupt

    with monkeypatch.context() as mp:
        link, replace = os.link, os.replace
        def publish(src, dst):
            link(src, dst)
            if dst in paths:
                stop_after(["result", "meta", "check"][paths.index(dst)])
        def swap(src, dst):
            replace(src, dst)
            if dst == latest:
                stop_after("latest")
            if dst.name == "state.json" and json.loads(dst.read_text())["rounds"][-1]["phase"] == "answered":
                stop_after("answered")
        mp.setattr(os, "link", publish)
        mp.setattr(os, "replace", swap)
        with google.locked(repo.review_dir) as lane, pytest.raises(KeyboardInterrupt):
            google.advance(repo, lane, start=True)
    for _ in range(2):
        with google.locked(repo.review_dir) as lane:
            assert google.advance(repo, lane)[0] == 0
            assert lane.state["count"] == 1
    assert latest.read_bytes() == paths[1].read_bytes()
    assert len((tmp_path / "calls").read_text().splitlines()) == 1


@pytest.mark.parametrize("mode", ["dirty", "invalid", "missing", "changed", "collision"])
def test_google_publish_guard(repo, fake, tmp_path, monkeypatch, mode):
    from review_run import google
    monkeypatch.setenv("GEMINI_WEB_CLI_HOME", str(tmp_path / "u1"))
    row = reserve(repo, fake)
    (tmp_path / "body").write_text(fence(payload(repo, row["manifest"])))
    original = google.web.invoke
    def alter(*args):
        obs = original(*args)
        if mode == "dirty":
            (repo.repo_root / "doc.md").write_text("changed")
        elif mode == "collision":
            Path(row["outputs"][1]).write_text("keep")
        elif mode == "changed":
            Path(row["manifest"]["prompt"]).write_text("other")
        else:
            def broken(*a, **kw):
                return subprocess.CompletedProcess([], 1 if mode=="missing" else 0, b"" if mode=="missing" else b"x")
            original_run = subprocess.run
            monkeypatch.setattr(subprocess, "run", lambda argv, **kw:
                broken() if "worktree-digest.py" in str(argv) else original_run(argv, **kw))
        return obs
    monkeypatch.setattr(google.web, "invoke", alter)
    with google.locked(repo.review_dir) as lane:
        rc, info = google.advance(repo, lane, start=True)
        assert rc == 20 and not (repo.review_dir / "latest.meta.json").exists()
        if mode == "collision":
            assert Path(row["outputs"][1]).read_text() == "keep"
        else:
            assert info["error"] == ("worktree_digest_unavailable" if mode in ("invalid", "missing") else "worktree_changed")
            assert not lane.state["count"]


def test_google_publish_abandon(repo, fake, tmp_path, monkeypatch):
    from review_run import google
    monkeypatch.setenv("GEMINI_WEB_CLI_HOME", str(tmp_path / "u1"))
    row = reserve(repo, fake)
    (tmp_path / "control").write_text(json.dumps(failure(8, "RATE_LIMITED", "sent")))
    with google.locked(repo.review_dir) as lane:
        assert google.advance(repo, lane, start=True)[0] == 20
        assert google.advance(repo, lane)[0] == 20
        assert lane.state["pending"] == 1
    replace = os.replace
    def interrupt(src, dst):
        replace(src, dst)
        if dst.name == "state.json" and json.loads(dst.read_text())["pending"] is None:
            raise KeyboardInterrupt
    with monkeypatch.context() as mp:
        mp.setattr(os, "replace", interrupt)
        with google.locked(repo.review_dir) as lane, pytest.raises(KeyboardInterrupt):
            google.advance(repo, lane, abandon=row["req"], reason="stopped")
    with google.locked(repo.review_dir) as lane:
        assert not lane.state["pending"] and lane.state["rounds"][0]["phase"] == "abandoned"
        assert google.advance(repo, lane)[0] == 20
    assert len((tmp_path / "sends").read_text().splitlines()) == 1
