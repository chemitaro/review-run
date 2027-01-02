import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from review_run.config import BILLING_CHOICES, load_user_config  # noqa: E402
from review_run.runner import Candidate, RunConfig, plan_attempts  # noqa: E402


def config(root, **kwargs):
    defaults = dict(
        kind="spec",
        repo_root=root,
        review_dir=root / ".workbench/gemini",
        contract_dir=Path.home() / ".agents/libexec/review-contracts",
        packet_path=root / ".workbench/packet.json",
        campaign_path=None,
        output_path=None,
        provider="google",
        billing="auto",
        model="neon",
        effort=None,
        default_effort="medium",
        provider_models={},
        provider_efforts={},
        fresh=True,
        resume_target=None,
        with_prior=False,
        response_note=None,
        expected_sha=None,
        validate=True,
        claude_cmd="",
        codex_cmd="",
        anthropic_key_env="",
        openai_key_env="",
    )
    return RunConfig(**(defaults | kwargs))


@pytest.mark.parametrize("global_policy", BILLING_CHOICES)
@pytest.mark.parametrize("policy", BILLING_CHOICES)
def test_google_route(tmp_path, global_policy, policy):
    path = tmp_path / "config.toml"
    path.write_text(f'[providers.google]\nmodel="neon"\nbilling="{policy}"')
    user = load_user_config(path)
    cfg = config(
        tmp_path,
        billing=global_policy,
        model=None,
        provider_models=user.provider_models,
        provider_billing=user.provider_billing,
    )
    expected = (
        []
        if "api-only" in (global_policy, policy)
        else [Candidate("google", "subscription", "neon", None, "gemini-web")]
    )
    assert plan_attempts(cfg, {}, {}) == expected
    cfg.provider = "auto"
    assert [c.provider for c in plan_attempts(cfg, {}, {})] == ["anthropic", "openai"] * (
        2 if global_policy == "auto" else 1
    )


@pytest.mark.parametrize(
    "options",
    [dict(model=None), dict(model="other"), dict(effort="low"), dict(validate=False), dict(backend="pi")],
)
def test_google_route_reject(tmp_path, options):
    with pytest.raises(ValueError):
        plan_attempts(config(tmp_path, **options), {}, {})


@pytest.mark.parametrize(
    "text",
    [
        '[defaults]\nprovider="google"',
        *[f'[providers.google]\n{key}="other"' for key in ("backend", "model", "effort", "api_backend")],
    ],
)
def test_google_route_bad_config(tmp_path, text):
    path = tmp_path / "config.toml"
    path.write_text(text)
    with pytest.raises(RuntimeError):
        load_user_config(path)


def git(root, *args):
    return (
        subprocess.check_output(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=root
        )
        .decode()
        .strip()
    )


@pytest.fixture
def repo(tmp_path, monkeypatch):
    from test_prior_obligations_real_contract import setup_review

    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    monkeypatch.setenv("GEMINI_WEB_CLI_HOME", str(tmp_path / "u1"))
    layout = setup_review(tmp_path)
    root = tmp_path / "repo"
    (root / ".gitignore").write_text(".workbench/\n")
    git(root, "add", ".gitignore")
    git(root, "commit", "-qm", "ignore")
    cfg = config(root, contract_dir=Path(os.getenv("REVIEW_CONTRACT_DIR", config(root).contract_dir)))
    cfg.review_dir.mkdir(parents=True)
    (root / ".workbench/campaign.json").write_bytes(layout["campaign"].read_bytes())
    cfg.packet_path.write_text(
        json.dumps(
            dict(
                packet_version=2,
                objective="review",
                private="omit-me",
                documents=[dict(role="spec", path="doc.md")],
            )
        )
    )
    return cfg


@pytest.mark.parametrize("kind", ["spec", "code", "quality-gate"])
def test_google_input(repo, kind):
    from review_run.backends.gemini_web import Stop, approve, collect, preview

    repo.kind = kind
    if kind == "code":
        code_packet(repo)
    if kind == "quality-gate":
        repo.campaign_path = repo.packet_path.with_name("campaign.json")
        repo.packet_path = None
    data = collect(repo)
    assert ("diff.patch" in data.files) == (kind != "spec")
    result = preview(repo, data, {"n": 1})
    m = approve(repo, collect(repo), {"n": 1}, result["sha256"])
    assert "omit-me" not in Path(m["prompt"]).read_text()
    Path(m["files"][-1]["path"]).chmod(0o600)
    Path(m["files"][-1]["path"]).write_text("changed")
    with pytest.raises(Stop):
        approve(repo, collect(repo), {"n": 1}, result["sha256"])


@pytest.mark.parametrize(
    "name,body", [("id_RSA2", b"text"), ("a", b"a\0b"), ("b", b"\xff"), ("a.SECRET", b"text"), ("test.PEM", b"x")]
)
def test_google_snapshot_input_removed(repo, name, body):
    from review_run.backends.gemini_web import Stop, collect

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
def test_google_snapshot_input_paths(repo, path):
    from review_run.backends.gemini_web import Stop, collect

    (repo.repo_root / ".workbench/doc.link").symlink_to(repo.repo_root / "doc.md")
    repo.response_note = repo.repo_root / ".workbench" / path
    with pytest.raises(Stop):
        collect(repo)


def test_google_input_note(repo):
    from review_run.backends.gemini_web import Stop, approve, collect, preview

    note = repo.review_dir / "review-response.md"
    note.write_text("first")
    token = preview(repo, collect(repo), {})["sha256"]
    note.write_text("second")
    with pytest.raises(Stop):
        approve(repo, collect(repo), {}, token)


@pytest.mark.parametrize("kind", ["spec", "code", "quality-gate"])
def test_google_prior(repo, kind, tmp_path):
    from test_prior_obligations_real_contract import prior_result

    from review_run.backends.gemini_web import Stop, collect, digest
    from review_run.google import prior

    repo.kind = kind
    if kind == "code":
        code_packet(repo)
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
    meta = dict(
        kind=kind,
        round=1,
        reviewed_sha=head,
        output_path=str(out),
        validation_exit_code=10,
        request_id="req",
        provider="google",
        backend="gemini-web",
    )
    check = dict(valid=True, reviewed_sha=head, kind=kind, status="fail")
    paths = [out, out.with_suffix(".meta.json"), out.with_suffix(".check.json")]
    hashes = []
    for path, value in zip(paths, (result, meta, check)):
        path.write_text(json.dumps(value))
        hashes.append(digest(path.read_bytes()))
    latest = repo.review_dir / "latest.meta.json"
    latest.write_bytes(paths[1].read_bytes())
    state.update(
        latest=1,
        rounds=[
            dict(req="req", head=head, outputs=list(map(str, paths)), hashes=hashes, phase="committed", exit=10),
            dict(phase="invalid"),
        ],
    )
    obligations = prior(repo, state, data)["obligations"]
    if gate:
        assert {o["kind"] for o in obligations} == {
            "finding",
            "unresolved_item",
            "incomplete_perspective",
            "unreviewed_area",
        }
    else:
        assert [o["obligation_id"] for o in obligations] == ["r1-f1", "r1-f2"]
    for p in [latest, *paths]:
        raw = p.read_bytes()
        p.unlink()
        with pytest.raises(Stop):
            prior(repo, state, data)
        p.write_bytes(raw)


def test_google_reserve(repo, monkeypatch, tmp_path):
    from review_run.google import Stop, locked, prepare

    repo.gemini_cmd = sys.executable
    monkeypatch.setenv("GEMINI_WEB_CLI_HOME", str(tmp_path / "u1"))
    repo.preview = True
    with locked(repo.review_dir) as series:
        result = prepare(repo, series)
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
    with locked(repo.review_dir) as series:
        row = prepare(repo, series)
        assert row["turn"] == 1 and row["conv"] is None and row["req"].endswith("-spec-r1-google")
    with locked(repo.review_dir) as series:
        assert series.state["pending"] == 1
        for repo.output_path in (None, repo.review_dir / "custom.json"):
            with pytest.raises(Stop) as error:
                prepare(repo, series)
            assert error.value.code == 20
    (repo.review_dir / "state.json").unlink()
    with pytest.raises(Stop):
        with locked(repo.review_dir):
            pass


@pytest.mark.parametrize(
    "target,turn,expected",
    [("latest", 1, 2), ("conv", 2, 3), ("wrong", 1, None), ("latest", 3, None), (None, 3, 1)],
)
def test_google_reserve_position(target, turn, expected):
    from review_run.google import Stop, position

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
    return dict(
        cmd=[str(fake)],
        home=str(tmp_path),
        req="test",
        conv=None,
        turn=1,
        request_hash=request_hash(path.read_text(), None, 1),
        manifest=dict(prompt=str(path)),
        record=str(tmp_path / "requests" / sha256(b"test").hexdigest()[:16]),
    )


def test_google_transport(reservation):
    from review_run.backends.gemini_web import invoke, request_hash

    assert request_hash('日"本\n語', None, 1) == "a88698f8d67302cdca92566a8c044f9999aed81aa9a8078ae130a562d2893dc9"
    for op in ("run", "status", "recover"):
        obs = invoke(reservation, op)
        assert obs["answer"] == "日😀" and obs["replayed"] == (op == "recover")


@pytest.mark.parametrize("usage,assessment,line", [
    ("matched", "match", "Neon High"), ("unavailable", "unknown", "New Model")
])
def test_google_task_model_report(repo, cli, tmp_path, usage, assessment, line):
    args, _ = ready(repo, cli, tmp_path)
    (tmp_path / "control").write_text(json.dumps({
        "model.usage": usage, "model.observed": line, "model.assessment": assessment,
    }))
    result = cli(*args)
    assert result["usage"] == usage and result["observed"] == line
    assert result["attempts"][-1]["model_report"]["assessment"] == assessment


@pytest.mark.parametrize(
    "key,value",
    [
        ("schema", True),
        ("req", "other"),
        ("kind", "chat"),
        ("turn.version", 1),
        ("turn.target_conv", "x"),
        ("turn.index", True),
        ("turn.request_hash", "0" * 64),
        ("turn.required_tool", None),
        ("turn.mentions", [dict(tool=False, text="@Desktop Commander")]),
        ("turn.baseline.user_queries", False),
        ("turn.baseline.model_responses", 1),
        ("turn.baseline.prefix_sha256", "0" * 64),
        ("conv", "a/b"),
        ("model.requested", "other"),
        ("model.selected", None),
        ("model.usage", "mismatched"),
        ("model.usage", "unknown"),
        ("model.assessment", "mismatch"),
        ("model.assessment", "other"),
        ("model.reason", "other"),
        ("model.observed", 42),
        ("record", "/other"),
        ("run", ".."),
        ("answer.path", "/dev/null"),
        ("answer.chars", 3),
        ("answer.sha256", "0" * 64),
        ("answer.out", "/tmp"),
        ("status", "dry_run_completed"),
        ("ok", 1),
        ("replayed", 1),
        ("mentions", []),
        ("code", False),
    ],
)
def test_google_transport_invalid(reservation, key, value, tmp_path):
    from review_run.backends.gemini_web import Stop, invoke

    (tmp_path / "control").write_text(json.dumps({key: value}))
    with pytest.raises(Stop):
        invoke(reservation, "run")


def failure(code, error, sent):
    return dict(
        code=code,
        error=dict(code=error, message="hidden", phase=None),
        sent=sent,
        ok=False,
        status="aborted" if code == 13 else "failed",
        answer=None,
        conv="ABC_1" if sent == "sent" else None,
    )


@pytest.mark.parametrize(
    "code,error,sent",
    [
        (2, "INVALID_ARGUMENT", "not_sent"),
        (3, "LOGIN_REQUIRED", "not_sent"),
        (4, "UI_CONTRACT_MISMATCH", "not_sent"),
        (5, "MODEL_UNAVAILABLE", "not_sent"),
        (6, "SUBMISSION_UNCONFIRMED", "unknown"),
        (7, "DEADLINE_EXCEEDED", "sent"),
        (8, "RATE_LIMITED", "sent"),
        (9, "REQUEST_IN_PROGRESS", "unknown"),
        (10, "ANSWER_EXTRACTION_FAILED", "sent"),
        (11, "MODEL_MISMATCH", "sent"),
        (12, "INTERNAL_ERROR", "unknown"),
        (13, "ABORTED", "unknown"),
    ],
)
def test_google_transport_failure(reservation, tmp_path, code, error, sent):
    from review_run.backends.gemini_web import invoke

    (tmp_path / "control").write_text(json.dumps(failure(code, error, sent)))
    for op in ("run", "status"):
        obs = invoke(reservation, op)
        assert obs["code"] == code and obs["sent"] == sent and obs["answer"] is None


@pytest.mark.parametrize("key,value", [("answer.sha256", "0" * 64), ("answer.chars", 99)])
def test_mismatch_checks_answer(reservation, tmp_path, key, value):
    from review_run.backends.gemini_web import Stop, invoke

    control = failure(11, "MODEL_MISMATCH", "sent")
    del control["answer"]
    control[key] = value
    (tmp_path / "control").write_text(json.dumps(control))
    with pytest.raises(Stop):
        invoke(reservation, "run")


def payload(cfg, m, fail=False):
    from test_prior_obligations_real_contract import prior_result

    kind = cfg.kind
    gate = kind == "quality-gate"
    current = m["fixed"]["tree"]["head"]
    result = dict(
        reviewed_sha=current,
        findings=[],
        review_status="fail" if fail else "pass",
        review_status_reason="tested",
        overall_confidence_score=1,
    )
    issue = dict(title="[P1] issue", body="broken", confidence_score=1, priority=1)
    if kind == "spec":
        result["review_scope_summary"] = "scope"
        issue["artifact_location"] = dict(repository_relative_path="doc.md", section_or_line="1")
    elif kind == "code":
        result.update(
            overall_correctness="patch is incorrect" if fail else "patch is correct", overall_explanation="review"
        )
        issue["code_location"] = dict(repository_relative_path="doc.md", line_range=dict(start=1, end=1))
    else:
        result = prior_result(cfg.repo_root, fail)
        result["reviewed_sha"] = current
    if not gate and fail:
        result["findings"].append(issue)
    reads = []
    for f in m["files"]:
        lines = Path(f["path"]).read_bytes().decode().split("\n")
        reads.append(dict(id=f["id"], first=lines[f.get("first_line", 1) - 1],
                          last=lines[f.get("last_line", len(lines)) - 1]))
    dispositions = []
    for o in m["candidate"]["prior"]["obligations"]:
        d = dict(obligation_id=o["obligation_id"], kind=o["kind"], status="closed", evidence="fixed " + current)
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
    with locked(cfg.review_dir) as series:
        cfg.approve_input = prepare(cfg, series)["sha256"]
        cfg.preview = False
        return prepare(cfg, series)


def test_google_answer(repo, fake):
    from review_run.google import Stop, validate

    row = reserve(repo, fake)
    for fail in [False, True]:
        obj = payload(repo, row["manifest"], fail)
        raw = fence(obj)
        assert validate(repo, row, raw)[0] == (10 if fail else 0)
    for bad in [
        "",
        raw + raw,
        raw[:-1],
        raw + "extra",
        fence(dict(obj, read_errors=["short"])),
        fence(dict(obj, reads=[])),
        fence(dict(obj, reads=obj["reads"] * 2)),
        fence(dict(obj, result=dict(obj["result"], reviewed_sha="1" * 40))),
        fence(dict(obj, reads=[dict(obj["reads"][0], first="old")])),
    ]:
        with pytest.raises(Stop):
            validate(repo, row, bad)


@pytest.mark.parametrize("kind", ["spec", "code"])
@pytest.mark.parametrize("fail", [False, True])
def test_google_real_contract_missing_score(repo, cli, tmp_path, kind, fail):
    repo.kind = kind
    if kind == "code":
        code_packet(repo)
    preview = cli("--preview")
    assert "result に overall_confidence_score（0から1の数値）" in Path(preview["prompt"]).read_text()
    obj = payload(repo, json.loads(Path(preview["manifest"]).read_text()), fail)
    del obj["result"]["overall_confidence_score"]
    (tmp_path / "body").write_text(fence(obj))
    rc = 10 if fail else 0
    info = cli("--approve-input", preview["sha256"], rc=rc)
    assert info["validated"] is True and info["validation_exit_code"] == rc
    assert [w["code"] for w in info["warnings"]] == ["missing_overall_confidence_score"]
    assert json.loads(Path(info["output_path"]).read_text()) == obj["result"]
    for path in (info["meta_path"], info["check_path"], repo.review_dir / "latest.meta.json"):
        assert json.loads(Path(path).read_text())["warnings"] == info["warnings"]
    assert cli("recover", rc=rc)["warnings"] == info["warnings"]


@pytest.mark.parametrize("kind", ["spec", "code"])
def test_google_answer_missing_score_only(repo, fake, kind):
    from review_run.google import Stop, validate

    repo.kind = kind
    if kind == "code":
        code_packet(repo)
    row = reserve(repo, fake)
    obj = payload(repo, row["manifest"], True)
    assert "warnings" not in validate(repo, row, fence(obj))[2]
    result = obj["result"]
    bare = {k: v for k, v in result.items() if k != "overall_confidence_score"}
    bad = [{k: v for k, v in r.items() if k != key} for r in (result, bare) for key in bare]
    bad += [dict(result, overall_confidence_score=v) for v in (None, "1", 2, True)]
    bad += [dict(bare, extra=1), dict(bare, review_status="pass"), dict(bare, reviewed_sha="1" * 40)]
    finding = {k: v for k, v in result["findings"][0].items() if k != "confidence_score"}
    bad.append(dict(bare, findings=[finding]))
    for value in bad:
        with pytest.raises(Stop):
            validate(repo, row, fence(dict(obj, result=value)))


@pytest.mark.parametrize("kind", ["spec", "code"])
def test_google_real_contract_null_pass_reason(repo, cli, tmp_path, kind):
    repo.kind = kind
    if kind == "code":
        code_packet(repo)
    preview = cli("--preview")
    assert "review_status_reason は合格でも理由を文字列で書く" in Path(preview["prompt"]).read_text()
    obj = payload(repo, json.loads(Path(preview["manifest"]).read_text()))
    obj["result"]["review_status_reason"] = None
    (tmp_path / "body").write_text(fence(obj))
    info = cli("--approve-input", preview["sha256"])
    assert info["validated"] is True
    assert [w["code"] for w in info["warnings"]] == ["corrected_null_review_status_reason"]
    result = json.loads(Path(info["output_path"]).read_text())
    reason = result.pop("review_status_reason")
    assert "review-run" in reason and "null" in reason
    del obj["result"]["review_status_reason"]
    assert result == obj["result"]
    for path in (info["meta_path"], info["check_path"]):
        assert json.loads(Path(path).read_text())["warnings"] == info["warnings"]
    assert cli("recover")["warnings"] == info["warnings"]


@pytest.mark.parametrize("kind", ["spec", "code"])
def test_google_answer_null_reason_still_rejected(repo, fake, kind):
    from review_run.google import Stop, validate

    repo.kind = kind
    if kind == "code":
        code_packet(repo)
    row = reserve(repo, fake)
    good = payload(repo, row["manifest"])
    text = "overall_explanation" if kind == "code" else "review_scope_summary"
    null = dict(good["result"], review_status_reason=None)
    finding = dict(payload(repo, row["manifest"], True)["result"]["findings"][0], priority=2)
    bad = [
        dict(payload(repo, row["manifest"], True)["result"], review_status_reason=None),
        dict(null, findings=[finding]),
        dict(null, review_status="fail"),
        dict(null, **{text: "一部のファイルは未確認"}),
        dict(null, **{text: "Two files were not reviewed"}),
        dict(null, **{text: None}),
        dict(null, reviewed_sha="1" * 40),
        dict(good["result"], review_status_reason=""),
        dict(good["result"], review_status_reason=0),
        {k: v for k, v in good["result"].items() if k != "review_status_reason"},
    ]
    if kind == "code":
        bad.append(dict(null, overall_correctness="patch is incorrect"))
    for value in bad:
        with pytest.raises(Stop, match="validation_failed"):
            validate(repo, row, fence(dict(good, result=value)))
    with pytest.raises(Stop, match="read_incomplete"):
        validate(repo, row, fence(dict(good, result=null, reads=[])))
    both = {k: v for k, v in null.items() if k != "overall_confidence_score"}
    assert [w["code"] for w in validate(repo, row, fence(dict(good, result=both)))[2]["warnings"]] == [
        "missing_overall_confidence_score", "corrected_null_review_status_reason"]


@pytest.mark.parametrize("change,errors", [
    (dict(review_status_reason=None, review_status="fail"), [dict(field="review_status_reason", problem="type")]),
    (dict(review_scope_summary=None, sentinel_key="x"), [
        dict(field="review_scope_summary", problem="type"), dict(field="", problem="unexpected")]),
    (dict(review_status="sentinel words"), [dict(field="review_status", problem="value")]),
    (dict(overall_confidence_score=7), [dict(field="overall_confidence_score", problem="range")]),
    (dict(reviewed_sha="1" * 40), [dict(field="reviewed_sha", problem="mismatch")]),
    ("missing", [dict(field="review_status", problem="missing")]),
])
def test_google_real_contract_validation_diagnostic(repo, cli, tmp_path, change, errors):
    preview = cli("--preview")
    obj = payload(repo, json.loads(Path(preview["manifest"]).read_text()))
    if change == "missing":
        del obj["result"]["review_status"]
    else:
        obj["result"].update(change)
    (tmp_path / "body").write_text(fence(obj))
    info = cli("--approve-input", preview["sha256"], rc=20)
    assert info["error"] == "validation_failed" and info["validated_count"] == 0
    found = info["diagnostic"]
    assert found["check"] == "validation" and found["source"] == "result"
    assert sorted(map(str, found["errors"])) == sorted(map(str, errors))
    saved = Path(info["failed_run"]).read_text()
    assert json.loads(saved)["diagnostic"] == found
    assert "sentinel" not in saved and "sentinel" not in json.dumps(info)


def test_google_real_contract_gate_validation_diagnostic(repo, cli, tmp_path):
    repo.kind = "quality-gate"
    repo.campaign_path, repo.packet_path = repo.packet_path.with_name("campaign.json"), None
    preview = cli("--preview")
    obj = payload(repo, json.loads(Path(preview["manifest"]).read_text()))
    obj["result"]["unreviewed_areas"] = ["sentinel words"]
    (tmp_path / "body").write_text(fence(obj))
    info = cli("--approve-input", preview["sha256"], rc=20)
    assert info["diagnostic"]["errors"] == [dict(field="coverage_complete", problem="contradiction")]
    assert "sentinel" not in Path(info["failed_run"]).read_text()


def use_kind(repo, kind):
    repo.kind = kind
    if kind == "code":
        code_packet(repo)
    elif kind == "quality-gate":
        repo.campaign_path, repo.packet_path = repo.packet_path.with_name("campaign.json"), None


def shown_examples(prompt):
    """Read the example entries back from the text that Gemini receives."""
    return {name: json.loads(raw) for name, raw in re.findall(r"^見本 result\.(\w+)\[\]: (.+)$", prompt, re.M)}


@pytest.mark.parametrize("kind", ["spec", "code", "quality-gate"])
def test_google_real_contract_example(repo, kind, monkeypatch):
    from review_run.backends.gemini_web import collect, preview
    from review_run.contracts import schema_path_for

    use_kind(repo, kind)
    prompt = Path(preview(repo, collect(repo), {"n": 1})["prompt"]).read_text()
    assert "{example}" not in prompt
    tail = prompt.split('今回の依頼は次の JSON。\n')[1].split('\n', 1)[1]
    shown = shown_examples(tail)
    assert list(shown) == (["findings", "perspectives"] if kind == "quality-gate" else ["findings"])
    monkeypatch.syspath_prepend(str(repo.contract_dir))
    from schema_subset import validate as check

    schema = json.loads(schema_path_for(repo.contract_dir, kind).read_text())

    assert "result 必須欄: " + ", ".join(schema["required"]) in tail
    if kind == "quality-gate":
        assert "perspectives[].status は complete / incomplete のみ。pass は不可" in tail
        fields = schema["properties"]["prior_obligation_dispositions"]["items"]["required"]
        assert "prior_obligation_dispositions[]: " + ", ".join(fields) in tail

    def same_fields(node, value):
        if "$ref" in node:
            node = schema["$defs"][node["$ref"].rsplit("/", 1)[1]]
        if isinstance(value, dict):
            assert value.keys() == node["properties"].keys() == set(node["required"])
            for key, item in value.items():
                same_fields(node["properties"][key], item)

    for name, item in shown.items():
        node = schema["properties"][name]["items"]
        assert check(item, dict(node, **{"$defs": schema.get("$defs", {})})) == []
        same_fields(node, item)


@pytest.mark.parametrize("kind", ["spec", "code", "quality-gate"])
def test_google_answer_copied_example(repo, fake, kind):
    from review_run.google import Stop, validate

    use_kind(repo, kind)
    row = reserve(repo, fake)
    shown = shown_examples(Path(row["manifest"]["prompt"]).read_text())
    obj = payload(repo, row["manifest"])
    real = payload(repo, row["manifest"], True)["result"]["findings"][0]
    assert validate(repo, row, fence(obj))[0] == 0

    def rejected(change, field):
        with pytest.raises(Stop) as error:
            validate(repo, row, fence(dict(obj, result=dict(obj["result"], **change))))
        assert str(error.value) == "validation_failed"
        assert error.value.diagnostic == dict(
            check="validation", source="result", errors=[dict(field=field, problem="example")])

    copied = shown["findings"]
    texts = [k for k, v in copied.items() if isinstance(v, str) and k != "severity"]
    low = dict(real, severity="P2") if kind == "quality-gate" else dict(real, priority=2, title="[P2] issue")
    if kind == "quality-gate":
        active = [p["id"] for p in obj["result"]["perspectives"]]
        texts.remove("perspective")  # The contract itself allows only an active perspective here.
        low["perspective"] = active[0]
        perspectives = [dict(p) for p in obj["result"]["perspectives"]]
        perspectives[1]["summary"] = shown["perspectives"]["summary"]
        rejected(dict(perspectives=perspectives), "perspectives[1].summary")
        moved = dict(low, location=copied["location"].rsplit(":", 1)[0] + ":77")
        rejected(dict(findings=[moved]), "findings[0].location")
    else:
        place = next(k for k in copied if k.endswith("_location"))
        path = dict(low[place], repository_relative_path=copied[place]["repository_relative_path"])
        rejected(dict(findings=[dict(low, **{place: path})]), f"findings[0].{place}.repository_relative_path")
    assert validate(repo, row, fence(dict(obj, result=dict(obj["result"], findings=[low]))))[0] == 0
    for key in texts:
        rejected(dict(findings=[dict(low, **{key: copied[key]})]), f"findings[0].{key}")
    if kind != "quality-gate":
        other = dict(low, priority=3, title="[P3] " + copied["title"].split("] ", 1)[1])
        rejected(dict(findings=[other]), "findings[0].title")


def misnamed(item, right, wrong):
    return {wrong if key == right else key: value for key, value in item.items()}


def test_google_real_contract_code_field_name(repo, cli, tmp_path):
    use_kind(repo, "code")
    preview = cli("--preview")
    obj = payload(repo, json.loads(Path(preview["manifest"]).read_text()), True)
    right = json.loads(json.dumps(obj["result"]))
    place = obj["result"]["findings"][0]
    place["code_location"] = misnamed(place["code_location"], "repository_relative_path", "absolute_file_path")
    (tmp_path / "body").write_text(fence(obj))
    info = cli("--approve-input", preview["sha256"], rc=10)
    warning, = info["warnings"]
    assert warning["code"] == "corrected_field_name"
    assert warning["items"] == [
        {"field": "findings[0].code_location", "from": "absolute_file_path", "to": "repository_relative_path"}]
    assert json.loads(Path(info["output_path"]).read_text()) == right
    for path in (info["meta_path"], info["check_path"]):
        assert json.loads(Path(path).read_text())["warnings"] == info["warnings"]
    assert cli("recover", rc=10)["warnings"] == info["warnings"]


@pytest.mark.parametrize("wrong", ["perspective", "name"])
def test_google_real_contract_gate_field_name(repo, cli, tmp_path, wrong):
    use_kind(repo, "quality-gate")
    preview = cli("--preview")
    obj = payload(repo, json.loads(Path(preview["manifest"]).read_text()))
    right = json.loads(json.dumps(obj["result"]))
    obj["result"]["perspectives"] = [misnamed(p, "id", wrong) for p in obj["result"]["perspectives"]]
    (tmp_path / "body").write_text(fence(obj))
    info = cli("--approve-input", preview["sha256"])
    warning, = info["warnings"]
    assert warning["items"] == [{"field": f"perspectives[{i}]", "from": wrong, "to": "id"} for i in (0, 1)]
    assert json.loads(Path(info["output_path"]).read_text()) == right


@pytest.mark.parametrize("change", [
    dict(path="missing.py"), dict(path="/doc.md"), dict(path="./doc.md"), dict(path="diff.patch"), dict(path=None),
    dict(path=["doc.md"]), dict(name="file_path"), dict(extra=dict(note="x")), dict(both=True), dict(drop="line_range"),
])
def test_google_answer_code_field_name_still_rejected(repo, fake, change):
    from review_run.google import Stop, validate

    use_kind(repo, "code")
    row = reserve(repo, fake)
    obj = payload(repo, row["manifest"], True)
    finding = obj["result"]["findings"][0]
    good = finding["code_location"]
    place = misnamed(good, "repository_relative_path", change.get("name", "absolute_file_path"))
    if "path" in change:
        place["absolute_file_path"] = change["path"]
    if change.get("both"):
        place["repository_relative_path"] = "doc.md"
    place.pop(change.get("drop"), None)
    finding["code_location"] = dict(place, **change.get("extra", {}))
    with pytest.raises(Stop) as error:
        validate(repo, row, fence(obj))
    assert str(error.value) == "validation_failed"


def test_google_answer_gate_field_name_still_rejected(repo, fake):
    from review_run.google import Stop, validate

    use_kind(repo, "quality-gate")
    row = reserve(repo, fake)
    obj = payload(repo, row["manifest"])
    first, second = obj["result"]["perspectives"]
    severity = misnamed(obj["result"]["findings"][0], "severity", "priority")
    for change in (
        dict(perspectives=[dict(misnamed(first, "id", "name"), name="Functional correctness"), second]),
        dict(perspectives=[misnamed(second, "id", "name"), misnamed(first, "id", "name")]),
        dict(perspectives=[misnamed(misnamed(first, "id", "name"), "status", "coverage"), second]),
        dict(perspectives=[dict(misnamed(first, "id", "name"), finding_ids=[]), second]),
        dict(perspectives=[misnamed(first, "id", "name"), second, misnamed(second, "id", "name")]),
        dict(perspectives=[None, second]),
        dict(perspectives=None),
        dict(findings=[severity]),
    ):
        with pytest.raises(Stop) as error:
            validate(repo, row, fence(dict(obj, result=dict(obj["result"], **change))))
        assert str(error.value) in ("validation_failed", "invalid_answer")


def test_google_answer_field_name_keeps_unchanged_blocker(repo, fake):
    """A wrong name must not hide that a closed finding came back unchanged."""
    from review_run.google import Stop, validate

    use_kind(repo, "code")
    row = reserve(repo, fake)
    finding = payload(repo, row["manifest"], True)["result"]["findings"][0]
    row["prior"]["obligations"] = [dict(obligation_id="r1-f1", kind="finding", value=finding)]
    row["manifest"]["candidate"]["prior"] = row["prior"]
    obj = payload(repo, row["manifest"], True)
    place = obj["result"]["findings"][0]
    place["code_location"] = misnamed(place["code_location"], "repository_relative_path", "absolute_file_path")
    with pytest.raises(Stop) as error:
        validate(repo, row, fence(obj))
    assert str(error.value) == "unchanged_blocker"


@pytest.mark.parametrize("kind", ["spec", "code"])
def test_google_answer_dispositions(repo, fake, kind):
    from review_run.google import Stop, validate

    repo.kind = kind
    if kind == "code":
        code_packet(repo)
    row = reserve(repo, fake)
    obj = payload(repo, row["manifest"], True)
    finding = obj["result"]["findings"][0]
    row["prior"]["obligations"] = [dict(obligation_id=f"r1-f{i}", kind="finding", value=finding) for i in (1, 2)]
    row["manifest"]["candidate"]["prior"] = row["prior"]
    a, b = payload(repo, row["manifest"])["dispositions"]
    opened = dict(a, status="still_open", current_index=0)
    wrong = dict(opened, kind=kind)
    for ds in [
        [wrong, {k: v for k, v in b.items() if k != "kind"}],
        [wrong, dict(b, kind=None)],
        [wrong, dict(b, kind=1)],
        [wrong, dict(b, obligation_id="unknown")],
        [],
        [dict(a, kind=kind), b],
        [wrong],
        [wrong, wrong],
        [b, wrong],
        [wrong, dict(b, evidence=" ")],
        [wrong, dict(b, status="bad")],
        [wrong, dict(b, current_index=0)],
        [wrong, dict(b, status="still_open", current_index=0)],
        [dict(wrong, current_index=True), b],
        [dict(wrong, current_index=-1), b],
    ]:
        with pytest.raises(Stop):
            validate(repo, row, fence(dict(obj, dispositions=ds)))
    mixed = dict(obj, result=obj["result"].copy(), dispositions=[wrong, dict(b, kind="other")])
    code, normalized, check = validate(repo, row, fence(mixed))
    assert code == 10
    assert normalized["dispositions"] == [opened, b]
    assert [w["code"] for w in check["warnings"]] == ["corrected_disposition_kind"]
    del mixed["result"]["overall_confidence_score"]
    assert [w["code"] for w in validate(repo, row, fence(mixed))[2]["warnings"]] == [
        "missing_overall_confidence_score",
        "corrected_disposition_kind",
    ]
    for status in ("closed", "disproved", "superseded"):
        assert validate(repo, row, fence(dict(obj, dispositions=[opened, dict(b, status=status)])))[0] == 10


@pytest.mark.parametrize("point", ["answered", "result", "meta", "check", "latest"])
def test_google_snapshot_recover_publish(repo, fake, tmp_path, monkeypatch, point):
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
        with google.locked(repo.review_dir) as series, pytest.raises(KeyboardInterrupt):
            google.advance(repo, series, start=True)
    (repo.repo_root / "doc.md").write_text("moved")
    for _ in range(2):
        with google.locked(repo.review_dir) as series:
            assert google.advance(repo, series)[0] == 0
            assert series.state["count"] == 1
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
            Path(row["manifest"]["prompt"]).chmod(0o600)
            Path(row["manifest"]["prompt"]).write_text("other")
        else:

            def broken(*a, **kw):
                return subprocess.CompletedProcess(
                    [], 1 if mode == "missing" else 0, b"" if mode == "missing" else b"x"
                )

            original_run = subprocess.run
            monkeypatch.setattr(
                subprocess,
                "run",
                lambda argv, **kw: broken() if "worktree-digest.py" in str(argv) else original_run(argv, **kw),
            )
        return obs

    monkeypatch.setattr(google.web, "invoke", alter)
    with google.locked(repo.review_dir) as series:
        rc, info = google.advance(repo, series, start=True)
        if mode in ("dirty", "invalid", "missing"):
            assert rc == 0 and info["reviewed_sha"] == row["head"]
            return
        assert rc == 20 and not (repo.review_dir / "latest.meta.json").exists()
        if mode == "collision":
            assert Path(row["outputs"][1]).read_text() == "keep"
        else:
            assert info["error"] == "worktree_changed"
            assert not series.state["count"]


def test_google_publish_abandon(repo, fake, tmp_path, monkeypatch):
    from review_run import google

    monkeypatch.setenv("GEMINI_WEB_CLI_HOME", str(tmp_path / "u1"))
    row = reserve(repo, fake)
    (tmp_path / "control").write_text(json.dumps(failure(8, "RATE_LIMITED", "sent")))
    with google.locked(repo.review_dir) as series:
        assert google.advance(repo, series, start=True)[0] == 20
        assert google.advance(repo, series)[0] == 20
        assert series.state["pending"] == 1
    replace = os.replace

    def interrupt(src, dst):
        replace(src, dst)
        if dst.name == "state.json" and json.loads(dst.read_text())["pending"] is None:
            raise KeyboardInterrupt

    with monkeypatch.context() as mp:
        mp.setattr(os, "replace", interrupt)
        with google.locked(repo.review_dir) as series, pytest.raises(KeyboardInterrupt):
            google.advance(repo, series, abandon=row["req"], reason="stopped")
    with google.locked(repo.review_dir) as series:
        assert not series.state["pending"] and series.state["rounds"][0]["phase"] == "abandoned"
        assert google.advance(repo, series)[0] == 20
    assert len((tmp_path / "sends").read_text().splitlines()) == 1


@pytest.fixture
def cli(repo, fake, monkeypatch, tmp_path, capsys):
    from review_run.cli import main

    monkeypatch.setenv("GEMINI_WEB_CLI_HOME", str(tmp_path / "u1"))
    monkeypatch.setenv("REVIEW_RUN_CONFIG", str(tmp_path / "unused"))
    monkeypatch.setenv("USE_WORKBENCH_SCRIPT", str(tmp_path / "missing"))

    def call(*args, rc=0):
        cmd = ["--repo", str(repo.repo_root), "--review-dir", str(repo.review_dir)]
        if args and args[0] == "recover":
            cmd = ["recover", *cmd, *args[1:]]
        else:
            source = (
                ["--campaign", str(repo.campaign_path)]
                if repo.campaign_path
                else ["--packet", str(repo.packet_path)]
            )
            cmd = [
                "run",
                *cmd,
                "--kind",
                repo.kind,
                "--provider",
                "google",
                "--model",
                "neon",
                "--gemini-cmd",
                str(fake),
                *source,
                *args,
            ]
        result = main(cmd)
        info = json.loads(capsys.readouterr().out)
        assert result == rc, info
        return info

    return call


@pytest.mark.parametrize("kind", ["spec", "code", "quality-gate"])
@pytest.mark.parametrize("custom", [False, True])
def test_google_real_contract(repo, cli, tmp_path, kind, custom):
    repo.kind = kind
    if kind == "code":
        code_packet(repo)
    if kind == "quality-gate":
        repo.campaign_path = repo.packet_path.with_name("campaign.json")
        repo.packet_path = None
    for i, rc in enumerate([10, 20, 0], 1):
        args = ["--resume"] if i > 1 else []
        if custom:
            args += ["--output", str(repo.review_dir / f"custom-{i}.json")]
        preview = cli("--preview", *args)
        prompt = Path(preview["prompt"]).read_text()
        assert "一覧順に1件ずつ" in prompt and "応答を待" in prompt
        assert "並列・一括" in prompt
        assert "全 id" in prompt and "両端" in prompt
        assert "不足した写しだけ" in prompt and "同じ turn 内で各1回だけ" in prompt
        assert "読み直し後も残る不足" in prompt
        m = json.loads(Path(preview["manifest"]).read_text())
        obj = payload(repo, m, i == 1)
        if i == 2:
            obj["read_errors"] = ["incomplete"]
        if i > 1:
            assert m["candidate"]["prior"]["round"] == 1
            assert len(m["candidate"]["prior"]["obligations"]) == (4 if kind == "quality-gate" else 1)
        (tmp_path / "body").write_text(fence(obj))
        info = cli("--approve-input", preview["sha256"], *args, rc=rc)
        if i == 2:
            assert info["error"] == "read_incomplete" and Path(info["failed_run"]).exists()
        else:
            assert info["turn"] == i and info["validated_count"] == (1 if i == 1 else 2)
        assert json.loads((repo.review_dir / "latest.meta.json").read_text())["round"] == (3 if i == 3 else 1)
    assert cli("recover")["validated_count"] == 2
    cli("--preview", "--resume", rc=64)
    assert len((tmp_path / "sends").read_text().splitlines()) == 3


@pytest.mark.parametrize("recovered", [True, False])
def test_google_real_contract_missing_reads(repo, cli, tmp_path, recovered):
    code_packet(repo)
    preview = cli("--preview")
    manifest = json.loads(Path(preview["manifest"]).read_text())
    obj = payload(repo, manifest)
    # Simulate an unread first file and a truncated last file in the same turn.
    reads = obj["reads"]
    assert len(reads) >= 3
    first_pass = {r["id"]: r for r in reads[1:-1]}
    first_pass[reads[-1]["id"]] = dict(reads[-1], last=None)
    missing = [r for r in reads if not first_pass.get(r["id"], {}).get("last")]
    for item in missing:
        if not recovered and item is reads[-1]:
            obj["read_errors"].append(dict(id=item["id"], reason="timeout"))
            del first_pass[item["id"]]
        else:
            first_pass[item["id"]] = item
    obj["reads"] = [first_pass[i] for i in sorted(first_pass)]
    (tmp_path / "body").write_text(fence(obj))
    info = cli("--approve-input", preview["sha256"], rc=0 if recovered else 20)
    if recovered:
        assert info["turn"] == info["validated_count"] == 1
    else:
        assert info["error"] == "read_incomplete" and not info["recoverable"]
        assert info["validated_count"] == 0 and not (repo.review_dir / "latest.meta.json").exists()
        assert cli("recover", rc=20) == info
    assert len((tmp_path / "calls").read_text().splitlines()) == 1
    assert len((tmp_path / "sends").read_text().splitlines()) == 1


def ready(repo, cli, tmp_path, *args, fail=False):
    preview = cli("--preview", *args)
    m = json.loads(Path(preview["manifest"]).read_text())
    (tmp_path / "body").write_text(fence(payload(repo, m, fail)))
    return ["--approve-input", preview["sha256"], *args], m


def test_pin_replace_matches_google_round_after_unpublished_answer(repo, cli, tmp_path, capsys):
    from review_run.cli import main

    first = repo.review_dir / "round-1.json"
    packet = json.loads(repo.packet_path.read_text())
    packet["output_path"] = str(first)
    repo.packet_path.write_text(json.dumps(packet))
    args, manifest = ready(repo, cli, tmp_path)
    answer = payload(repo, manifest)
    answer["read_errors"] = ["incomplete"]
    (tmp_path / "body").write_text(fence(answer))
    assert cli(*args, rc=20)["error"] == "read_incomplete"
    assert not first.exists()
    ledger = repo.review_dir / "state.json"
    before = ledger.read_bytes()

    assert main(["pin", "--repo", str(repo.repo_root), "--packet", str(repo.packet_path),
                 "--doc", "spec=doc.md", "--replace"]) == 0, capsys.readouterr()
    capsys.readouterr()
    assert ledger.read_bytes() == before
    assert json.loads(repo.packet_path.read_text())["output_path"] == str(repo.review_dir / "round-2.json")
    preview = cli("--preview", "--resume")
    assert json.loads(Path(preview["manifest"]).read_text())["candidate"]["n"] == 2


@pytest.mark.parametrize("kind", ["spec", "code", "quality-gate"])
def test_google_real_contract_skill_inputs(repo, cli, tmp_path, kind):
    repo.kind = kind
    if kind == "code":
        code_packet(repo)
    output = repo.review_dir / ("attempt-01.json" if kind == "quality-gate" else f"{kind}-1.json")
    if kind == "quality-gate":
        # The additional reviewer receives the v3 campaign alone, without the primary packet.
        repo.campaign_path = repo.packet_path.with_name("campaign.json")
        repo.packet_path = None
        campaign = json.loads(repo.campaign_path.read_text())
        campaign["schema_version"] = 3
        repo.campaign_path.write_text(json.dumps(campaign))
    else:
        root = repo.repo_root
        head = git(root, "rev-parse", "HEAD")
        packet = dict(
            packet_version=2, repository=str(root), contract_dir=str(repo.contract_dir),
            branch="main", expected_sha=head, worktree="clean", output_path=str(output),
            objective="review", assurance="standard", documents=[dict(role="spec", path="doc.md")],
        )
        if kind == "code":
            packet.update(axis="both", range=git(root, "rev-parse", "HEAD~") + ".." + head)
        repo.packet_path.write_text(json.dumps(packet))

    args, manifest = ready(repo, cli, tmp_path, "--output", str(output))
    assert not (tmp_path / "sends").exists()
    assert ("diff.patch" in manifest["fixed"]["sources"]) == (kind != "spec")
    assert cli(*args)["validated_count"] == 1
    assert output.is_file()
    assert len((tmp_path / "sends").read_text().splitlines()) == 1


@pytest.mark.parametrize(
    "field, value",
    [
        ("worktree", "dirty"),
        ("worktree", "."),
        ("worktree", "/other-root"),
        ("repository", "/other-root"),
        ("branch", "other-branch"),
        ("expected_sha", "a" * 40),
        ("output_path", "/other-output.json"),
    ],
)
def test_google_skill_packet_mismatch_is_unsent(repo, cli, tmp_path, field, value):
    output = repo.review_dir / "spec-1.json"
    packet = json.loads(repo.packet_path.read_text())
    packet.update(worktree="clean", repository=str(repo.repo_root))
    packet[field] = value
    repo.packet_path.write_text(json.dumps(packet))
    assert cli("--preview", "--output", str(output), rc=20)["error"] == "binding_mismatch"
    assert not (tmp_path / "sends").exists()


@pytest.mark.parametrize("legacy", [False, True])
def test_google_skill_packet_requires_clean_checkout(repo, cli, tmp_path, legacy):
    packet = json.loads(repo.packet_path.read_text())
    packet["worktree"] = str(repo.repo_root) if legacy else "clean"
    repo.packet_path.write_text(json.dumps(packet))
    assert cli("--preview")["validated"] is False
    (repo.repo_root / "untracked.txt").write_text("dirty")
    assert cli("--preview", rc=20)["error"] == "worktree_changed"
    assert not (tmp_path / "sends").exists()


@pytest.mark.parametrize("mode", ["sent", "missing", "not_sent"])
def test_google_real_contract_interrupt(repo, cli, tmp_path, monkeypatch, mode):
    from review_run import google

    args, m = ready(repo, cli, tmp_path)
    req = m["candidate"]["req"]
    if mode == "not_sent":
        (tmp_path / "control").write_text(json.dumps(failure(3, "LOGIN_REQUIRED", "not_sent")))
    invoke = google.web.invoke

    def interrupt(row, op):
        if mode != "missing":
            invoke(row, op)
        raise KeyboardInterrupt

    with monkeypatch.context() as mp:
        mp.setattr(google.web, "invoke", interrupt)
        with pytest.raises(KeyboardInterrupt):
            cli(*args)
    cli("--preview", rc=20)
    cli(*args, rc=20)
    cli("recover", "--abandon", req, "--reason", "stopped", rc=20)
    if mode == "sent":
        assert cli("recover")["validated_count"] == 1
        assert cli("recover")["validated_count"] == 1
        assert [json.loads(s)[0] for s in (tmp_path / "calls").read_text().splitlines()] == [
            "run",
            "status",
            "recover",
        ]
    else:
        assert cli("recover", rc=20)["recoverable"]
        info = cli("recover", "--abandon", req, "--reason", "stopped", rc=20)
        assert info["phase"] == "abandoned" and info["sent"] == "unknown"
        cli("--preview", rc=20)
        assert not (tmp_path / "sends").exists()


@pytest.mark.parametrize("code,error", [(8, "PROVIDER_ERROR"), (10, "ANSWER_EXTRACTION_FAILED")])
def test_google_real_contract_abandon(repo, cli, tmp_path, code, error):
    args, _ = ready(repo, cli, tmp_path, fail=True)
    cli(*args, rc=10)
    args, m = ready(repo, cli, tmp_path, "--resume")
    req = m["candidate"]["req"]
    control = tmp_path / "control"
    control.write_text(json.dumps(failure(code, error, "sent")))
    cli(*args, rc=20)
    control.write_text(json.dumps(failure(9, "REQUEST_IN_PROGRESS", "sent")))
    assert cli("recover", rc=20)["error"] == "in_progress"
    abandon = ["recover", "--abandon", req, "--reason", "stopped"]
    cli(*abandon, rc=20)
    control.write_text(json.dumps(failure(code, error, "sent")))
    cli("recover", rc=20)
    cli("recover", "--abandon", "wrong", "--reason", "stopped", rc=20)
    assert cli(*abandon, rc=20)["phase"] == "abandoned"
    cli(*abandon, rc=20)
    control.write_text("{}")
    assert cli("recover", rc=20)["phase"] == "abandoned"
    cli("--preview", rc=20)
    (repo.review_dir / "review-response.md").write_text("note")
    cli("--preview", rc=20)
    (repo.repo_root / "doc.md").write_text("new")
    git(repo.repo_root, "commit", "-qam", "change")
    cli("--preview", "--resume", rc=64)
    args, m = ready(repo, cli, tmp_path)
    assert m["candidate"]["prior"]["obligations"][0]["obligation_id"] == "r1-f0"
    assert m["candidate"]["turn"] == 1 and not m["candidate"]["conv"]
    assert cli(*args)["validated_count"] == 2
    assert len((tmp_path / "sends").read_text().splitlines()) == 3


def test_google_real_contract_guard(repo, cli, tmp_path):
    cli("--preview", "--billing", "api-only", rc=3)
    for args in (
        [],
        ["--preview", "--effort", "high"],
        ["--preview", "--no-validate"],
        ["--preview", "--backend", "pi"],
        ["--approve-input", "wrong"],
    ):
        cli(*args, rc=64)
    args, _ = ready(repo, cli, tmp_path)
    cli(*args, "--expected-sha", git(repo.repo_root, "rev-parse", "HEAD"), rc=20)
    assert not (tmp_path / "calls").exists()
    cli(*args)
    cli(*args, rc=20)
    assert len((tmp_path / "sends").read_text().splitlines()) == 1


@pytest.mark.parametrize("kind", ["quality-gate", "spec", "code"])
def test_google_real_contract_prior(repo, cli, tmp_path, kind):
    repo.kind = kind
    if kind == "code":
        code_packet(repo)
    if kind == "quality-gate":
        repo.campaign_path = repo.packet_path.with_name("campaign.json")
        repo.packet_path = None
    args, _ = ready(repo, cli, tmp_path, fail=True)
    first = cli(*args, rc=10)
    args, m = ready(repo, cli, tmp_path)
    obj = payload(repo, m)
    if kind == "quality-gate":
        obj["result"]["prior_obligation_dispositions"].pop()
    else:
        obj["dispositions"].pop()
    (tmp_path / "body").write_text(fence(obj))
    assert cli(*args, rc=20)["validated_count"] == 1
    latest = repo.review_dir / "latest.meta.json"
    assert latest.read_bytes() == Path(first["meta_path"]).read_bytes()
    assert m["candidate"]["turn"] == 1
    assert Path(first["evidence_path"]).exists()


def test_google_input_contract(repo, tmp_path):
    from review_run.backends.gemini_web import Stop, collect

    repo.contract_dir = tmp_path / "empty"
    with pytest.raises(Stop, match="contract_missing") as exc:
        collect(repo)
    assert exc.value.code == 64


def test_google_transport_replay(reservation, tmp_path):
    from review_run.backends.gemini_web import Stop, invoke

    invoke(reservation, "run")
    saved = Path(reservation["record"]) / "saved.json"
    original = json.loads(saved.read_text())
    body = Path(original["answer"]["path"])
    body.write_text("fake")
    with pytest.raises(Stop):
        invoke(reservation, "recover")
    body.write_text("日😀")
    for control in [
        dict(code=0, error=None, answer=None),
        {"turn.mentions": [dict(text="@Desktop Commander", tool=1)]},
    ]:
        (tmp_path / "control").write_text(json.dumps(control))
        with pytest.raises(Stop):
            invoke(reservation, "recover")
    (tmp_path / "control").write_text(json.dumps({"answer.chars": 1}))
    for data in [b"{}\n{}\n", b'{"code":0,"code":0}', b'{"x":1e999}']:
        Path(reservation["cmd"][0]).write_text(
            "#!/usr/bin/env python3\nimport sys\nsys.stdout.buffer.write(" + repr(data) + ")"
        )
        with pytest.raises(Stop):
            invoke(reservation, "recover")


def test_google_real_contract_node(repo, tmp_path, monkeypatch):
    from review_run.runner import execute_review

    node = tmp_path / "node"
    node.write_text("#!/bin/sh\necho v23.0.0\n")
    node.chmod(0o700)
    (tmp_path / "src").mkdir()
    (tmp_path / "src/main.ts").touch()
    monkeypatch.setenv("GEMINI_WEB_CLI_NODE", str(node))
    monkeypatch.setenv("GEMINI_WEB_CLI_REPO", str(tmp_path))
    repo.preview = True
    assert execute_review(repo)[0] == 64


def test_google_real_contract_snapshot(repo, cli, tmp_path):
    args, m = ready(repo, cli, tmp_path)
    prompt = Path(m["prompt"]).read_text()
    info = cli(*args)
    doc = info["spec_bindings"][0]
    assert doc["delivery"] == "snapshot" and doc["snapshot_path"] == m["files"][0]["path"]
    assert info["attempts"][0]["billing_tier"] == "subscription"
    assert info["attempts"][0]["backend"] == "gemini-web"
    assert info["attempts"][0]["effort"] is None
    assert "answer" not in info["attempts"][0]
    assert not Path(m["prompt"]).exists()
    assert "doc.md" in prompt and '"role":"spec"' in prompt and info["output_path"] in prompt


def test_google_real_contract_status(repo, cli, tmp_path):
    args, _ = ready(repo, cli, tmp_path)
    control = tmp_path / "control"
    control.write_text(json.dumps(failure(6, "SUBMISSION_UNCONFIRMED", "unknown")))
    cli(*args, rc=20)
    control.write_text(json.dumps(failure(12, "INTERNAL_ERROR", "unknown")))
    assert cli("recover", rc=20)["recoverable"]
    control.write_text("{}")
    assert cli("recover")["validated_count"] == 1
    log = [json.loads(s)[0] for s in (tmp_path / "calls").read_text().splitlines()]
    assert log == ["run", "status", "recover", "status", "recover"]


def test_google_real_contract_unsafe(repo, cli, tmp_path):
    for name in ["latest.meta.json", "state.json", "round-2.json", "../other.json", "previews/other.json"]:
        cli("--preview", "--output", str(repo.review_dir / name), rc=64)
    cli("--preview", "--response-note", str(tmp_path / "body"), rc=64)
    assert not (tmp_path / "calls").exists()


def test_google_real_contract_lock(repo, cli, tmp_path, monkeypatch):
    from review_run import google

    args, _ = ready(repo, cli, tmp_path)
    replace = os.replace

    def interrupt(src, dst):
        if dst.name == "state.json" and json.loads(src.read_text())["pending"] == 1:
            raise KeyboardInterrupt
        return replace(src, dst)

    with monkeypatch.context() as mp:
        mp.setattr(google.os, "replace", interrupt)
        with pytest.raises(KeyboardInterrupt):
            cli(*args)
    assert not (tmp_path / "calls").exists()
    assert cli(*args)["round"] == 1
    assert len((tmp_path / "sends").read_text().splitlines()) == 1


def test_google_real_contract_compete(repo, cli, tmp_path, fake):
    args, _ = ready(repo, cli, tmp_path)
    cmd = [
        sys.executable,
        "-m",
        "review_run.cli",
        "run",
        "--kind",
        "spec",
        "--provider",
        "google",
        "--repo",
        str(repo.repo_root),
        "--review-dir",
        str(repo.review_dir),
        "--packet",
        str(repo.packet_path),
        "--model",
        "neon",
        "--gemini-cmd",
        str(fake),
        *args,
    ]
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    workers = [subprocess.Popen(cmd, stdout=subprocess.PIPE, env=env) for _ in range(2)]
    results = [json.loads(p.communicate(timeout=60)[0]) for p in workers]
    assert sorted(p.returncode for p in workers) == [0, 20], results
    assert len((tmp_path / "sends").read_text().splitlines()) == 1


def test_google_real_contract_new_attempt(repo, cli, tmp_path):
    args, manifest = ready(repo, cli, tmp_path)
    control = tmp_path / "control"
    control.write_text(json.dumps(failure(8, "PROVIDER_ERROR", "sent")))
    cli(*args, rc=20)
    control.write_text(json.dumps(failure(8, "PROVIDER_ERROR", "sent")))
    cli("recover", rc=20)
    info = cli("recover", "--abandon", manifest["candidate"]["req"], "--reason", "stopped", rc=20)
    assert info["phase"] == "abandoned"


def test_google_input_pinned(repo):
    from hashlib import sha256
    from review_run.backends.gemini_web import collect, Stop

    root = repo.repo_root
    git(root, "update-index", "--assume-unchanged", "doc.md")
    (root / "doc.md").write_bytes(b"uncommitted")
    packet = json.loads(repo.packet_path.read_bytes())
    packet["documents"][0]["sha256"] = sha256(b"uncommitted").hexdigest()
    repo.packet_path.write_text(json.dumps(packet))
    with pytest.raises(Stop, match="worktree_changed"):
        collect(repo)


def test_google_input_ignore(repo):
    from review_run.backends.gemini_web import collect, Stop

    (repo.repo_root / ".gitignore").write_text("state.json\n.workbench/*.json\n")
    git(repo.repo_root, "commit", "-qam", "only ignore state")
    with pytest.raises(Stop):
        collect(repo)


def test_google_input_collision(repo):
    from review_run.backends.gemini_web import collect, Stop

    code_packet(repo)
    repo.response_note = repo.repo_root / "diff.patch"
    repo.response_note.write_text("note")
    git(repo.repo_root, "add", "diff.patch")
    git(repo.repo_root, "commit", "-qm", "note")
    packet = json.loads(repo.packet_path.read_text())
    packet["range"] = "..".join([git(repo.repo_root, "rev-parse", "HEAD")] * 2)
    repo.packet_path.write_text(json.dumps(packet))
    with pytest.raises(Stop):
        collect(repo)


@pytest.mark.parametrize("resumed", [False, True])
def test_google_real_contract_rereview_prompt(repo, cli, tmp_path, resumed):
    args, _ = ready(repo, cli, tmp_path, fail=True)
    cli(*args, rc=10)
    preview = cli("--preview", *(["--resume"] if resumed else []))
    prompt = Path(preview["prompt"]).read_text()
    assert ("白紙セッション" in prompt) is not resumed
    assert ("同じ会話の前の回答" in prompt) is resumed
    if resumed:
        assert "今回の差分" in prompt and "前回の義務" in prompt
        assert "過去の会話に頼らず" not in prompt
    assert "一覧の写しだけを毎回全て読む" in prompt
    assert len((tmp_path / "sends").read_text().splitlines()) == 1


@pytest.mark.parametrize("selected", [None, "neon"])
def test_google_fresh_recovery(reservation, tmp_path, selected):
    from review_run.backends.gemini_web import Stop, invoke

    control = tmp_path / "control"
    control.write_text(json.dumps(failure(10, "ANSWER_EXTRACTION_FAILED", "sent")))
    first = invoke(reservation, "run")
    control.write_text("{}")
    status = invoke(reservation, "status")
    assert status["code"] == 10 and status["answer"] is None
    assert not list(Path(reservation["record"]).rglob("answer.md"))
    control.write_text(json.dumps({"model.selected": selected}))
    if selected is None:
        with pytest.raises(Stop, match="invalid_transport"):
            invoke(reservation, "recover")
    else:
        fresh = invoke(reservation, "recover")
        assert not fresh["replayed"] and fresh["run"] != first["run"]
        assert fresh["answer"] == "日😀"
        stored = json.loads((Path(reservation["record"]) / "saved.json").read_text())
        assert stored["personal_intelligence"] == "unavailable"
        assert stored["model"] == dict(requested="neon", selected="neon", usage="unavailable", observed=None)
        assert invoke(reservation, "status")["replayed"] is False
    control.write_text("{}")
    if selected is None:
        with pytest.raises(Stop, match="invalid_transport"):
            invoke(reservation, "status")
    else:
        replay = invoke(reservation, "recover")
        assert replay["replayed"] and replay["run"] == fresh["run"]
        assert replay["answer_ref"] == fresh["answer_ref"]
    assert len((tmp_path / "sends").read_text().splitlines()) == 1


def test_google_real_contract_contradictory_not_sent(repo, cli, tmp_path):
    args, _ = ready(repo, cli, tmp_path)
    conflict = failure(3, "LOGIN_REQUIRED", "not_sent")
    conflict["answer"] = {"via": "copy-button", "path": "answer.md", "chars": 1, "sha256": "a" * 64}
    (tmp_path / "control").write_text(json.dumps(conflict))
    info = cli(*args, rc=20)
    assert info["recoverable"] and info["sent"] == "unknown"
    assert info["error"] == "invalid_transport"
    cli("--preview", rc=20)


def test_google_real_contract_abandon_interrupted_not_sent(repo, cli, tmp_path, monkeypatch):
    args, m = ready(repo, cli, tmp_path)
    (tmp_path / "control").write_text(json.dumps(failure(3, "LOGIN_REQUIRED", "not_sent")))
    replace = os.replace

    def interrupt(src, dst):
        replace(src, dst)
        if dst.name == "state.json":
            row = json.loads(dst.read_text())["rounds"][-1]
            if row["phase"] == "reserved" and row["attempts"]:
                raise KeyboardInterrupt

    with monkeypatch.context() as mp:
        mp.setattr(os, "replace", interrupt)
        with pytest.raises(KeyboardInterrupt):
            cli(*args)
    assert cli("recover", rc=20)["recoverable"]
    info = cli("recover", "--abandon", m["candidate"]["req"], "--reason", "stopped", rc=20)
    assert info["phase"] == "abandoned" and info["sent"] == "unknown"
    assert json.loads(Path(info["failed_run"]).read_text())["sent"] == "unknown"
    assert cli("recover", rc=20)["sent"] == "unknown"


@pytest.mark.parametrize("point", ["result", "latest", "latest_with_prior", "collision"])
def test_google_real_contract_reject_publishing(repo, cli, tmp_path, monkeypatch, point):
    latest = repo.review_dir / "latest.meta.json"
    previous = None
    if point == "latest_with_prior":
        cli(*ready(repo, cli, tmp_path, fail=True)[0], rc=10)
        previous = latest.read_bytes()
    args, m = ready(repo, cli, tmp_path)
    outputs = list(map(Path, m["candidate"]["outputs"]))
    link, replace = os.link, os.replace

    def interrupt_link(src, dst):
        link(src, dst)
        if dst == outputs[0] and point == "result":
            raise KeyboardInterrupt

    def interrupt_replace(src, dst):
        replace(src, dst)
        if dst == latest:
            raise KeyboardInterrupt

    with monkeypatch.context() as mp:
        mp.setattr(os, "link", interrupt_link)
        mp.setattr(os, "replace", interrupt_replace)
        with pytest.raises(KeyboardInterrupt):
            cli(*args)
    dirty = repo.repo_root / "untracked"
    dirty.touch()
    Path(m["prompt"]).chmod(0o600)
    if point == "collision":
        latest.write_text("foreign")
        assert cli("recover", rc=20)["recoverable"]
        assert latest.read_text() == "foreign"
        return
    info = cli("recover", rc=20)
    assert info["phase"] == "invalid" and not info["recoverable"]
    assert info["error"] == "worktree_changed"
    assert all(not out.exists() for out in outputs)
    assert (latest.read_bytes() if latest.exists() else None) == previous
    dirty.unlink()
    assert cli("recover", rc=20)["phase"] == "invalid"
    assert cli("--preview")["validated"] is False
    assert len((tmp_path / "sends").read_text().splitlines()) == m["candidate"]["n"]


@pytest.mark.parametrize("dependency", ["schema_subset.py", "schemas/campaign.schema.json"])
@pytest.mark.parametrize("when", ["approve", "recover"])
def test_google_real_contract_dependency(repo, cli, tmp_path, monkeypatch, dependency, when):
    import shutil

    contracts = shutil.copytree(repo.contract_dir, tmp_path / "contracts")
    monkeypatch.setenv("REVIEW_CONTRACT_DIR", str(contracts))
    if dependency.startswith("schemas/"):
        repo.kind = "quality-gate"
        repo.campaign_path = repo.packet_path.with_name("campaign.json")
        repo.packet_path = None
    args, _ = ready(repo, cli, tmp_path)
    if when == "recover":
        (tmp_path / "control").write_text(json.dumps(failure(10, "ANSWER_EXTRACTION_FAILED", "sent")))
        cli(*args, rc=20)
        (tmp_path / "control").write_text("{}")
    with (contracts / dependency).open("a") as file:
        file.write("\n")
    if when == "approve":
        cli(*args, rc=20)
        assert not (tmp_path / "calls").exists()
    else:
        assert cli("recover", rc=20)["error"] == "worktree_changed"
        assert [json.loads(line)[0] for line in (tmp_path / "calls").read_text().splitlines()] == [
            "run", "status", "recover"
        ]


def test_google_existing_slug(repo, cli, tmp_path, monkeypatch):
    from review_run.cli import main
    from test_review_run import make_fake_contracts, make_mock_claude

    monkeypatch.setenv("REVIEW_RUN_STATE_DIR", str(tmp_path / "state"))
    mode = tmp_path / "mode"
    mode.write_text("ok")
    calls = tmp_path / "claude-calls"
    cmd = [
        "run", "--kind", "spec", "--repo", str(repo.repo_root), "--packet", str(repo.packet_path),
        "--provider", "anthropic", "--model", "test-claude", "--billing", "sub-only",
        "--contract-dir", str(make_fake_contracts(tmp_path)),
        "--claude-cmd", str(make_mock_claude(tmp_path, mode, calls)),
    ]
    cli("--preview")
    assert main([*cmd, "--slug", "gemini"]) == 0
    assert main([*cmd, "--slug", "gemini", "--resume"]) == 0
    assert json.loads(calls.read_text().splitlines()[1])["resume"] == "sess-anthropic-001"
    assert main([*cmd, "--review-dir", str(repo.review_dir)]) == 64
    assert len(calls.read_text().splitlines()) == 2


@pytest.fixture
def canonical(repo):
    root = repo.repo_root
    catalog = root / "spec-dock/.canonical"
    (root / ".git/info/exclude").write_text("/spec-dock/.canonical/\n")
    git(root, "worktree", "add", "-qb", "spec-dock/canonical", str(catalog))
    (catalog / ".spec-dock-canonical.json").write_text('{"format":1}')
    doc = catalog / "issue/requirement.cue"
    doc.parent.mkdir()
    doc.write_text('title: "初版"\n')
    git(catalog, "add", ".")
    git(catalog, "commit", "-qm", "catalog")
    return doc


def pin_canonical(repo, doc):
    from hashlib import sha256

    gate = repo.kind == "quality-gate"
    src = repo.packet_path.with_name("campaign.json") if gate else repo.packet_path
    obj = json.loads(src.read_bytes())
    entry = dict(path=str(doc), sha256=sha256(doc.read_bytes()).hexdigest())
    if gate:
        repo.campaign_path, repo.packet_path = src, None
        obj["authority_paths"].append(entry)
    else:
        obj["documents"][1:] = [dict(entry, role="requirement")]
    src.write_text(json.dumps(obj))


@pytest.mark.parametrize("kind", ["spec", "code", "quality-gate"])
def test_google_real_contract_canonical(repo, cli, canonical, tmp_path, kind):
    repo.kind = kind
    if kind == "code":
        code_packet(repo)
    pin_canonical(repo, canonical)
    preview = cli("--preview")
    manifest = json.loads(Path(preview["manifest"]).read_bytes())
    preview_head = git(canonical.parent, "rev-parse", "HEAD")
    (canonical.parent / "design.cue").write_text('title: "別文書"')
    git(canonical.parent, "add", "design.cue")
    git(canonical.parent, "commit", "-qm", "other document")
    entry = manifest["files"][1]
    assert entry["source"] == str(canonical)
    assert canonical.read_bytes() in Path(entry["path"]).read_bytes()
    (tmp_path / "body").write_text(fence(payload(repo, manifest, False)))
    assert cli("--approve-input", preview["sha256"])["validated"]
    meta = json.loads((repo.review_dir / "latest.meta.json").read_bytes())
    binding = meta["spec_bindings"][1]
    assert binding["canonical_head"] == preview_head
    assert binding["git_blob"] == git(canonical.parent, "hash-object", str(canonical))
    assert cli("recover")["validated_count"] == 1
    assert len((tmp_path / "sends").read_text().splitlines()) == 1


@pytest.mark.parametrize("kind", ["spec", "code"])
@pytest.mark.parametrize("resume", [True, False])
def test_google_snapshot_recover_real_contract_canonical_compare(repo, cli, canonical, tmp_path, resume, kind):
    if kind == "code":
        code_packet(repo)
    pin_canonical(repo, canonical)
    args, first = ready(repo, cli, tmp_path)
    cli(*args)
    canonical.write_text('title: "新版"\n')
    git(canonical.parent, "commit", "-qam", "revision")
    pin_canonical(repo, canonical)
    args, second = ready(repo, cli, tmp_path, *(["--resume"] if resume else []))
    comparison = Path(second["files"][-1]["path"]).read_text()
    assert "初版" in comparison and "新版" in comparison
    git(canonical.parent, "commit", "--allow-empty", "-qm", "other change")
    cli(*args)
    packet = json.loads(repo.packet_path.read_bytes())
    packet["documents"].pop()
    repo.packet_path.write_text(json.dumps(packet))
    args, third = ready(repo, cli, tmp_path)
    assert "新版" in Path(third["files"][-1]["path"]).read_text()
    evidence = Path(second["prompt"]).parent.parent / "canonical-1.txt"
    assert "新版" in evidence.read_text()
    evidence.chmod(0o600)
    evidence.write_text("tampered")
    evidence.chmod(0o400)
    cli(*args, rc=20)
    assert len((tmp_path / "sends").read_text().splitlines()) == 2


@pytest.mark.parametrize("kind", ["spec", "code"])
@pytest.mark.parametrize("change", ["revision", "bytes", "link", "marker"])
@pytest.mark.parametrize("when", ["approve", "recover"])
def test_google_real_contract_canonical_changed(repo, cli, canonical, tmp_path, when, change, kind):
    if kind == "code":
        code_packet(repo)
    pin_canonical(repo, canonical)
    args, _ = ready(repo, cli, tmp_path)
    if when == "recover":
        (tmp_path / "control").write_text(json.dumps(failure(10, "ANSWER_EXTRACTION_FAILED", "sent")))
        cli(*args, rc=20)
        (tmp_path / "control").write_text("{}")
    if change == "revision":
        original = canonical.read_bytes()
        canonical.write_text("changed")
        git(canonical.parent, "commit", "-qam", "changed input")
        canonical.write_bytes(original)  # Only the committed blob differs.
    elif change == "bytes":
        canonical.write_text("changed")
    elif change == "link":
        target = tmp_path / "copy"
        canonical.rename(target)
        canonical.symlink_to(target)
    else:
        (canonical.parents[1] / ".spec-dock-canonical.json").write_text("{}")
    if when == "approve":
        cli(*args, rc=20)
        assert not (tmp_path / "calls").exists()
    else:
        assert cli("recover", rc=20)["error"] == "worktree_changed"
        assert [json.loads(line)[0] for line in (tmp_path / "calls").read_text().splitlines()] == [
            "run", "status", "recover"
        ]
    assert not (repo.review_dir / "latest.meta.json").exists()


@pytest.mark.parametrize("kind", ["spec", "code"])
@pytest.mark.parametrize(
    "case",
    [
        "no-pin",
        "relative",
        "wrong-pin",
        "untracked",
        "dirty",
        "foreign",
        "clone",
        "unmanaged",
        "report.md",
        "secret-dir/spec.md",
        ".runtime/spec.md",
        "binary",
        "nonutf8",
        "symlink",
        "branch",
    ],
)
def test_google_real_contract_snapshot_input_canonical_rejected(repo, cli, canonical, tmp_path, case, kind):
    if kind == "code":
        code_packet(repo)
    catalog = canonical.parents[1]
    doc = canonical
    if case.endswith(".md") or case == "untracked":
        doc = catalog / ("design.md" if case == "untracked" else case)
        doc.parent.mkdir(exist_ok=True)
        doc.write_text("text")
    elif case in ("binary", "nonutf8", "dirty"):
        doc.write_bytes({"binary": b"a\0b", "nonutf8": b"\xff", "dirty": b"changed"}[case])
    elif case == "foreign":
        doc = tmp_path / "other/spec-dock/.canonical/spec.md"
        doc.parent.mkdir(parents=True)
        doc.write_text("outside")
    elif case == "symlink":
        doc = catalog / "spec.md"
        doc.symlink_to(canonical)
    elif case == "branch":
        git(catalog, "branch", "-m", "other")
    elif case == "clone":
        other = tmp_path / "clone"
        git(tmp_path, "clone", "-q", str(repo.repo_root), str(other))
        catalog = other / "spec-dock/.canonical"
        git(other, "worktree", "add", "-q", str(catalog), "spec-dock/canonical")
        doc = catalog / canonical.relative_to(canonical.parents[1])
    elif case == "unmanaged":
        doc = repo.packet_path.with_name("design.md")
        doc.write_text("text")
    if case.endswith(".md") or case in ("binary", "nonutf8", "symlink"):
        git(catalog, "add", "-f", str(doc))
        git(catalog, "commit", "-qm", "fixture")
    pin_canonical(repo, doc)
    packet = json.loads(repo.packet_path.read_bytes())
    entry = packet["documents"][-1]
    if case == "no-pin":
        del entry["sha256"]
    elif case == "relative":
        entry["path"] = str(doc.relative_to(repo.repo_root))
    elif case == "wrong-pin":
        entry["sha256"] = "0" * 64
    repo.packet_path.write_text(json.dumps(packet))
    cli("--preview", rc=20 if case in ("dirty", "wrong-pin") else 64)
    assert not (tmp_path / "calls").exists()


@pytest.mark.parametrize("kind", ["spec", "code"])
def test_google_real_contract_canonical_linked(repo, cli, canonical, tmp_path, kind):
    linked = tmp_path / "development"
    git(repo.repo_root, "worktree", "add", "-qb", "dev", str(linked))
    repo.repo_root = linked
    repo.review_dir = linked / ".workbench/gemini"
    repo.review_dir.mkdir(parents=True)
    packet = repo.packet_path.read_bytes()
    repo.packet_path = linked / ".workbench/packet.json"
    repo.packet_path.write_bytes(packet)
    if kind == "code":
        code_packet(repo)
    pin_canonical(repo, canonical)
    args, manifest = ready(repo, cli, tmp_path)
    assert manifest["fixed"]["tree"]["branch"] == "dev"
    assert cli(*args)["validated"]
    cli("--preview", "--response-note", str(canonical), rc=64)


@pytest.mark.parametrize("kind", ["spec", "code"])
def test_google_real_contract_canonical_recovered(repo, cli, canonical, tmp_path, kind):
    if kind == "code":
        code_packet(repo)
    pin_canonical(repo, canonical)
    args, _ = ready(repo, cli, tmp_path)
    (tmp_path / "control").write_text(json.dumps(failure(10, "ANSWER_EXTRACTION_FAILED", "sent")))
    cli(*args, rc=20)
    (tmp_path / "control").write_text("{}")
    git(canonical.parent, "commit", "--allow-empty", "-qm", "other change")
    assert cli("recover")["validated_count"] == 1
    assert len((tmp_path / "sends").read_text().splitlines()) == 1


def test_google_code_target_stays_in_repo(repo, cli, canonical, tmp_path):
    code_packet(repo)
    plain = json.loads(Path(cli("--preview")["manifest"]).read_bytes())
    pin_canonical(repo, canonical)
    _, manifest = ready(repo, cli, tmp_path)
    assert manifest["fixed"]["ranges"] == plain["fixed"]["ranges"]
    assert manifest["fixed"]["tree"] == plain["fixed"]["tree"]
    added = [f["source"] for f in manifest["files"] if f["source"] not in plain["fixed"]["sources"]]
    assert added == [str(canonical)]
    (repo.repo_root / "doc.md").write_text("dirty")
    assert cli("--preview", rc=20)["error"] == "worktree_changed"


@pytest.mark.parametrize("source", ["note", "packet", "campaign"])
def test_google_input_canonical_control_files(repo, canonical, source):
    from review_run.backends.gemini_web import Stop, collect

    path = canonical.parent / "report.md"
    if source == "note":
        path.write_text("excluded")
        repo.response_note = path
    elif source == "packet":
        path.write_bytes(repo.packet_path.read_bytes())
        repo.packet_path = path
    else:
        path.write_bytes(repo.packet_path.with_name("campaign.json").read_bytes())
        repo.kind, repo.packet_path, repo.campaign_path = "quality-gate", None, path
    with pytest.raises(Stop, match="unsafe_path"):
        collect(repo)


def test_snapshot_pin_direct_approval_joins_fifo_and_rechecks_after_wait(repo, cli, tmp_path, monkeypatch):
    from review_run import review_queue as rq

    args, _ = ready(repo, cli, tmp_path)
    front = rq.Queue(rq.home())
    key = front.register("other", "head")
    assert front.claim(key, "other")
    def release(seconds):
        (repo.repo_root / "doc.md").write_text("changed while waiting")
        front.finish(key, "other", "not_sent")
    monkeypatch.setattr(rq.time, "sleep", release)
    info = cli(*args)
    assert info["gemini"] == "committed"
    assert len((tmp_path / "sends").read_text().splitlines()) == 1
    assert rq.metrics(rq.home() / "review-queue.jsonl")["acquired"] == 2


def test_queue_controls_pass_a_local_reference_without_printing_the_private_ticket(repo, capsys):
    from review_run.cli import main
    from review_run.review_queue import home

    ledger = home() / "review-owners.json"
    options = ["--repo", str(repo.repo_root), "--review-dir", str(repo.review_dir)]

    def queue(action, *args, rc=0):
        assert main(["queue", action, *args]) == rc
        out, err = capsys.readouterr()
        assert not any(key in out + err for key in json.loads(ledger.read_text()))
        return json.loads(out)

    result = queue("register", *options, "--kind", "spec", "--expected-sha", git(repo.repo_root, "rev-parse", "HEAD"))
    assert ledger.stat().st_mode & 0o777 == 0o600
    key, = json.loads(ledger.read_text())
    ref = result["ticket"]
    assert ref and ref != result["id"]
    for value in (ref, key):
        status = queue("status", *options, "--ticket", value)
        assert status["ticket"] == ref and status["phase"] == "waiting"
        report = queue("report", "--ticket", value)
        assert report["wait_id"] == result["id"] and "ticket" not in report
    assert queue("cancel", *options, "--ticket", result["id"], rc=20)["error"] == "wrong_series"
    assert queue("cancel", *options, "--ticket", ref)["gemini"] == "cancelled"
    assert queue("gate", *options, "--ticket", ref)["gemini"] == "cancelled"


@pytest.mark.parametrize("registered", [False, True])
def test_google_keeps_ticket_out_of_preview_approval_and_recovery(repo, cli, tmp_path, registered):
    from review_run.review_queue import Queue, home

    queue = Queue(home())
    series = str(repo.review_dir)
    options = []
    if registered:
        # Old callers may pass an already-issued private key to both steps.
        options = ["--queue-ticket", queue.register(series, git(repo.repo_root, "rev-parse", "HEAD"))]
    args, manifest = ready(repo, cli, tmp_path, *options)
    result = cli(*args)
    recovered = cli("recover")
    key, = json.loads((home() / "review-owners.json").read_text())
    assert not any(key in json.dumps(value) for value in (manifest, result, recovered))
    assert not any(key in path.read_text() for path in repo.review_dir.rglob("*.json"))
    assert result["ticket"] == recovered["ticket"]
    assert queue.gate(result["ticket"], series)["gemini"] == "committed"
    assert len((tmp_path / "sends").read_text().splitlines()) == 1


def test_local_ticket_needs_its_private_ledger_and_matching_series(repo, capsys, monkeypatch, tmp_path):
    from review_run.cli import main
    from review_run.review_queue import home

    root = str(repo.repo_root)
    args = ["--repo", root, "--review-dir", str(repo.review_dir)]
    assert main(["queue", "register", *args, "--expected-sha", git(root, "rev-parse", "HEAD")]) == 0
    ref = json.loads(capsys.readouterr().out)["ticket"]
    ledger = home() / "review-owners.json"
    original = ledger.read_bytes()
    other = [*args[:-1], str(repo.review_dir.parent / "other" / "gemini")]
    assert main(["queue", "cancel", *other, "--ticket", ref]) == 20
    with monkeypatch.context() as mp:
        mp.setenv("GEMINI_WEB_CLI_HOME", str(tmp_path / "another-home"))
        assert main(["queue", "cancel", *args, "--ticket", ref]) == 20
    ledger.chmod(0o644)
    assert main(["queue", "cancel", *args, "--ticket", ref]) == 20
    assert main(["queue", "report", "--ticket", ref]) == 20
    assert bool(ledger.read_bytes() == original)


def test_queue_ticket_gates_one_preview_and_cannot_be_replayed(repo, cli, tmp_path, capsys):
    from review_run.cli import main

    def queue(action, *options):
        assert main(["queue", action, "--repo", str(repo.repo_root), "--review-dir",
                     str(repo.review_dir), *options]) == 0
        return json.loads(capsys.readouterr().out)

    ticket = queue("register", "--expected-sha", git(repo.repo_root, "rev-parse", "HEAD"))["ticket"]
    args, _ = ready(repo, cli, tmp_path, "--queue-ticket", ticket)
    assert queue("cancel", "--ticket", ticket)["gemini"] == "cancelled"
    assert cli(*args, rc=20)["gemini"] == "cancelled"
    cli("--approve-input", args[1], rc=20)
    assert not (tmp_path / "calls").exists()
    other = queue("register", "--expected-sha", git(repo.repo_root, "rev-parse", "HEAD"))["ticket"]
    args, _ = ready(repo, cli, tmp_path, "--queue-ticket", other)
    assert cli(*args)["ticket"] == other
    assert queue("gate", "--ticket", other)["gemini"] == "committed"
    assert len((tmp_path / "sends").read_text().splitlines()) == 1


@pytest.mark.parametrize("change", ["closed", "dirty"])
def test_late_p1_is_recorded_outside_gate(repo, cli, tmp_path, monkeypatch, change):
    from review_run import google, review_queue

    args, _ = ready(repo, cli, tmp_path, fail=True)
    invoke = google.web.invoke
    def after_launch(row, op):
        obs = invoke(row, op)
        if change == "closed":
            review_queue.Queue(review_queue.home()).close(row["queue_ticket"], str(repo.review_dir),
                                                          "queue_timeout")
        else:
            (repo.repo_root / "other.txt").write_text("change")
        return obs
    monkeypatch.setattr(google.web, "invoke", after_launch)
    if change == "dirty":
        assert cli(*args, rc=10)["validated"]
        assert len((tmp_path / "sends").read_text().splitlines()) == 1
        return
    info = cli(*args, rc=20)
    assert info["late"] and info["sent"] == "unknown"
    assert info["follow_up"] == [{"index": 0, "severity": "P1"}]
    assert json.loads((repo.review_dir / "state.json").read_text())["rounds"][-1]["follow_up"] == info["follow_up"]
    assert not (repo.review_dir / "latest.meta.json").exists()
    assert not (review_queue.home() / "review-queue.jsonl").read_text().count("broken")
    assert cli("recover", rc=20)["follow_up"] == info["follow_up"]


def test_closed_before_transport_never_starts_cli(repo, cli, tmp_path, monkeypatch):
    from review_run import google, review_queue

    args, _ = ready(repo, cli, tmp_path)
    invoke = google.web.invoke
    def close_then_invoke(row, op):
        review_queue.Queue(review_queue.home()).close(row["queue_ticket"], str(repo.review_dir))
        return invoke(row, op)
    monkeypatch.setattr(google.web, "invoke", close_then_invoke)
    info = cli(*args, rc=20)
    assert info["sent"] == "not_sent" and not info["recoverable"]
    assert not (tmp_path / "calls").exists()


def test_interrupt_then_changed_head_still_recovers_without_resending(repo, cli, tmp_path, monkeypatch):
    from review_run import google

    args, _ = ready(repo, cli, tmp_path, fail=True)
    original = google.web.invoke

    def stop(row, op):
        original(row, op)
        raise KeyboardInterrupt

    with monkeypatch.context() as mp:
        mp.setattr(google.web, "invoke", stop)
        with pytest.raises(KeyboardInterrupt):
            cli(*args)
    git(repo.repo_root, "commit", "--allow-empty", "-qm", "moved")
    info = cli("recover", rc=10)
    assert info["reviewed_sha"] == git(repo.repo_root, "rev-parse", "HEAD~")
    assert not info["recoverable"]
    assert len((tmp_path / "sends").read_text().splitlines()) == 1


def test_close_during_validation_does_not_publish_late_answer(repo, cli, tmp_path, monkeypatch):
    from review_run import google, review_queue
    args, _ = ready(repo, cli, tmp_path, fail=True)
    validate = google.validate

    def validating(cfg, row, answer):
        result = validate(cfg, row, answer)
        review_queue.Queue(review_queue.home()).close(row["queue_ticket"], str(repo.review_dir))
        return result

    monkeypatch.setattr(google, "validate", validating)
    assert cli(*args, rc=20)["late"]
    assert not (repo.review_dir / "latest.meta.json").exists()


def test_owner_lost_after_persist_before_launch_is_confirmed_unsent(repo, cli, tmp_path, monkeypatch):
    from review_run import review_queue

    args, _ = ready(repo, cli, tmp_path)
    def stop(*args):
        raise KeyboardInterrupt
    with monkeypatch.context() as mp:
        mp.setattr(review_queue.Queue, "launch", stop)
        with pytest.raises(KeyboardInterrupt):
            cli(*args)
    assert cli("recover", rc=20)["sent"] == "not_sent"
    assert not (tmp_path / "calls").exists()


@pytest.mark.parametrize("reason,usage", [
    ("model_line", "mismatched"), ("provider_fallback_notice", "unavailable"), ("thinking", "mismatched")
])
def test_model_mismatch_hands_off_without_retry(repo, cli, tmp_path, reason, usage):
    from review_run.review_queue import Queue, home

    args, _ = ready(repo, cli, tmp_path)
    body = (tmp_path / "body").read_text()
    control = failure(11, "MODEL_MISMATCH", "sent")
    del control["answer"]
    model = dict(requested="neon", selected="neon", usage=usage, assessment="mismatch", reason=reason,
                 observed="Helium High", observed_model="helium", observed_thinking="high", notice="Neon is busy")
    control["model"] = model
    (tmp_path / "control").write_text(json.dumps(control))
    result = cli(*args, rc=20)
    assert result["error"] == "model_mismatch" and result["next_action"] == "backup"
    assert not result["recoverable"] and not result["validated"] and result["validated_count"] == 0
    gate = Queue(home()).status(result["ticket"], str(repo.review_dir))
    assert gate["phase"] == "done" and gate["outcome"] == "model_mismatch"
    attempt = json.loads(Path(result["failed_run"]).read_text())["attempts"][-1]
    assert attempt["answer_body"] == body and attempt["model_report"] == model
    assert not (repo.review_dir / "latest.meta.json").exists()
    assert json.loads(Path(result["state"]).read_text())["conversation"]["turn"] == 1
    assert cli("recover", rc=20)["error"] == "model_mismatch"
    assert [json.loads(line)[0] for line in (tmp_path / "calls").read_text().splitlines()] == ["run"]


@pytest.mark.parametrize("hold", [False, True], ids=["normal", "hold_recovery"])
def test_google_real_contract_orphan_recovery_keeps_original_request_and_gate(repo, cli, tmp_path, fake, hold):
    from review_run.review_queue import Queue, home, metrics

    args, manifest = ready(repo, cli, tmp_path, fail=True)
    control = tmp_path / "control"
    control.write_text(json.dumps(failure(7, "DEADLINE_EXCEEDED", "sent")))
    cmd = [
        sys.executable, "-m", "review_run.cli", "run", "--kind", "spec", "--provider", "google",
        "--repo", str(repo.repo_root), "--review-dir", str(repo.review_dir), "--packet", str(repo.packet_path),
        "--model", "neon", "--gemini-cmd", str(fake), *args,
    ]
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    result = subprocess.run(cmd, env=env, capture_output=True, timeout=60)
    assert result.returncode == 20
    ticket = json.loads(result.stdout)["ticket"]
    q = Queue(home())
    old = str(repo.review_dir)
    q.close(ticket, old, "queue_timeout")
    # No terminal metadata in this fixture. The inconclusive reservation ages out.
    now = q.status(ticket, old)["start"] + 2000
    later = Queue(home(), clock=lambda: now)
    next_ticket = later.register("other", "sha")
    assert later.claim(next_ticket, "other")
    assert q.status(ticket, old)["outcome"] == "orphaned"
    assert q.gate(ticket, old)["gemini"] == "queue_timeout"
    later.finish(next_ticket, "other", "committed")
    control.write_text("{}")
    if hold:
        (home() / "queue-hold").touch()
        parked = q.register("priority", "sha", kind="quality-gate")
        assert not q.claim(parked, "priority")
    recovered = cli("recover", rc=20)
    assert q.status(recovered["ticket"], old)["deadline"] == q.status(ticket, old)["deadline"]
    if hold:
        assert q.status(parked, "priority")["phase"] == "waiting"
        assert not (repo.review_dir / "latest.meta.json").exists()
    assert recovered["request_id"] == manifest["candidate"]["req"]
    assert recovered["late"] and recovered["follow_up"] == [{"index": 0, "severity": "P1"}]
    assert not recovered["recoverable"] and not (repo.review_dir / "latest.meta.json").exists()
    assert cli("recover", rc=20)["follow_up"] == recovered["follow_up"]
    assert [json.loads(line)[0] for line in (tmp_path / "calls").read_text().splitlines()] == [
        "run", "status", "recover"
    ]
    assert q.status(ticket, old)["outcome"] == "orphaned"
    # A recovery-only acquisition is not another review attempt in the rate denominator.
    assert metrics(home() / "review-queue.jsonl")["attempts"] == (3 if hold else 2)


@pytest.mark.parametrize("hold", [False, True], ids=["normal", "hold_recovery"])
def test_google_real_contract_stalled_yields_before_process_exit_and_never_resends(repo, cli, tmp_path, hold):
    from review_run.review_queue import Queue, home

    args, manifest = ready(repo, cli, tmp_path, fail=True)
    control = tmp_path / "control"
    queue = Queue(home())
    (home() / "queue-limits.json").write_text('{"slots":2,"starts_per_hour":4}')
    live = queue.register("live", "sha")
    assert queue.claim(live, "live")
    queue.launch(live, "live", "live-request")
    control.write_text(json.dumps(failure(7, "STALLED", "sent")))
    result = cli(*args, rc=20)
    assert queue.status(live, "live")["phase"] == "running"
    assert queue.status(result["ticket"], str(repo.review_dir))["outcome"] == "stalled"
    key = queue.register("next", "sha")
    assert queue.claim(key, "next")
    queue.finish(key, "next", "committed")
    control.write_text("{}")
    if hold:
        (home() / "queue-hold").touch()
        parked = queue.register("priority", "sha", kind="quality-gate")
        assert not queue.claim(parked, "priority")
    recovered = cli("recover", rc=20)
    if hold:
        assert queue.status(parked, "priority")["phase"] == "waiting"
        assert not (repo.review_dir / "latest.meta.json").exists()
    assert recovered["request_id"] == manifest["candidate"]["req"]
    assert recovered["late"] and recovered["follow_up"] == [{"index": 0, "severity": "P1"}]
    assert [json.loads(line)[0] for line in (tmp_path / "calls").read_text().splitlines()] == [
        "run", "status", "recover"
    ]
    assert queue.status(live, "live")["phase"] == "running"
    assert (home() / "review-queue.jsonl").read_text().count('"acquired"') == 4
    assert json.loads((tmp_path / "queue-env").read_text().splitlines()[-1])[2] == "2"


def test_ticket_kind_and_head_checked_before_admission(repo, cli, tmp_path, capsys):
    from review_run.cli import main
    from review_run.review_queue import Queue, home

    head = git(repo.repo_root, "rev-parse", "HEAD")
    assert main(["queue", "register", "--kind", "quality-gate", "--repo", str(repo.repo_root),
                 "--review-dir", str(repo.review_dir), "--expected-sha", head]) == 0
    ticket = json.loads(capsys.readouterr().out)["ticket"]
    q = Queue(home())
    series = str(repo.review_dir)
    for key in (ticket, q.register(series, "obsolete")):
        assert cli("--preview", "--queue-ticket", key, rc=20)["error"] in ("wrong_kind", "worktree_changed")
        assert "acquired_at" not in q.status(key, series)
    key = q.register(series, head)
    args, _ = ready(repo, cli, tmp_path, "--queue-ticket", key)
    assert cli(*args, "--expected-sha", "0" * 40, rc=20)["gemini"] == "stale"
    assert "acquired_at" not in q.status(key, series)
    assert not (tmp_path / "calls").exists()


def test_review_child_measurements_and_takeover(repo, cli, tmp_path, monkeypatch):
    from review_run import review_queue as rq

    clock = [100]
    queue_type = rq.Queue
    monkeypatch.setattr(rq, "Queue", lambda root: queue_type(root, clock=lambda: clock[0]))
    queue = rq.Queue(rq.home())
    (rq.home() / "queue-limits.json").write_text('{"slots":2,"starts_per_hour":2}')
    first = queue.register("other", "sha")
    assert queue.claim(first, "other")
    key = queue.register(str(repo.review_dir), git(repo.repo_root, "rev-parse", "HEAD"))
    args, _ = ready(repo, cli, tmp_path, "--queue-ticket", key)
    clock[0] += 3
    control = tmp_path / "control"
    control.write_text(json.dumps(dict(failure(8, "RATE_LIMITED", "sent"), warning="test")))
    assert cli(*args, rc=20)["recoverable"]
    queue.finish(first, "other", "not_sent")
    control.write_text("{}")
    cli("recover")
    assert [json.loads(line) for line in (tmp_path / "queue-env").read_text().splitlines()] == [
        ["1", "3000", "2"], [None, None, None], ["1", "0", "1"],
    ]
    assert queue.status(key, str(repo.review_dir))["active"] == 2
    assert (rq.home() / "review-queue.jsonl").read_text().count('"acquired"') == 2


@pytest.mark.parametrize("value", ["API_KEY='sample-value'", '"access_token": "sample-value"',
                                    "-----BEGIN OPENSSH PRIVATE KEY-----"])
def test_snapshot_input_deleted_secret(repo, cli, tmp_path, value):
    root = repo.repo_root
    path = root / "removed.txt"
    path.write_text(value)
    git(root, "add", path.name)
    git(root, "commit", "-qm", "old")
    path.unlink()
    git(root, "commit", "-qam", "delete")
    code_packet(repo)
    info = cli("--preview", rc=20)
    assert info["error"] == "unsafe_input" and value not in str(info)
    assert not (tmp_path / "calls").exists()


def code_packet(repo):
    repo.kind = "code"
    packet = json.loads(repo.packet_path.read_text())
    packet.update(axis="both", range=git(repo.repo_root, "rev-parse", "HEAD~") + ".."
                  + git(repo.repo_root, "rev-parse", "HEAD"))
    repo.packet_path.write_text(json.dumps(packet))


@pytest.mark.parametrize("case", ["range", "axis", "alias", "dirty", "during", "note", "objective"])
def test_snapshot_input_scope(repo, cli, tmp_path, monkeypatch, case):
    from review_run.backends import gemini_web as web

    if case == "axis":
        code_packet(repo)
    packet = json.loads(repo.packet_path.read_text())
    if case == "alias":
        packet["documents"].append(dict(role="decision", path="./doc.md"))
    elif case == "range":
        packet["range"] = "working-tree"
    elif case == "axis":
        packet["axis"] = "security"
    elif case == "dirty":
        (repo.repo_root / "other").touch()
    elif case == "during":
        original = web.collect

        def collect(*args):
            data = original(*args)
            (repo.repo_root / "other").touch()
            return data

        monkeypatch.setattr(web, "collect", collect)
    elif case == "objective":
        packet["objective"] = "password" + "='example'"
    repo.packet_path.write_text(json.dumps(packet))
    args = ["--response-note", str(repo.repo_root / "doc.md")] if case == "note" else []
    cli("--preview", *args, rc=64 if case == "alias" else 20)
    assert not (tmp_path / "calls").exists()


@pytest.mark.parametrize("kind", ["spec", "code", "quality-gate"])
def test_snapshot_input_sealed(repo, cli, kind):
    import hashlib

    repo.kind = kind
    if kind == "code":
        code_packet(repo)
    elif kind == "quality-gate":
        repo.campaign_path = repo.packet_path.with_name("campaign.json")
        repo.packet_path = None
    result = cli("--preview")
    path = Path(result["manifest"])
    assert path.parent.name == "input"
    assert path.parent.stat().st_mode & 0o777 == 0o500
    assert path.parent.parent.stat().st_mode & 0o777 == 0o700
    assert hashlib.sha256(path.read_bytes()).hexdigest() == result["sha256"]
    manifest = json.loads(path.read_bytes())
    assert manifest["version"] == 1 and manifest["series"] in manifest["candidate"]["req"]
    for file in path.parent.iterdir():
        assert file.stat().st_mode & 0o777 == 0o400 and file.stat().st_nlink == 1
    assert (path.parent / "campaign.json").exists() == (kind == "quality-gate")
    assert all(Path(f["path"]).parent == path.parent for f in manifest["files"])


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_snapshot_limit_file(repo, cli, delta):
    doc = repo.repo_root / "doc.md"
    body = (b"a" * 99 + b"\n") * 41942
    doc.write_bytes(body + b"a" * (4 * 1024**2 - 66 + delta - len(body)))
    git(repo.repo_root, "commit", "-qam", "size")
    info = cli("--preview", rc=20 if delta > 0 else 0)
    if delta > 0:
        assert info["error"] == "snapshot_limit" and "diagnostic" not in info
    else:
        assert sum(Path(f["path"]).stat().st_size - 66 for f in info["files"]) + 66 == 4 * 1024**2 + delta


def test_snapshot_limit_slots(repo, cli, tmp_path):
    for _ in range(4):
        cli("--preview")
    assert cli("--preview", rc=20)["error"] == "snapshot_busy"
    assert not (tmp_path / "calls").exists()


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_snapshot_limit_space(repo, cli, monkeypatch, delta):
    import shutil
    from types import SimpleNamespace

    monkeypatch.setattr(shutil, "disk_usage", lambda p: SimpleNamespace(free=1044 * 1024**2 + delta))
    result = cli("--preview", rc=20 if delta < 0 else 0)
    if delta < 0:
        assert result["error"] == "snapshot_space"


def test_snapshot_limit_enospc(repo, cli, tmp_path, monkeypatch):
    import errno
    from review_run import snapshot

    put = snapshot.put

    def full(fd, name, raw):
        put(fd, name, raw)
        if name == "prompt.md":
            raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr(snapshot, "put", full)
    assert cli("--preview", rc=20)["error"] == "snapshot_io"
    assert not list(repo.review_dir.rglob("read-*.txt"))
    assert not json.loads((tmp_path / "u1/snapshots.json").read_bytes())
    assert not (tmp_path / "calls").exists()


def test_snapshot_limit_parallel(repo, tmp_path):
    from review_run import snapshot
    from review_run.backends.gemini_web import Stop

    home = tmp_path / "u1"
    for n in range(4):
        snapshot.reserve(repo, str(n), home)
    with pytest.raises(Stop, match="snapshot_busy"):
        snapshot.reserve(repo, "fifth", home)
    for n in range(4, 32):
        with snapshot.allocations(home) as entries:
            for row in entries.values():
                row["state"] = "sealed"
        snapshot.reserve(repo, str(n), home)
    with pytest.raises(Stop, match="snapshot_busy"):
        snapshot.reserve(repo, "last", home)


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_snapshot_limit_aggregate(delta):
    from review_run.backends.gemini_web import check_size, Stop

    part = b"x" * (4 * 1024**2)
    files = dict.fromkeys(range(3), part)
    files[3] = b"y" * (len(part) + delta)
    if delta > 0:
        with pytest.raises(Stop, match="snapshot_limit"):
            check_size(files)
        with pytest.raises(Stop, match="snapshot_limit"):
            check_size(dict.fromkeys(range(513), b"x"))
    else:
        check_size(files)
        check_size(dict.fromkeys(range(512 + delta), b"x"))


@pytest.mark.parametrize("kind", ["spec", "code", "quality-gate"])
@pytest.mark.parametrize("ticket", [False, True])
def test_snapshot_pin_real_contract(repo, cli, tmp_path, kind, ticket):
    from review_run.review_queue import Queue, home
    from hashlib import sha256

    root = repo.repo_root
    head = git(root, "rev-parse", "HEAD")
    repo.kind = kind
    if kind == "code":
        code_packet(repo)
    elif kind == "quality-gate":
        repo.campaign_path = repo.packet_path.with_name("campaign.json")
        repo.packet_path = None
        campaign = json.loads(repo.campaign_path.read_bytes())
        doc = root / "doc.md"
        campaign["authority_paths"] = [dict(path=str(doc), sha256=sha256(doc.read_bytes()).hexdigest())]
        repo.campaign_path.write_text(json.dumps(campaign))
    options = ["--expected-sha", head]
    if ticket:
        options += ["--queue-ticket", Queue(home()).register(str(repo.review_dir), head, kind=kind)]
    args, manifest = ready(repo, cli, tmp_path, *options, fail=ticket)
    git(root, "switch", "-qc", "moved")
    (root / "doc.md").unlink()
    git(root, "commit", "-qam", "move")
    (root / "staged").touch()
    git(root, "add", "staged")
    info = cli(*args, rc=10 if ticket else 0)
    assert info["reviewed_sha"] == head
    for path in manifest["candidate"]["outputs"] + [repo.review_dir / "latest.meta.json"]:
        assert json.loads(Path(path).read_bytes())["reviewed_sha"] == head
    assert len((tmp_path / "sends").read_text().splitlines()) == 1


@pytest.mark.parametrize("case", ["mode", "content", "link", "unknown", "note", "control", "index"])
def test_snapshot_pin_substitution(repo, cli, tmp_path, case):
    args, m = ready(repo, cli, tmp_path)
    path = Path(m["files"][0]["path"])
    if case in ("mode", "content"):
        path.chmod(0o600)
        if case == "content":
            path.write_text("tampered")
            path.chmod(0o400)
    elif case == "link":
        os.link(path, tmp_path / "other")
    elif case == "unknown":
        path.parent.chmod(0o700)
        (path.parent / "extra").touch()
        path.parent.chmod(0o500)
    elif case == "note":
        (repo.review_dir / "review-response.md").touch()
    elif case == "control":
        repo.packet_path.write_text("{}")
    else:
        (path.parent.parent / "index.json").unlink()
    assert cli(*args, rc=20)["gemini"] == "stale"
    assert not (tmp_path / "calls").exists()
    assert not (repo.review_dir / "latest.meta.json").exists()


def test_snapshot_recover_corrupt_input_real_contract(repo, cli, tmp_path):
    args, manifest = ready(repo, cli, tmp_path, fail=True)
    control = tmp_path / "control"
    control.write_text(json.dumps(failure(10, "ANSWER_EXTRACTION_FAILED", "sent")))
    assert cli(*args, rc=20)["recoverable"]
    Path(manifest["prompt"]).chmod(0o600)
    control.write_text("{}")
    info = cli("recover", rc=20)
    assert info["phase"] == "invalid" and info["late"]
    assert info["follow_up"] == [{"index": 0, "severity": "P1"}]
    assert not (repo.review_dir / "latest.meta.json").exists()
    assert [json.loads(line)[0] for line in (tmp_path / "calls").read_text().splitlines()] == [
        "run", "status", "recover"
    ]


def snapshots(repo, capsys, *args, rc=0):
    from review_run.cli import main

    target = ["gc", "--repo", str(repo.repo_root), "--review-dir", str(repo.review_dir)]
    result = main(["snapshot", *(["list"] if args == ("list",) else [*target, *args])])
    info = json.loads(capsys.readouterr().out)
    assert result == rc, info
    return info


def test_snapshot_gc_terminal_real_contract(repo, cli, tmp_path, capsys):
    args, manifest = ready(repo, cli, tmp_path)
    info = cli(*args)
    assert not Path(manifest["prompt"]).parent.exists()
    assert Path(info["evidence_path"]).is_file()
    assert cli("recover")["validated_count"] == 1
    assert snapshots(repo, capsys)["removed"] == 0
    assert snapshots(repo, capsys, "list")["snapshots"] == []
    assert len((tmp_path / "sends").read_text().splitlines()) == 1


def test_snapshot_gc_discard_and_busy(repo, cli, capsys, tmp_path):
    from review_run.google import locked

    first = cli("--preview")
    second = cli("--preview")
    assert len(snapshots(repo, capsys, "list")["snapshots"]) == 2
    with locked(repo.review_dir):
        assert snapshots(repo, capsys, rc=20)["error"] == "series_busy"
    result = snapshots(repo, capsys, "--discard", first["sha256"], rc=20)
    assert result["removed"] == 1 and result["pending"][0]["reason"] == "awaiting_approval"
    assert not Path(first["prompt"]).exists() and Path(second["prompt"]).exists()
    assert snapshots(repo, capsys, "--discard", second["sha256"])["removed"] == 1
    cli("--approve-input", second["sha256"], rc=20)
    assert not (tmp_path / "calls").exists()


def test_snapshot_gc_late_real_contract(repo, cli, capsys, tmp_path):
    from review_run.review_queue import Queue, home

    args, manifest = ready(repo, cli, tmp_path)
    control = tmp_path / "control"
    control.write_text(json.dumps(failure(7, "DEADLINE_EXCEEDED", "sent")))
    info = cli(*args, rc=20)
    Queue(home()).close(info["ticket"], str(repo.review_dir))
    assert snapshots(repo, capsys, rc=20)["pending"][0]["reason"] == "recover_required"
    assert snapshots(repo, capsys, "--discard", args[1], rc=20)["error"] == "cannot_discard"
    control.write_text("{}")
    late = cli("recover", rc=20)
    assert late["late"] and late["follow_up"] == []
    assert snapshots(repo, capsys, rc=20)["pending"][0]["reason"] == "ack_late_required"
    assert Path(manifest["prompt"]).exists()
    assert snapshots(repo, capsys, "--ack-late", late["request_id"])["removed"] == 1
    assert not Path(manifest["prompt"]).exists()
    assert cli("recover", rc=20)["late"]
    assert len((tmp_path / "sends").read_text().splitlines()) == 1


def test_snapshot_gc_resume_unlink(repo, cli, capsys, tmp_path, monkeypatch):
    args, manifest = ready(repo, cli, tmp_path)
    unlink = os.unlink

    def fail(name, **kwargs):
        if name == "prompt.md":
            raise PermissionError
        return unlink(name, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(os, "unlink", fail)
        assert cli(*args)["validated"]
    assert (Path(manifest["prompt"]).parent.parent / "deleting").exists()
    assert snapshots(repo, capsys)["removed"] == 1
    assert snapshots(repo, capsys)["removed"] == 0


@pytest.mark.parametrize("case", ["unknown", "link"])
def test_snapshot_gc_unsafe(repo, cli, capsys, tmp_path, case):
    preview = cli("--preview")
    folder = Path(preview["prompt"]).parent
    folder.chmod(0o700)
    other = tmp_path / "other"
    other.write_text("keep")
    if case == "unknown":
        (folder / "read-999.txt").touch()
    else:
        (folder / "prompt.md").unlink()
        (folder / "prompt.md").symlink_to(other)
    folder.chmod(0o500)
    assert snapshots(repo, capsys, "--discard", preview["sha256"], rc=20)["removed"] == 0
    assert folder.exists() and other.read_text() == "keep"


def test_snapshot_gc_series_isolation(repo, cli, capsys, tmp_path):
    first = cli("--preview")
    original = repo.review_dir
    repo.review_dir = repo.repo_root / ".workbench/other/gemini"
    second = cli("--preview")
    repo.review_dir = original
    assert snapshots(repo, capsys, "--discard", first["sha256"])["removed"] == 1
    assert Path(second["prompt"]).is_file()
    assert len(snapshots(repo, capsys, "list")["snapshots"]) == 1


def test_snapshot_gc_expiry_and_crash(repo, cli, capsys, monkeypatch):
    from review_run import snapshot, review_queue
    import time

    preview = cli("--preview")
    state = json.loads((repo.review_dir / "state.json").read_bytes())
    snapshot.reserve(repo, state["uuid"], review_queue.home())
    assert snapshots(repo, capsys, rc=20)["removed"] == 1
    created = snapshots(repo, capsys, "list")["snapshots"][0]["created"]
    monkeypatch.setattr(time, "time", lambda: created + 86400)
    assert snapshots(repo, capsys)["removed"] == 1
    assert not Path(preview["prompt"]).exists()


def test_snapshot_gc_commit_crash_real_contract(repo, cli, tmp_path, capsys, monkeypatch):
    from review_run import review_queue

    args, manifest = ready(repo, cli, tmp_path)

    def stop(*args):
        raise KeyboardInterrupt

    with monkeypatch.context() as mp:
        mp.setattr(review_queue.Queue, "end", stop)
        with pytest.raises(KeyboardInterrupt):
            cli(*args)
    assert Path(manifest["prompt"]).exists()
    assert snapshots(repo, capsys, rc=20)["pending"][0]["reason"] == "owner_active"
    monkeypatch.setattr(review_queue, "exited", lambda pid: True)
    assert snapshots(repo, capsys)["removed"] == 1
    assert cli("recover")["validated_count"] == 1
    assert len((tmp_path / "sends").read_text().splitlines()) == 1


def test_snapshot_versions(repo, cli):
    preview = cli("--preview")
    state = json.loads((repo.review_dir / "state.json").read_bytes())
    assert state["snapshot_version"] == 1
    assert not (repo.review_dir / "series").exists()
    assert (repo.review_dir / "snapshot-series").read_text() == state["uuid"]
    # The legacy initializer accepts only lock and review-response.md without its marker.
    assert {p.name for p in repo.review_dir.iterdir()} - {"lock", "review-response.md"}
    repo.review_dir = repo.repo_root / ".workbench/legacy/gemini"
    repo.review_dir.mkdir(parents=True)
    marker = repo.review_dir / "series"
    marker.write_text("legacy")
    assert cli("--approve-input", preview["sha256"], rc=20)["error"] == "legacy_series"
    assert cli("--preview", rc=20)["error"] == "legacy_series"
    assert marker.read_text() == "legacy" and not (repo.review_dir / "state.json").exists()


def test_snapshot_input_registration_branch(repo, cli, capsys, tmp_path):
    from review_run.cli import main

    head = git(repo.repo_root, "rev-parse", "HEAD")
    assert main(["queue", "register", "--kind", "spec", "--repo", str(repo.repo_root),
                 "--review-dir", str(repo.review_dir), "--expected-sha", head]) == 0
    ticket = json.loads(capsys.readouterr().out)["ticket"]
    git(repo.repo_root, "switch", "-qc", "same-commit")
    assert cli("--preview", "--queue-ticket", ticket, rc=20)["error"] == "worktree_changed"
    assert not (tmp_path / "calls").exists()


@pytest.mark.parametrize("kind", ["spec", "code"])
@pytest.mark.parametrize("source", ["control", "catalog", "note"])
def test_snapshot_metrics_stale_detail(repo, cli, tmp_path, canonical, source, kind):
    from review_run.review_queue import Queue, home, metrics

    if kind == "code":
        code_packet(repo)
    if source == "catalog":
        pin_canonical(repo, canonical)
    note = repo.review_dir / "review-response.md"
    if source == "note":
        note.write_text("response")
    ticket = Queue(home()).register(str(repo.review_dir), git(repo.repo_root, "rev-parse", "HEAD"))
    args, _ = ready(repo, cli, tmp_path, "--queue-ticket", ticket)
    {"control": repo.packet_path, "catalog": canonical, "note": note}[source].write_text("tampered")
    info = cli(*args, rc=20)
    assert info["gemini"] == "stale"
    assert not any(ticket in text for text in (json.dumps(info), Path(info["failed_run"]).read_text()))
    assert json.loads(Path(info["failed_run"]).read_bytes())["detail"] == source + "_changed"
    assert metrics(home() / "review-queue.jsonl")["stale"] == 1
    assert not (tmp_path / "calls").exists()


def test_snapshot_gc_discard_waiting_ticket(repo, cli, capsys):
    from review_run.review_queue import Queue, home

    q = Queue(home())
    key = q.register(str(repo.review_dir), git(repo.repo_root, "rev-parse", "HEAD"))
    preview = cli("--preview", "--queue-ticket", key)
    assert snapshots(repo, capsys, "--discard", preview["sha256"], rc=20)["removed"] == 0
    q.close(key, str(repo.review_dir))
    assert snapshots(repo, capsys)["removed"] == 1


def test_snapshot_limit_concurrent_processes(repo, tmp_path):
    script = """
import sys
from pathlib import Path
from types import SimpleNamespace
from review_run.snapshot import reserve
from review_run.backends.gemini_web import Stop
root = Path(sys.argv[1])
cfg = SimpleNamespace(review_dir=root, repo_root=root)
print("ready", flush=True)
sys.stdin.readline()
try:
    print(reserve(cfg, sys.argv[2], root / 'home')['id'])
except Stop as e:
    print(e)
"""
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    workers = [subprocess.Popen([sys.executable, "-c", script, str(tmp_path), str(n)], env=env,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) for n in range(5)]
    try:
        for child in workers:
            assert child.stdout.readline() == "ready\n"
        for child in workers:
            child.stdin.write("go\n")
            child.stdin.flush()
    finally:
        results = [child.communicate()[0].strip() for child in workers]
    assert all(child.returncode == 0 for child in workers)
    assert results.count("snapshot_busy") == 1 and len(set(results)) == 5
    assert len(json.loads((tmp_path / "home/snapshots.json").read_bytes())) == 4


def test_snapshot_pin_control_during_seal(repo, cli, monkeypatch):
    from review_run.backends import gemini_web as web

    original = web.seal

    def change(*args):
        result = original(*args)
        repo.packet_path.write_text("{}")
        return result

    monkeypatch.setattr(web, "seal", change)
    assert cli("--preview", rc=20)["error"] == "control_changed"


def test_snapshot_limit_change_count(repo, cli, monkeypatch):
    from review_run.backends import gemini_web as web

    assert web.MAX_CHANGES == 1536
    monkeypatch.setattr(web, "MAX_CHANGES", 12)
    root = repo.repo_root
    for n in range(13):
        (root / f"old{n}").write_text("deleted\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "add")
    base = git(root, "rev-parse", "HEAD")
    for n in range(13):
        (root / f"old{n}").unlink()
        if n >= 10:
            git(root, "commit", "-qam", "delete")
            code_packet(repo)
            packet = json.loads(repo.packet_path.read_text())
            packet["range"] = base + ".." + git(root, "rev-parse", "HEAD")
            repo.packet_path.write_text(json.dumps(packet))
            repo.review_dir = root / ".workbench" / str(n) / "gemini"
            info = cli("--preview", rc=20 if n == 12 else 0)
            if n == 12:
                assert info["error"] == "snapshot_limit"
            else:
                assert Path(info["files"][-1]["path"]).read_text().count("-deleted") == n + 1


def test_snapshot_input_deleted_patch_name(repo, cli):
    root = repo.repo_root
    path = root / "diff.patch"
    path.write_text("old")
    git(root, "add", path.name)
    git(root, "commit", "-qm", "old")
    path.unlink()
    git(root, "commit", "-qam", "removed")
    code_packet(repo)
    assert cli("--preview", rc=20)["error"] == "ambiguous_patch"


def test_snapshot_pin_owner_changed(repo, cli, tmp_path):
    args, manifest = ready(repo, cli, tmp_path)
    owner = Path(manifest["prompt"]).parent.parent / "owner.json"
    data = json.loads(owner.read_bytes())
    owner.chmod(0o600)
    owner.write_text(json.dumps(dict(data, created=0)))
    owner.chmod(0o400)
    assert cli(*args, rc=20)["gemini"] == "stale"
    assert not (tmp_path / "calls").exists()


def test_preview_concurrent_workbench_output(repo, cli, monkeypatch):
    from review_run.backends import gemini_web

    root = repo.repo_root
    (root / ".gitignore").write_text("/.workbench/gemini/\n/.workbench/*.json\n")
    git(root, "commit", "-qam", "ignore only this review and controls")
    clean = json.loads(subprocess.check_output([
        sys.executable, str(repo.contract_dir / "worktree-digest.py"), "--repository", str(root)
    ]))
    other = root / ".workbench/opus/latest.meta.json"
    other.parent.mkdir()
    seal = gemini_web.seal

    def publish_during_preview(*args, **kwargs):
        result = seal(*args, **kwargs)
        other.write_text("{}")
        return result

    monkeypatch.setattr(gemini_web, "seal", publish_during_preview)
    preview = cli("--preview")
    assert json.loads(Path(preview["manifest"]).read_bytes())["fixed"]["tree"] == clean
    assert git(root, "ls-files", "--others", "--exclude-standard") == ".workbench/opus/latest.meta.json"
    (root / ".workbench-other").touch()
    assert cli("--preview", rc=20)["error"] == "worktree_changed"


def test_snapshot_input_index_only_dirty(repo, cli):
    root = repo.repo_root
    doc = root / "doc.md"
    original = doc.read_bytes()
    doc.write_text("staged")
    git(root, "add", "doc.md")
    doc.write_bytes(original)
    assert not git(root, "diff", "HEAD")
    assert cli("--preview", rc=20)["error"] == "worktree_changed"


def test_snapshot_limit_nested_control(repo, cli):
    raw = repo.packet_path.read_text()[:-1]
    repo.packet_path.write_text(raw + ',"extra":' + "[" * 1500 + "]" * 1500 + "}")
    assert cli("--preview", rc=20)["error"] == "snapshot_limit"


@pytest.mark.parametrize("scenario", ["gate_first", "approval_first", "direct", "release", "cancel"])
def test_google_real_contract_hold_deadlines(repo, cli, tmp_path, monkeypatch, capsys, scenario):
    from functools import partial
    from types import SimpleNamespace
    from review_run import review_queue as rq
    from review_run.cli import main

    now = [0]
    monkeypatch.setenv("REVIEW_RUN_GEMINI_WAIT_SECONDS", "400")
    monkeypatch.setattr(rq, "Queue", partial(rq.Queue, clock=lambda: now[0]))
    options = ["--repo", str(repo.repo_root), "--review-dir", str(repo.review_dir)]
    head = git(repo.repo_root, "rev-parse", "HEAD")

    def command(action, *args):
        assert main(["queue", action, *args]) == 0
        return json.loads(capsys.readouterr().out)

    def gate(key):
        result = command("gate", *options, "--ticket", key)
        assert result["phase"] == "done" and "error" not in result
        assert result["gemini"] == result["outcome"] == "queue_timeout"
        return result

    command("hold")
    early = command("register", *options, "--expected-sha", head)["ticket"]
    now[0] = 10
    key = None
    if scenario != "direct":
        key = command("register", *options, "--expected-sha", head)["ticket"]
    args, _ = ready(repo, cli, tmp_path, *(["--queue-ticket", key] if key else []))
    steps = iter([300, 310, 399, 400, 409, 411 if scenario == "direct" else 410])

    def tick(_):
        now[0] = next(steps)
        if now[0] == 399:
            assert command("status", *options, "--ticket", early)["phase"] == "waiting"
        if now[0] == 400:
            assert gate(early)["deadline"] == 400
        if now[0] == 409:
            assert not (tmp_path / "calls").exists()
            if key:
                assert command("status", *options, "--ticket", key)["phase"] == "waiting"
            if scenario == "release":
                command("release-hold")
            elif scenario == "cancel":
                command("cancel", *options, "--ticket", key)
        if now[0] == 410 and scenario == "gate_first":
            assert gate(key)["deadline"] == 410

    monkeypatch.setattr(rq, "time", SimpleNamespace(sleep=tick))
    result = cli(*args, rc=0 if scenario == "release" else 20)
    assert key is None or key == result["ticket"]
    command("release-hold")
    assert gate(early) == gate(early)
    if scenario == "release":
        assert len((tmp_path / "sends").read_text().splitlines()) == 1
    else:
        assert not (tmp_path / "calls").exists()
        if scenario == "cancel":
            assert result["gemini"] == "cancelled"
        else:
            assert result["gemini"] == "queue_timeout"
            assert gate(result["ticket"])["deadline"] == 410
            assert not (repo.review_dir / "latest.meta.json").exists()
    events = [json.loads(line) for line in (rq.home() / "review-queue.jsonl").read_text().splitlines()]
    for event, count in [("congested", 2), ("gave_up", 1 if scenario in ("cancel", "release") else 2)]:
        ids = [e["id"] for e in events if e["event"] == event]
        assert len(ids) == len(set(ids)) == count


def sensitive_examples():
    fake = "Fake1234" * 2
    matches = [
        "API_KEY" + "=" + "'sample-value'",
        '"access_token"' + ': ' + '"sample-value"',
        "-----BEGIN OPENSSH " + "PRIVATE KEY-----",
        "-----BEGIN " + "PRIVATE KEY-----",
        "auth-token" + " = " + '"a"',
        "passwd" + ": " + "'two words'",
        "refreshToken" + "=" + '"changeme"',
        "bearer_token" + "=" + "fake-1234567890a",
        "secret" + ": " + "1Fake234567890ab",
        "sk-" + fake,
        "ghp_" + fake,
        "github_pat_" + fake,
        "glpat-" + fake,
        "AKIA" + fake.upper(),
        "AIza" + fake,
        "xoxb-" + fake,
        "token" + " = get_token(), password" + "=" + "'fake'",
        "api_key" + ": str = " + '"fake"',
        "token" + "=" + r"'it\'s fake'",
        "token" + "=" + '"xxx"',
        "'password'" + " => " + "'fake'",
        "password" + " := " + '"fake"',
        "password" + " = b" + '"fake"',
        "token" + " := rb" + "'fake'",
        "token" + " = @" + '"fake"',
        "token" + " := " + "`" + "fake" + "`",
        "secret" + " = r" + '"""fake"""',
        "DB_PASSWORD" + "=hunter2", "+export APP_KEY_2" + "=x", "-_TOKEN" + "=0",
        "export MYSECRETNAME" + "=ref", "DB_PASSWD" + "=${NAME}",
    ]
    allowed = [
        "api_key: str", "token = get_token()", "password=args.password",
        "secret: Optional[str] = None", '"token": token', "token: 要求の識別子",
        'token = config["token"]', 'API_KEY = os.getenv("API_KEY")',
        "password = os.environ['PASSWORD']", "secret: null", "passwd = False",
        "token = 12345678901234567890", "token = refresh_token_v20261218",
        "secret: Optional[TokenV20261218]", "token = ''", 'token = "<TOKEN>"',
        'password: "${PASSWORD}"', 'secret = "***"', "api-key=fake-1234567890",
        "ghp_" + fake[:15], 'token == "fake"', "password = 0x1234567890abcdef",
        "token = 1.23456789012345e-10", "token = get_token_v20261218().value",
        "'token' => $token", "token := get_token()", "token = bytes_value",
        'password = b""', 'token = rb"<TOKEN>"',
        "password=example", "connect(password=example)", "DB_PASSWORD" + "=", 'DB_PASSWORD=""',
        "DB_USER=example", "db_PASSWORD=example",
    ]
    for letter, values in (("P", matches), ("N", allowed)):
        for index, value in enumerate(values, 1):
            yield pytest.param(value, letter == "P", id=f"{letter}{index:02}")


def check_sensitive(value, reject, code=64):
    from review_run.backends.gemini_web import Stop, text_only

    if reject:
        with pytest.raises(Stop) as error:
            text_only(value.encode(), code)
        assert (str(error.value), error.value.code) == ("unsafe_input", 20)
    else:
        assert text_only(value.encode(), code) is None


@pytest.mark.parametrize("code", [20, 64])
@pytest.mark.parametrize("value,reject", list(sensitive_examples()))
def test_sensitive_examples(value, reject, code):
    check_sensitive(value, reject, code)


@pytest.mark.parametrize("key", [
    "token", "password", "passwd", "secret",
    *(left + sep + right for left, right in [
        ("api", "key"), ("access", "token"), ("refresh", "token"),
        ("auth", "token"), ("bearer", "token"),
    ] for sep in ("", "-", "_")),
])
@pytest.mark.parametrize("op", ["=", ":", ":=", "=>"])
def test_sensitive_key(key, op):
    stem = key.upper() + "'\t" + op + "\r\n"
    for value, reject in [("'fake'", True), ("fake-1234567890a", True), ("args.field", False)]:
        check_sensitive("_" + stem + value, reject)
        # A separated suffix is also a standalone token key.
        suffix = key.endswith(("_token", "-token"))
        check_sensitive("9" + stem + value, reject and suffix)
        check_sensitive(key + "s" + op + value, False)


@pytest.mark.parametrize("prefix", ["", "b", "r", "u", "f", "t", "br", "rb", "fr", "rf",
                                    "tr", "rt", "ur", "ru", "L", "u8", "@", "$", "$@", "@$"])
@pytest.mark.parametrize("quote", ["'", '"', "'''", '"""'])
def test_sensitive_quotes(prefix, quote):
    for form in (prefix, prefix.swapcase()):
        stem = "token" + "=" + form
        check_sensitive(stem + "ref", False)
        for body in ("", "<FAKE_2>", "${FAKE}", "****", " ", "0", "null", "fake", "**", "<X>!"):
            check_sensitive(stem + quote + body + quote, body not in ("", "<FAKE_2>", "${FAKE}", "****"))
        check_sensitive(stem + quote + "fake", False)
        check_sensitive(stem + quote + "fake\\\r\n" + quote, False)
        check_sensitive(stem + quote + "fake\\" + quote, False)
        check_sensitive(stem + quote + "fake\\\\" + quote, True)


@pytest.mark.parametrize("prefix", ["sk-", "ghp_", "github_pat_", "glpat-", "AKIA", "AIza",
                                    "xoxa-", "xoxb-", "xoxp-", "xoxr-"])
def test_sensitive_known(prefix):
    body = "FAKE1234" * 2
    value = prefix + body
    for n in (15, 16, 17):
        check_sensitive(prefix + (body + "A")[:n], n == 16 or (n == 17 and prefix != "AKIA"))
    for left in ("_", "x", "9"):
        check_sensitive(left + value, False)
    check_sensitive("token=ref\n-" + value, True)
    check_sensitive("token" + "=" + value, True)
    check_sensitive(prefix.swapcase() + body, False)
    check_sensitive(prefix + "_" * 18, False)
    check_sensitive(prefix + "_" * 18 + "1", prefix != "AKIA")
    check_sensitive(value + "_", prefix != "AKIA")
    check_sensitive(prefix + body.lower(), prefix != "AKIA")


def test_sensitive_boundaries():
    bare = "fake-1234567890a"
    for end in (" ", "\t", "\v", "\f", "\r", "\n", '"', "'", "`", ",", ";", ")", "]", "}", ""):
        for padding in ("", "=", "=="):
            check_sensitive("token" + "=" + bare + padding + end, True)
            check_sensitive("token" + "=" + bare[:-1] + padding + end, False)
    for value in (
        bare + "===", bare + "=a", bare + ".attr", bare + "[0]", bare + "()", "true",
        "0XFA_1234567890_ABC", "0B10_10101010101010", "0O123456701234567",
        "123_4567890123E-1_2", "1234567890123e+42", "1" * 16, "a-" * 8, "_1" + bare,
        "b`fake`", "``", "`fake\\`", "'a\n'", '"${X}"', "'''fake''",
    ):
        check_sensitive("token" + "=" + value, False)
    for value in ("`fake`", "`a\\`b`", "'${X}x'", "'<a.b>'", "'***x'", "1" + "a" * 15):
        check_sensitive("token" + "=" + value, True)
    for op in ("==", "::", ": T ==", ": T\n=", ": T[A,B] ="):
        check_sensitive("password" + op + "'fake'", False)
    check_sensitive("token:\tmod.T[x.Y]\t=\r\n" + "'fake'", True)
    check_sensitive('"token":\r\n' + '"fake"', True)
    check_sensitive("-----BEGIN " + "PUBLIC KEY-----", False)
    for match in ("-----begin rsa 2 " + "private key-----", "token" + "=" + bare,
                  "token" + "=" + "'fake'", "ghp_" + "Fake1234" * 2):
        check_sensitive("token=ref token='' " + match, True)


def test_sensitive_env_lines():
    for word in ("KEY", "TOKEN", "SECRET", "PASSWORD", "PASSWD"):
        for name in (word + "S", "MY" + word + "2", "_" + word):
            check_sensitive(name + "=x", True)
    stem = "DB_PASSWORD" + "="
    for end in ("\r", "\n", "\r\n", ""):
        for prefix in ("+", "-", " ", ""):
            check_sensitive("safe\r" + prefix + "\ufeff \texport\t " + stem + "x" + end, True)
    for value in ("", " \t", "''", ' ""\t'):
        check_sensitive(stem + value + "\nexample", False)
    for value in ("' '", "***", "=x", ">x", "# comment", "\u3000"):
        check_sensitive(stem + value, True)
    for prefix in ("++", "x ", "1", "EXPORT ", "export ", "\ufeff\ufeff", "\v"):
        check_sensitive(prefix + "export " + stem + "x", False)
    for name in ("DB_PASSWORD ", "DB_PASSWORDs", "DB_USER", "9TOKEN"):
        check_sensitive(name + "=example", False)


@pytest.mark.parametrize("size", [65536, 1048576])
@pytest.mark.parametrize("kind", ["space", "quote", "keys", "prefix", "pem", "env"])
def test_sensitive_long(kind, size):
    script = r"""
import sys
from review_run.backends.gemini_web import text_only, Stop

size = int(sys.argv[2])
start, unit = {
    "space": (b"token" + b"=", b" "),
    "quote": (b"token" + b"='", b"\\'"),
    "keys": (b"", b"token" + b"="),
    "prefix": (b"", b"ghp__________________ "),
    "pem": (b"-----BEGIN ", b"ABC "),
    "env": (b"KEY", b"A"),
}[sys.argv[1]]
raw = (start + unit * (size // len(unit) + 1))[:size]
text_only(raw, 64)
try:
    tail = b"DB_PASSWORD" + b"=hunter2" if sys.argv[1] == "env" else b"API_KEY" + b"=" + b"'sample-value'"
    text_only(raw + b"\n" + tail, 64)
except Stop as error:
    assert (str(error), error.code) == ("unsafe_input", 20)
else:
    raise AssertionError("missed final value")
"""
    subprocess.run([sys.executable, "-c", script, kind, str(size)], check=True, timeout=10,
                   cwd=Path(__file__).resolve().parents[1] / "src")


@pytest.mark.parametrize("kind", ["code", "quality-gate"])
def test_sensitive_annotation_preview(repo, cli, kind):
    root = repo.repo_root
    value = "api_key: str\npassword=example\nconnect(password=example)"
    (root / "types.py").write_text(value)
    git(root, "add", "types.py")
    git(root, "commit", "-qm", "annotation")
    if kind == "code":
        code_packet(repo)
    else:
        repo.kind = kind
        repo.campaign_path, repo.packet_path = repo.packet_path.with_name("campaign.json"), None
    source = repo.packet_path or repo.campaign_path
    packet = json.loads(source.read_bytes())
    packet["objective"] = value
    source.write_text(json.dumps(packet))
    assert Path(cli("--preview")["manifest"]).is_file()


@pytest.mark.parametrize("kind", ["spec", "code", "quality-gate"])
def test_sensitive_inspection_order(repo, canonical, monkeypatch, kind):
    from review_run.backends import gemini_web as web

    root = repo.repo_root
    repo.kind = kind
    previous = []
    changes = []
    if kind == "code":
        for old in ("base", "previous"):
            (root / "modify").write_text(old + "\n")
            (root / "remove").write_text("remove-" + old + "\n")
            git(root, "add", "modify", "remove")
            git(root, "commit", "-qm", old)
            previous.append(git(root, "rev-parse", "HEAD"))
        (root / "modify").write_text("new\n")
        (root / "add").write_text("added\n")
        (root / "remove").unlink()
        git(root, "add", "-A")
        git(root, "commit", "-qm", "update")
        code_packet(repo)
        for start, old in zip(reversed(previous), ("previous", "base"), strict=True):
            changes.extend([b"added\n", (old + "\n").encode(), b"new\n", ("remove-" + old + "\n").encode(),
                            subprocess.check_output(["git", "diff", "--no-renames", start, "HEAD"], cwd=root)])
        previous = previous[:1] + [git(root, "rev-parse", "HEAD")]
        changes.append(b"Empty diff\n")
    elif kind == "quality-gate":
        changes = [b".workbench/\n", subprocess.check_output(["git", "diff", "HEAD~", "HEAD"], cwd=root)]
    pin_canonical(repo, canonical)
    note = repo.review_dir / "review-response.md"
    if kind == "spec":
        repo.response_note = note = repo.review_dir / "explicit.md"
    note.write_bytes(b"note-marker\r\n")
    seen = []
    original = web.text_only

    def record(raw, code, *location):
        seen.append((raw, code))
        return original(raw, code, *location)

    monkeypatch.setattr(web, "text_only", record)
    data = web.collect(repo, previous)
    expected = [
        ((repo.packet_path or repo.campaign_path).read_bytes(), 20),
        ((root / "doc.md").read_bytes(), 64),
        (canonical.read_bytes(), 64),
        *((raw, 20) for raw in changes), (note.read_bytes(), 64),
    ]
    assert seen == expected
    result = web.preview(repo, data, {"n": 1})
    prompt = Path(result["prompt"]).read_bytes()
    assert b"\r" not in prompt
    assert seen == expected + [(raw, 20) for raw in data.files.values()] + [(prompt, 20)]


@pytest.mark.parametrize("location,form", [
    (location, form)
    for location in ("doc", "packet", "campaign", "old", "new", "deleted", "note")
    for form in (("quoted", "env", "multiline", "nested") if location in ("packet", "campaign")
                 else ("quoted", "env"))
])
def test_sensitive_no_disclosure(repo, cli, fake, tmp_path, capsys, location, form):
    root = repo.repo_root
    marker = "FakeOnly987Unique"
    value = "fake-context " + "token" + "='" + marker + "'"
    if form != "quoted":
        marker = "hunter2"
        value = "DB_PASSWORD" + "=" + marker
        if form == "multiline":
            value = "fake-context\n" + value
    if location == "doc":
        (root / "doc.md").write_text(value)
        git(root, "commit", "-qam", "doc")
    elif location in ("packet", "campaign"):
        if location == "campaign":
            repo.kind = "quality-gate"
            repo.campaign_path, repo.packet_path = repo.packet_path.with_name("campaign.json"), None
        source = repo.packet_path or repo.campaign_path
        obj = json.loads(source.read_bytes())
        if form == "nested":
            obj["private"] = [{"inner": value}]
        else:
            obj["objective"] = value
        source.write_text(json.dumps(obj))
    elif location == "note":
        (repo.review_dir / "review-response.md").write_text(value)
    else:
        path = root / "change"
        path.write_text("old" if location == "new" else value)
        git(root, "add", "change")
        git(root, "commit", "-qm", "old")
        if location == "deleted":
            path.unlink()
        else:
            path.write_text(value if location == "new" else "new")
        git(root, "commit", "-qam", "change")
        code_packet(repo)

    diagnostic = check_rejected_preview(repo, fake, tmp_path, capsys, marker, "unsafe_input", 20)
    source_name = {"old": "before", "deleted": "before", "new": "after", "doc": "document"}.get(location, location)
    expected = {"doc": root / "doc.md", "packet": repo.packet_path, "campaign": repo.campaign_path,
                "note": repo.review_dir / "review-response.md"}.get(location, root / "change")
    assert diagnostic == dict(check="secret_assignment" if form == "quoted" else "env_assignment",
                              source=source_name, path=str(expected.relative_to(root)))


def check_rejected_preview(repo, fake, tmp_path, capsys, marker, reason, code):
    from review_run.backends.gemini_web import Stop, collect
    from review_run.cli import main

    with pytest.raises(Stop) as error:
        collect(repo)
    assert (str(error.value), error.value.code) == (reason, code)
    source_arg = (["--packet", str(repo.packet_path)] if repo.packet_path
                  else ["--campaign", str(repo.campaign_path)])
    if repo.response_note:
        source_arg.extend(["--response-note", str(repo.response_note)])
    assert main(["run", "--repo", str(repo.repo_root), "--review-dir", str(repo.review_dir),
                 "--kind", repo.kind, "--provider", "google", "--model", "neon",
                 "--gemini-cmd", str(fake), *source_arg, "--preview"]) == code
    output = capsys.readouterr()
    assert json.loads(output.out)["error"] == reason
    diagnostic = json.loads(output.out)["diagnostic"]
    assert json.loads(output.err) == diagnostic
    if reason == "unsafe_path":
        assert diagnostic == dict(check=reason, path="[redacted]", source="path")
    diagnostics = [(output.out + output.err).encode()]
    diagnostics.extend(p.read_bytes() for p in repo.review_dir.rglob("*")
                       if p.is_file() and p.name != "review-response.md")
    for raw in diagnostics:
        assert marker.encode() not in raw and b"fake-context" not in raw
    for name in ("calls", "sends"):
        assert not (tmp_path / name).exists()
    return diagnostic


def test_sensitive_error_priority():
    from review_run.backends.gemini_web import Stop, text_only

    match = b"password" + b"='fake'"
    for raw, expected in [(match + b"\xff", 64), (match + b"\0", 20), (b"\0", 64)]:
        with pytest.raises(Stop) as error:
            text_only(raw, 64)
        assert (str(error.value), error.value.code) == ("unsafe_input", expected)


def test_env_previous_only(repo, monkeypatch):
    from review_run.backends import gemini_web as web

    root = repo.repo_root
    path = root / ".envrc"
    path.write_text("DB_USER=example")
    git(root, "add", path.name)
    git(root, "commit", "-qm", "previous")
    previous = git(root, "rev-parse", "HEAD")
    path.unlink()
    git(root, "commit", "-qam", "remove")
    original = web.read_git_blob

    def read(root, head, name):
        assert name != path.name
        return original(root, head, name)

    monkeypatch.setattr(web, "read_git_blob", read)
    with pytest.raises(web.Stop) as error:
        web.collect(repo, [previous])
    assert (str(error.value), error.value.code) == ("unsafe_path", 20)


@pytest.mark.parametrize("name,change", [
    (".env", "add"), ("dir/.ENV.dev", "modify"), (".env.example", "delete"),
    (".envlocal", "rename"), (".environment/file", "add"), (".envrc", "empty"),
    (".envrc", "gate"), ("x.env", "add"),
])
def test_env_diff(repo, cli, fake, tmp_path, capsys, monkeypatch, name, change):
    from review_run.backends import gemini_web as web

    root = repo.repo_root
    path = root / name
    path.parent.mkdir(exist_ok=True)
    if change in ("modify", "delete", "rename"):
        path.write_text("DB_USER=example")
        git(root, "add", name)
        git(root, "commit", "-qm", "old")
    if change == "delete":
        path.unlink()
    elif change == "rename":
        path.rename(root / "ordinary")
    else:
        path.write_text("" if change == "empty" else "DB_USER=example\nfake-context")
    git(root, "add", "-A")
    git(root, "commit", "-qm", change)
    if change == "gate":
        repo.kind = "quality-gate"
        repo.campaign_path, repo.packet_path = repo.packet_path.with_name("campaign.json"), None
    else:
        code_packet(repo)
    if name == "x.env":
        assert Path(cli("--preview")["manifest"]).is_file()
        return
    original = web.read_git_blob

    def read(root, head, candidate):
        assert candidate != name
        return original(root, head, candidate)

    monkeypatch.setattr(web, "read_git_blob", read)
    check_rejected_preview(repo, fake, tmp_path, capsys, "example", "unsafe_path", 20)


@pytest.mark.parametrize("location", ["documents", "authority_paths", "packet", "campaign", "note"])
def test_env_preview_inputs(repo, cli, fake, tmp_path, capsys, location):
    if location in ("authority_paths", "campaign"):
        repo.kind = "quality-gate"
        repo.campaign_path, repo.packet_path = repo.packet_path.with_name("campaign.json"), None
    source = repo.packet_path or repo.campaign_path
    obj = json.loads(source.read_bytes())
    value = "DB_USER=example"
    if location in ("documents", "authority_paths"):
        root = repo.repo_root
        (root / ".envrc").write_text(value)
        git(root, "add", ".envrc")
        git(root, "commit", "-qm", "document")
        obj[location] = [dict(role="spec", path=".envrc")] if location == "documents" else [".envrc"]
        source.write_text(json.dumps(obj))
    elif location == "note":
        repo.response_note = source.with_name(".envrc")
        repo.response_note.write_text(value)
    else:
        path = source.with_name(".envrc")
        path.write_text(json.dumps(dict(obj, objective=value)))
        if location == "packet":
            repo.packet_path = path
        else:
            repo.campaign_path = path
    check_rejected_preview(repo, fake, tmp_path, capsys, "example", "unsafe_path", 64)


def test_env_canonical(repo, canonical, cli, fake, tmp_path, capsys):
    doc = canonical.parent / ".envlocal" / canonical.name
    doc.parent.mkdir()
    doc.write_text("DB_USER=example")
    git(canonical.parent, "add", ".")
    git(canonical.parent, "commit", "-qm", "document")
    pin_canonical(repo, doc)
    check_rejected_preview(repo, fake, tmp_path, capsys, "example", "unsafe_path", 64)


@pytest.mark.parametrize("control", ["packet", "note"])
def test_env_approval_rechecks_control_path(repo, control):
    from review_run.backends.gemini_web import Stop, collect
    from review_run.google import check_controls

    repo.response_note = repo.packet_path.with_name("note.md")
    repo.response_note.write_text("DB_USER=example")
    fixed = collect(repo).fixed
    binding = fixed["response_note"] if control == "note" else fixed["bindings"]["spec_binding_source"]
    path = Path(binding["path"])
    binding["path"] = str(path.rename(path.with_name(".envrc")))
    with pytest.raises(Stop) as error:
        check_controls(repo, fixed, False)
    assert (str(error.value), error.value.code) == ("unsafe_path", 20)


@pytest.mark.parametrize("raw,check", [
    (b"\xff", "utf8"), (b"\0", "nul"), (b"-----BEGIN " + b"PRIVATE KEY-----", "private_key"),
    (b"ghp_" + b"a" * 17, "known_token"), (b"password: str = " + b"'fake'", "secret_assignment"),
])
def test_document_diagnostic(repo, cli, raw, check):
    (repo.repo_root / "doc.md").write_bytes(raw)
    git(repo.repo_root, "commit", "-qam", "doc")
    info = cli("--preview", rc=64 if check in ("utf8", "nul") else 20)
    assert info["diagnostic"] == dict(source="document", check=check, path="doc.md")


@pytest.mark.parametrize("name", ["/tmp/a", "a//b", ".", "../a", "a/鍵", "a b", "a/.ENVrc",
                                  "ghp_" + "x" * 16, "a" * 32, "ab/" * 86 + "a"])
def test_redacted_diagnostic(name):
    from review_run.backends.gemini_web import diagnostic_for

    assert diagnostic_for("nul", name, "document")["path"] == "[redacted]"


def test_untracked_diagnostic(repo, cli):
    packet = json.loads(repo.packet_path.read_bytes())
    packet["documents"][0]["path"] = ".workbench/missing.md"
    repo.packet_path.write_text(json.dumps(packet))
    (repo.repo_root / ".workbench/missing.md").write_text("ignored")
    assert cli("--preview", rc=20)["diagnostic"] == dict(
        source="document", path=".workbench/missing.md", check="untracked_input")


@pytest.mark.parametrize("source,name", [("patch", "diff.patch"), ("copy", "read-0.txt"), ("prompt", "prompt.md"),
                                         ("before", "previous.txt")])
def test_generated_diagnostic(repo, monkeypatch, source, name):
    from review_run.backends import gemini_web as web

    root = repo.repo_root
    if source == "before":
        path = root / name
        path.write_bytes(b"\0")
        git(root, "add", name)
        git(root, "commit", "-qm", "previous")
        previous = git(root, "rev-parse", "HEAD")
        path.unlink()
        git(root, "commit", "-qam", "remove")
    elif source == "patch":
        code_packet(repo)
        original = web.git
        monkeypatch.setattr(web, "git", lambda root, *args: b"\0" if args[0] == "diff" and "--name-status" not in args
                            else original(root, *args))
    else:
        data = web.collect(repo)
        if source == "copy":
            data.files["doc.md"] = b"\0"
        else:
            data.instructions += "\0"
    with pytest.raises(web.Stop) as caught:
        if source in ("before", "patch"):
            web.collect(repo, [previous] if source == "before" else [])
        else:
            web.preview(repo, data, {"n": 1})
    assert caught.value.diagnostic == dict(source=source, path=name, check="nul")


def test_stale_diagnostic(repo, cli, tmp_path):
    args, _ = ready(repo, cli, tmp_path)
    repo.packet_path.rename(repo.packet_path.with_suffix(".saved"))
    repo.packet_path.symlink_to(repo.packet_path.with_suffix(".saved"))
    info = cli(*args, rc=20)
    assert info["diagnostic"] == dict(source="path", path="[redacted]", check="unsafe_path")
    assert json.loads(Path(info["failed_run"]).read_bytes())["diagnostic"] == info["diagnostic"]
    assert not (tmp_path / "calls").exists()


def test_diagnostic_write_failure(monkeypatch):
    import sys
    from review_run.google import Stop, error_result

    def broken(_):
        raise OSError

    monkeypatch.setattr(sys.stderr, "write", broken)
    code, info = error_result(Stop("unsafe_path", 64))
    assert (code, info["error"], info["diagnostic"]["path"]) == (64, "unsafe_path", "[redacted]")


def test_fixed_reference_preview(repo, cli):
    path = repo.repo_root / "sample.md"
    for label in ("old", "new"):
        path.write_text(label + "\napi_key" + " = " + '"file:〈専用ディレクトリ〉/client-key"\n')
        git(repo.repo_root, "add", path.name)
        git(repo.repo_root, "commit", "-qm", label)
    code_packet(repo)
    assert Path(cli("--preview")["manifest"]).is_file()


def test_fixed_reference_boundaries():
    value = "file:〈専用ディレクトリ〉/client-key"
    quoted = '"' + value + '"'
    stem = "password" + "="
    check_sensitive(stem + quoted, False)
    for other in (value.replace("〈専用ディレクトリ〉", "/tmp"), "x" + value, value + "x",
                  value.replace("/", r"\/")):
        check_sensitive(stem + '"' + other + '"', True)
    for quote in ("'", "`", '"""'):
        check_sensitive(stem + quote + value + quote, True)
    for prefix in ("r", "b", "u8", "@", "$"):
        check_sensitive(stem + prefix + quoted, True)
    for extra in (" password" + "='fake'", "\nDB_PASSWORD" + "=" + quoted, " ghp_" + "a" * 17):
        check_sensitive(stem + quoted + extra, True)


@pytest.mark.parametrize("scenario", ["alone", "poll", "validation", "recover"])
@pytest.mark.parametrize("fail", [False, True], ids=["pass", "p1"])
@pytest.mark.parametrize("offset", [0, -0.25, 0.25])
def test_google_real_contract_publish_deadline(repo, cli, tmp_path, monkeypatch, capsys, scenario, fail, offset):
    from review_run import google, review_queue

    now = review_queue.time.time()
    deadline = now + 1800
    monkeypatch.setenv("REVIEW_RUN_GEMINI_WAIT_SECONDS", "1800")
    init = review_queue.Queue.__init__
    monkeypatch.setattr(review_queue.Queue, "__init__", lambda self, path: init(self, path, clock=lambda: now))
    args, _ = ready(repo, cli, tmp_path, fail=fail)
    queue = review_queue.Queue(review_queue.home())
    path = str(repo.review_dir)
    if scenario == "recover":
        control = tmp_path / "control"
        control.write_text(json.dumps(failure(7, "DEADLINE_EXCEEDED", "sent")))
        ticket = cli(*args, rc=20)["ticket"]
        control.write_text("{}")
        monkeypatch.setenv("REVIEW_RUN_GEMINI_WAIT_SECONDS", "3600")
        args = ["recover"]
        now = deadline + offset
    elif scenario == "validation":
        validate = google.validate

        def validating(*args):
            nonlocal now
            result = validate(*args)
            now = deadline + offset
            return result

        monkeypatch.setattr(google, "validate", validating)
    else:
        invoke = google.web.invoke

        def answering(row, op):
            nonlocal now
            result = invoke(row, op)
            if scenario == "poll":
                now = deadline - 0.5
                class BetweenPolls(Exception):
                    pass

                def pause(seconds):
                    raise BetweenPolls

                with monkeypatch.context() as mp:
                    mp.setattr(review_queue.time, "sleep", pause)
                    with pytest.raises(BetweenPolls):
                        queue.gate(row["queue_ticket"], path)
            now = deadline + offset
            return result

        monkeypatch.setattr(google.web, "invoke", answering)

    info = cli(*args, rc=20 if offset >= 0 else (10 if fail else 0))
    if scenario == "recover":
        assert info["ticket"] == ticket
    if offset < 0:
        assert info["validated"] and info["validated_count"] == 1
        return
    assert info["error"] == "late" and info["late"] and not info["validated"]
    assert info["validated_count"] == 0
    assert queue.status(info["ticket"], path)["closed"] == "queue_timeout"
    assert queue.gate(info["ticket"], path)["gemini"] == "queue_timeout"
    state = json.loads((repo.review_dir / "state.json").read_text())
    assert state["latest"] is None and not (repo.review_dir / "latest.meta.json").exists()
    assert state["rounds"][-1]["follow_up"] == ([{"index": 0, "severity": "P1"}] if fail else [])
    assert snapshots(repo, capsys, "--ack-late", info["request_id"])["removed"] == 1
    if scenario in ("alone", "poll"):
        monkeypatch.setattr(google.web, "invoke", invoke)
    next_args, _ = ready(repo, cli, tmp_path)
    assert cli(*next_args)["validated_count"] == 1


@pytest.mark.parametrize("reason", ["USER_ACTION_REQUIRED", "TOOL_PATH_UNAVAILABLE"])
def test_dc_path_failure(repo, cli, tmp_path, reason):
    args, _ = ready(repo, cli, tmp_path)
    control = failure(8, reason, "not_sent")
    message = "bridge timeout: gemini-web-cli dc check"
    control["error"].update(message=message, phase="connecting")
    (tmp_path / "control").write_text(json.dumps(control))
    info = cli(*args, rc=20)
    assert info["error"] == reason and info["sent"] == "not_sent"
    assert not info["recoverable"] and info["detail"] == message
    assert json.loads(Path(info["failed_run"]).read_text())["detail"] == message


@pytest.mark.parametrize("value", [
    "$?", '"$?"', "$(printenv SAMPLE_VAR)",
    '"$(dc exec -T sample printenv SAMPLE_VAR 2>/dev/null || true)"',
    '"$(docker compose exec -T sample printenv SAMPLE_VAR)"',
])
def test_env_read(value):
    check_sensitive("-    PASSWORD=" + value, False)


@pytest.mark.parametrize("value", [
    "sample-literal", '"sample-literal"', "${SAMPLE:-sample-literal}",
    '"${SAMPLE:-sample-literal}"', "$?extra", '"$?extra"', "'$?'",
    "$(echo sample-literal)", '"$(printf sample-literal)"',
    "$(printenv SAMPLE <<<sample-literal)", "$(printenv SAMPLE)extra",
    '"extra$(printenv SAMPLE)"', "$(printenv SAMPLE || echo sample-literal)",
    "$(dc exec -T sample printenv SAMPLE 2>sample-literal)",
])
@pytest.mark.parametrize("prefix", ["", "-"])
def test_env_literal(prefix, value):
    check_sensitive(prefix + "PASSWORD=" + value, True)


def test_shell_read_is_not_a_general_placeholder():
    check_sensitive('password="$(printenv SAMPLE)"extra', True)


@pytest.mark.parametrize("source", ["before", "after"])
@pytest.mark.parametrize("path", [
    "tests/a", "lib/test/a", "__tests__/a", "e2e/a", "test_a.py", "a_test.py",
    "conftest.py", "a.test.ts", "a.spec.js",
])
def test_fixture_paths(path, source):
    from review_run.backends.gemini_web import text_only

    for value in (b'"b" * 43', b"'fake'", b'"' + b"a" * 14 + b'1"',
                  b'"' + b"a" * 20 + b'" + "1"', b'"' + b"1" * 20 + b'"'):
        text_only(b"token = " + value, 20, path, source)


@pytest.mark.parametrize("source", ["before", "after"])
def test_fixture_guards(source):
    from review_run.backends.gemini_web import Stop, text_only

    def rejected(path, raw, check="secret_assignment"):
        with pytest.raises(Stop) as caught:
            text_only(raw, 20, path, source)
        assert caught.value.code == 20
        assert caught.value.diagnostic == dict(path=path or "[redacted]", source=source, check=check)

    for path in ("", "src/a.py", "contest/a.py", "tests"):
        rejected(path, b"token = " + b'"b" * 43')
    path = "tests/a.py"
    for quote in (b'"', b"'''", b'"""', b"`"):
        for middle in (b"a", b"\n"):
            rejected(path, b"password: str = " + quote + b"a" * 14 + middle + b"1" + quote)
    rejected(path, b"secret = " + b"1-" + b"a" * 14)
    rejected(path, b"ghp_" + b"Fake1234" * 2, "known_token")
    rejected(path, b"-----BEGIN " + b"PRIVATE KEY-----\n" + b"A" * 64, "private_key")
    rejected(path, b"DB_PASSWORD" + b"=x", "env_assignment")


def test_fixture_mixed_patch(repo, cli):
    root = repo.repo_root
    fixture = root / "test_sample.py"
    for letter in ("a", "b"):
        fixture.write_text("token = " + '"' + letter + '" * 43')
        (root / "prod.py").write_text(letter)
        git(root, "add", "test_sample.py", "prod.py")
        git(root, "commit", "-qm", "change")
    code_packet(repo)
    cli("--preview")


def commit_doc(repo, text):
    (repo.repo_root / "doc.md").write_bytes(text.encode())
    git(repo.repo_root, "commit", "-qam", "long")


def copied(entries):
    bodies = []
    for f in entries:
        rows = Path(f["path"]).read_bytes().decode().split("\n")
        bodies.append("\n".join(rows[f.get("first_line", 1):f.get("last_line", len(rows)) - 1]))
    return bodies


def lines_of(size, char="a", newline="\n"):
    row = char * (100 - len(newline)) + newline
    return row * (size // 100) + char * (size % 100)


@pytest.mark.parametrize("char", ["a", "日"])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("size,parts", [(200_000, 1), (200_001, 2), (267_138, 2), (400_001, 3)])
def test_split_copies(repo, cli, char, newline, size, parts):
    text = lines_of(size, char, newline)
    assert len(text) == size
    commit_doc(repo, text)
    entries = json.loads(Path(cli("--preview")["manifest"]).read_bytes())["files"]
    bodies = copied(entries)
    assert len(entries) == parts and "".join(bodies) == text
    assert all(len(body) <= 200_000 for body in bodies)
    assert {(f["source"], f["role"]) for f in entries} == {("doc.md", "spec")}
    if parts == 1:
        assert entries[0].keys() == {"id", "source", "role", "path", "sha256"}
        return
    assert all(body.endswith(newline) for body in bodies[:-1])
    assert [f["id"] for f in entries] == list(range(parts))
    assert [(f["part"], f["parts"]) for f in entries] == [(i + 1, parts) for i in range(parts)]
    assert [f["start_line"] for f in entries] == [1 + 2000 * i for i in range(parts)]
    marks = [line for f in entries for line in Path(f["path"]).read_text().split("\n")[::len(
        Path(f["path"]).read_text().split("\n")) - 1]]
    assert len(set(marks)) == 2 * parts and len({f["sha256"] for f in entries}) == parts


def test_split_only_at_line_feeds(repo, cli):
    # Other separators do not advance the source line number.
    text = ("a\r\u2028\f" * 20 + "\n") * 3000
    commit_doc(repo, text)
    entries = cli("--preview")["files"]
    bodies = copied(entries)
    assert "".join(bodies) == text and len(bodies) == 2
    assert entries[1]["start_line"] == bodies[0].count("\n") + 1


def test_split_prompt(repo, cli):
    commit_doc(repo, lines_of(267_138))
    prompt = Path(cli("--preview")["prompt"]).read_text()
    assert "part 順に続けて読み" in prompt and "start_line - 1 を足した" in prompt
    assert '"part":2,"parts":2,"start_line":2001' in prompt


@pytest.mark.parametrize("missing", [None, 0, 1, "error"])
def test_split_read_incomplete(repo, cli, tmp_path, missing):
    commit_doc(repo, lines_of(267_138))
    preview = cli("--preview")
    obj = payload(repo, json.loads(Path(preview["manifest"]).read_bytes()))
    assert len(obj["reads"]) == 2
    if missing == "error":
        obj["read_errors"] = [dict(id=1, reason="timeout")]
    elif missing is not None:
        del obj["reads"][missing]
    (tmp_path / "body").write_text(fence(obj))
    info = cli("--approve-input", preview["sha256"], rc=0 if missing is None else 20)
    if missing is None:
        binding = info["spec_bindings"][0]
        assert binding["snapshot_path"] == preview["files"][0]["path"]
        assert binding["snapshot_paths"] == [f["path"] for f in preview["files"]]
    else:
        assert info["error"] == "read_incomplete"


def test_split_long_line_stops_before_sending(repo, cli, tmp_path):
    commit_doc(repo, "a\n" + "b" * 200_000)
    assert len(cli("--preview")["files"]) == 2
    commit_doc(repo, "a\n" + "b" * 200_000 + "\n")
    info = cli("--preview", rc=20)
    assert info["error"] == "snapshot_limit"
    assert info["diagnostic"] == dict(check="line_length", path="doc.md", source="copy")
    assert not (tmp_path / "calls").exists()


@pytest.mark.parametrize("name,shown", [
    ("private name.md", "[redacted]"),
    ("/private/main/spec-dock/.canonical/issue/design.md", "issue/design.md"),
])
def test_split_long_line_name(repo, name, shown):
    from review_run.backends import gemini_web as web

    data = web.collect(repo)
    data.files[name] = b"b" * 200_001
    with pytest.raises(web.Stop, match="snapshot_limit") as caught:
        web.preview(repo, data, {"n": 1})
    assert caught.value.diagnostic == dict(check="line_length", path=shown, source="copy")


@pytest.mark.parametrize("extra", [510, 511])
def test_split_counts_copies(repo, extra):
    from review_run.backends import gemini_web as web

    data = web.collect(repo)
    data.files.clear()
    data.files["doc.md"] = lines_of(200_001).encode()
    data.files.update((f"f{i}", b"x") for i in range(extra))
    if extra == 510:
        assert len(web.preview(repo, data, {"n": 1})["files"]) == 512
    else:
        with pytest.raises(web.Stop, match="snapshot_limit"):
            web.preview(repo, data, {"n": 1})


def test_split_checks_secrets_before_splitting(repo):
    from review_run.backends import gemini_web as web

    head = lines_of(199_989) + "\npassword =\n"
    assert len(head) == 200_001
    head = head[1:]
    raw = (head + '"synthetic-value-1"\n').encode()
    # Neither half is rejected alone: the assignment crosses the boundary.
    assert not web._sensitive(raw[:200_000]) and not web._sensitive(raw[200_000:])
    data = web.collect(repo)
    data.files["doc.md"] = raw
    with pytest.raises(web.Stop, match="unsafe_input") as caught:
        web.preview(repo, data, {"n": 1})
    assert caught.value.diagnostic == dict(check="secret_assignment", path="read-0.txt", source="copy")


@pytest.mark.parametrize("kind", ["spec", "code"])
def test_split_canonical_and_older_manifest(repo, cli, canonical, tmp_path, kind):
    from review_run.backends.gemini_web import digest, encode
    from review_run.google import canonical_evidence, snapshot_bindings

    # Splitting the first document must not shift the documents after it.
    commit_doc(repo, lines_of(267_138))
    if kind == "code":
        code_packet(repo)
    text = lines_of(300_000, "日")
    canonical.write_text(text)
    git(canonical.parent, "commit", "-qam", "long")
    pin_canonical(repo, canonical)
    args, manifest = ready(repo, cli, tmp_path)
    entries = manifest["files"]
    assert [f["role"] for f in entries[:4]] == ["spec"] * 2 + ["requirement"] * 2
    assert all(f["role"] == "change" for f in entries[4:])
    cli(*args)
    assert (Path(manifest["prompt"]).parent.parent / "canonical-1.txt").read_text() == text
    state = json.loads((repo.review_dir / "state.json").read_bytes())
    assert snapshot_bindings(state["rounds"][0])["spec_bindings"][1]["snapshot_path"] == entries[2]["path"]

    # A manifest from an older version has long, unsplit copies and no part fields.
    row = state["rounds"][0]
    old = row["manifest"]
    old["files"] = [{k: v for k, v in f.items() if k not in ("part", "parts", "start_line")}
                    for f in (entries[0], entries[2])]
    row["token"] = digest(encode(old))
    assert canonical_evidence(row) == {str(canonical): text.encode()}
    assert [b["snapshot_path"] for b in snapshot_bindings(row)["spec_bindings"]] == [
        entries[0]["path"], entries[2]["path"]]

    # The next round compares against the joined text of the previous one.
    canonical.write_text("short\n")
    git(canonical.parent, "commit", "-qam", "short")
    pin_canonical(repo, canonical)
    entries = [f for f in cli("--preview")["files"] if f["source"] == "canonical-round-1.json"]
    assert len(entries) == 2
    change = json.loads("".join(copied(entries)))["changes"][0]
    assert "".join(change["before"]) == text and change["after"] == ["short\n"]


# Character counts of the 180 copies in the review that stopped after 113 reads.
LARGE_REVIEW = [
    6644, 10265, 8423, 2054, 13426, 2610, 2137, 1830, 8090, 1782, 10876, 8657, 7755, 27296, 2982, 9293, 1492, 0,
    23723, 1577, 2715, 1456, 1487, 4290, 17303, 4835, 4257, 17162, 19834, 0, 781, 555, 13196, 1267, 9526, 4170,
    1726, 1071, 6337, 6617, 27519, 63152, 22470, 5845, 10607, 21783, 24770, 11596, 3176, 731, 21990, 7609, 7930,
    102, 7952, 16942, 6023, 17245, 8391, 2920, 5774, 1288, 6556, 24633, 11468, 16055, 1720, 25632, 6159, 0, 17340,
    2280, 6558, 974, 13576, 9940, 11770, 4178, 0, 662, 3219, 7007, 2518, 21920, 28204, 6017, 12542, 9012, 18388,
    5099, 24562, 23227, 26138, 8044, 48502, 48640, 6242, 6031, 18911, 15809, 18714, 8850, 12623, 6771, 3352, 11314,
    19780, 32393, 2115, 5590, 23194, 7214, 27712, 7198, 9776, 2777, 3929, 9780, 6941, 8623, 199999, 199995, 199984,
    199995, 67146, 34875, 32466, 27349, 25645, 23408, 6807, 28319, 12319, 2840, 4809, 13693, 10558, 1054, 13438,
    13225, 9014, 10587, 77854, 7557, 4818, 6564, 7026, 7438, 2305, 6082, 1018, 5643, 5829, 18557, 10099, 6375,
    17110, 33645, 12315, 199987, 199994, 62285, 15094, 9386, 3522, 3082, 24199, 20274, 20886, 10581, 4696, 11877,
    1305, 3610, 5790, 199930, 199959, 199977, 199955, 98379,
]


def bundle_preview(repo, files):
    from review_run.backends import gemini_web as web

    data = web.collect(repo)
    data.files.clear()
    data.files.update(files)
    return web.preview(repo, data, {"n": 1})


def reads_of(files):
    return list(dict.fromkeys(f["path"] for f in files))


def commit_docs(repo, texts):
    for name, text in texts.items():
        (repo.repo_root / name).write_bytes(text.encode())
    git(repo.repo_root, "add", *texts)
    git(repo.repo_root, "commit", "-qm", "docs")
    packet = json.loads(repo.packet_path.read_bytes())
    packet["documents"] = [dict(role="spec", path=name) for name in texts]
    repo.packet_path.write_text(json.dumps(packet))


def test_bundle_large_review(repo):
    from review_run import snapshot

    assert len(LARGE_REVIEW) == 180
    texts = {f"f{i}.py": lines_of(size) for i, size in enumerate(LARGE_REVIEW)}
    info = bundle_preview(repo, {name: text.encode() for name, text in texts.items()})
    files = info["files"]
    assert [f["id"] for f in files] == list(range(180))
    assert [f["source"] for f in files] == list(texts)
    assert len(reads_of(files)) <= 90
    for path in reads_of(files):
        shared = [f for f in files if f["path"] == path]
        assert len(shared) == 1 or len(Path(path).read_text()) <= 200_000
    assert dict(zip(texts, copied(files))) == texts
    parent = Path(info["manifest"]).parent.parent
    assert snapshot.verify(parent, info["sha256"])["files"] == files


def test_bundle_line_numbers(repo, cli):
    # The last part of a split document shares a file with the documents after it.
    texts = {"a.py": "a1\r\na2\u2028x\n", "empty.py": "", "b.py": lines_of(200_100), "c.py": "c1\nc2\nc3"}
    commit_docs(repo, texts)
    info = cli("--preview")
    files = info["files"]
    assert len(reads_of(files)) < len(files) == 5
    for f in files:
        rows = Path(f["path"]).read_bytes().decode().split("\n")
        source = texts[f["source"]].split("\n")
        first, last = f.get("first_line", 1), f.get("last_line", len(rows))
        start = f.get("start_line", 1)
        for line in range(first + 1, last):
            if rows[line - 1]:  # A part may end with the empty text after its final LF.
                assert rows[line - 1] == source[line - first + start - 2]
        if "first_line" in f:
            header = json.loads(rows[first - 2])
            assert header == {k: f[k] for k in ("id", "source", "part", "parts", "start_line") if k in f}
    prompt = Path(info["prompt"]).read_text()
    assert "first_line を引いた" in prompt and "元の資料の行番号" in prompt
    assert '"first_line":2' in prompt


@pytest.mark.parametrize("missing", [None, 0, 1, 2, "swapped", "error"])
def test_bundle_read_incomplete(repo, cli, tmp_path, missing):
    commit_docs(repo, {"a.md": "a\n", "b.md": "b\n", "c.md": "c\n"})
    preview = cli("--preview")
    assert len(reads_of(preview["files"])) == 1
    obj = payload(repo, json.loads(Path(preview["manifest"]).read_bytes()))
    assert len({r[k] for r in obj["reads"] for k in ("first", "last")}) == 6
    if missing == "swapped":
        obj["reads"][1]["last"] = obj["reads"][2]["last"]
    elif missing == "error":
        obj["read_errors"] = [dict(id=1, reason="truncated")]
    elif missing is not None:
        del obj["reads"][missing]
    (tmp_path / "body").write_text(fence(obj))
    info = cli("--approve-input", preview["sha256"], rc=0 if missing is None else 20)
    if missing is None:
        assert info["validated"]
    else:
        assert info["error"] == "read_incomplete"


def typo(mark):
    return mark[:3] + ("0" if mark[3] != "0" else "1") + mark[4:]


@pytest.mark.parametrize("case,items", [
    ("three", [dict(id=1, first="unknown")]),
    ("three_lost", [dict(id=1, last="unknown")]),
    ("typo_and_missing", [dict(id=0, missing=True)]),
    ("other", [dict(id=1, first="other_mark", last="other_mark")]),
    ("invented", [dict(id=2, last="unknown")]),
    ("missing", [dict(id=0, missing=True)]),
    ("duplicate", [dict(id=1, missing=True), dict(id=2, duplicate=True)]),
    ("reported", [dict(id=1, read_error=True)]),
    ("order", [dict(id=0, order=True), dict(id=1, order=True)]),
    ("extra", []),
])
def test_read_mismatch_diagnostic(repo, cli, tmp_path, case, items):
    commit_docs(repo, {"a.md": "a\n", "b.md": "b\n", "c.md": "c\n"})
    preview = cli("--preview")
    obj = payload(repo, json.loads(Path(preview["manifest"]).read_bytes()))
    reads = obj["reads"]
    marks = [r[k] for r in reads for k in ("first", "last")]
    if case == "three":
        reads[1]["first"] = "xyz" + reads[1]["first"][3:]
    elif case == "three_lost":
        reads[1]["last"] = reads[1]["last"][:-3]
    elif case == "typo_and_missing":
        reads[1]["first"] = typo(reads[1]["first"])
        del reads[0]
    elif case == "other":
        reads[1].update(first=reads[2]["first"], last=reads[0]["last"])
    elif case == "invented":
        reads[2]["last"] = "zzzzzzzz"
    elif case == "missing":
        del reads[0]
    elif case == "duplicate":
        reads[1] = dict(reads[2])
    elif case == "reported":
        obj["read_errors"] = [dict(id=1, reason="timeout")]
    elif case == "order":
        reads[:2] = reads[1::-1]
    else:
        reads.append(dict(id=7, first="x", last="y"))
    (tmp_path / "body").write_text(fence(obj))
    info = cli("--approve-input", preview["sha256"], rc=20)
    assert info["error"] == "read_incomplete"
    found = info["diagnostic"]
    assert found == dict(check="reads", source="copy", total=3, mismatched=len(items), items=items,
                         **(dict(unexpected=1) if case == "extra" else {}))
    saved = Path(info["failed_run"]).read_text()
    assert json.loads(saved)["diagnostic"] == found
    assert not any(m in saved or m in json.dumps(info) for m in marks)


@pytest.mark.parametrize("edit", [
    typo, lambda m: m[1:], lambda m: m[:9] + m[10:], lambda m: m[:-1], lambda m: "x" + m, lambda m: m[:7] + "f" + m[7:],
    lambda m: m + "0", lambda m: m[:-2], lambda m: typo(m)[:-1], lambda m: "x" + m[1:-1] + "y",
])
@pytest.mark.parametrize("fail", [False, True])
def test_read_mark_typo_is_accepted(repo, cli, tmp_path, edit, fail):
    commit_docs(repo, {"a.md": "a\n", "b.md": "b\n", "c.md": "c\n"})
    preview = cli("--preview")
    obj = payload(repo, json.loads(Path(preview["manifest"]).read_bytes()), fail)
    marks = [r[k] for r in obj["reads"] for k in ("first", "last")]
    assert all(re.fullmatch("[0-9a-f]{32}", m) for m in marks)
    obj["reads"][1]["first"] = edit(marks[2])
    obj["reads"][2].update(first=edit(marks[4]), last=edit(marks[5]))
    (tmp_path / "body").write_text(fence(obj))
    info = cli("--approve-input", preview["sha256"], rc=10 if fail else 0)
    assert info["validated"] and json.loads(Path(info["output_path"]).read_bytes()) == obj["result"]
    warning, = info["warnings"]
    assert warning["code"] == "accepted_read_mark_typo"
    assert warning["items"] == [dict(id=1, marks=["first"]), dict(id=2, marks=["first", "last"])]
    assert not any(m in json.dumps(info) for r in obj["reads"] for m in (r["first"], r["last"]))


def test_mark_problem():
    from review_run.google import mark_problem

    right, other = "a" * 32, "b" * 32
    near = "a" * 31 + "c"
    assert mark_problem(right, right, {right, near}) is None
    assert mark_problem("a" * 31 + "d", right, {right, other}) == "typo"
    assert mark_problem("a" * 31 + "d", right, {right, near}) == "ambiguous"
    assert mark_problem(near, right, {right, near}) == "other_mark"
    # A transposition changes two characters, and a shift loses one and adds another.
    mark = "0123456789abcdef" * 2
    for copied in ("10" + mark[2:], "f" + mark[1:-1] + "0", mark[1:] + "0", mark[:-2], mark + "00"):
        assert mark_problem(copied, mark, {mark, other}) == "typo"
    assert mark_problem("bb" + right[2:], right, {right, "bbbb" + right[4:]}) == "ambiguous"
    for bad in ("fff" + mark[3:], mark[:-3], mark + "000", "", None, 1, [mark]):
        assert mark_problem(bad, mark, {mark, other}) == "unknown"


def test_bundle_tampered(repo, cli, tmp_path):
    commit_docs(repo, {"a.md": "a\n", "b.md": "b\n"})
    args, manifest = ready(repo, cli, tmp_path)
    path = Path(manifest["files"][1]["path"])
    path.chmod(0o600)
    path.write_bytes(path.read_bytes().replace(b"\nb\n", b"\nB\n"))
    path.chmod(0o400)
    assert cli(*args, rc=20)["gemini"] == "stale"
    assert not (tmp_path / "calls").exists()


@pytest.mark.parametrize("kind", ["spec", "code"])
def test_bundle_canonical_evidence(repo, cli, canonical, tmp_path, kind):
    if kind == "code":
        code_packet(repo)
    pin_canonical(repo, canonical)
    args, manifest = ready(repo, cli, tmp_path)
    assert len(reads_of(manifest["files"])) == 1
    cli(*args)
    evidence = Path(manifest["prompt"]).parent.parent / "canonical-1.txt"
    assert evidence.read_bytes() == canonical.read_bytes()


@pytest.mark.parametrize("sizes", [[90], [46, 45], [52, 52, 52]])
def test_split_requests(repo, monkeypatch, sizes):
    from review_run.backends import gemini_web as web

    # No two neighbours fit in one file, so each document takes one read.
    files = {f"f{i}": lines_of(100_000).encode() for i in range(sum(sizes))}
    if len(sizes) == 3:
        monkeypatch.setattr(web, "MAX_READS", 60)  # Three requests exceed 16 MiB at the real limit.
    info = bundle_preview(repo, files)
    groups = {}
    for f in info["files"]:
        groups.setdefault(f.get("request", 1), set()).add(f["path"])
    assert [len(groups[n]) for n in sorted(groups)] == sizes
    assert len(info.get("prompts", [info["prompt"]])) == len(sizes)
    if len(sizes) == 1:
        assert "prompts" not in info and "request" not in info["files"][0]
        assert "followups" not in json.loads(Path(info["manifest"]).read_bytes())


def split_ready(repo, cli, tmp_path, monkeypatch, texts=3, *args):
    from review_run.backends import gemini_web as web

    monkeypatch.setattr(web, "MAX_READS", 1)
    commit_docs(repo, {f"{n}.md": lines_of(150_000, n) for n in "abc"[:texts]})
    preview = cli("--preview", *args)
    m = json.loads(Path(preview["manifest"]).read_bytes())
    final = payload(repo, m)
    for n in range(1, texts + 1):
        reads = [final["reads"][n - 1]]
        obj = dict(final, reads=reads) if n == texts else dict(reads=reads, read_errors=[], notes=["candidate"])
        (tmp_path / f"body-{n}").write_text(fence(obj))
    return ["--approve-input", preview["sha256"], *args], m, preview


def sent_calls(tmp_path):
    return [json.loads(line) for line in (tmp_path / "calls").read_text().splitlines()]


def test_split_review(repo, cli, tmp_path, monkeypatch):
    args, m, preview = split_ready(repo, cli, tmp_path, monkeypatch)
    prompts = [Path(p).read_text() for p in preview["prompts"]]
    assert len(prompts) == 3
    for n, prompt in enumerate(prompts, 1):
        listing, _, tail = prompt.split("今回の依頼は次の JSON。\n")[1].partition("\n")
        listed = json.loads(listing)
        assert bool(tail) == (n == 3)
        assert [f["source"] for f in listed["files"]] == ["abc"[n - 1] + ".md"]
        assert listed["split"] == dict(number=n, total=3)
        assert ("判定はまだ出さない" in prompt) == (n < 3) and ("判定を1つだけ返す" in prompt) == (n == 3)
    assert [f["source"] for f in listed["already_read"]] == ["a.md", "b.md"]
    info = cli(*args)
    assert info["validated"] and info["validated_count"] == 1 and info["turn"] == 3
    assert [r["turn"] for r in info["requests"]] == [1, 2, 3]
    assert len(json.loads(Path(info["evidence_path"]).read_bytes())["reads"]) == 3
    calls = sent_calls(tmp_path)
    assert [c[0] for c in calls] == ["run"] * 3
    assert [c[c.index("--turn") + 1] for c in calls] == ["1", "2", "3"]
    assert ["--conversation" in c for c in calls] == [False, True, True]
    assert len(set((tmp_path / "sends").read_text().splitlines())) == 3
    assert cli("recover")["validated"]
    assert len(sent_calls(tmp_path)) == 3
    assert not Path(m["prompt"]).exists()
    state = json.loads((tmp_path / "u1/review-owners.json").read_bytes())
    assert [(v["phase"], v["outcome"], len(v["restarts"])) for v in state.values()] == [("done", "committed", 2)]
    assert cli("--preview", "--resume", rc=64)["error"] == "invalid_resume"


def test_split_typo_is_reported_once(repo, cli, tmp_path, monkeypatch):
    args, *_ = split_ready(repo, cli, tmp_path, monkeypatch)
    for n in (1, 3):
        path = tmp_path / f"body-{n}"
        obj = json.loads(path.read_text()[8:-4])
        obj["reads"][0]["last"] = typo(obj["reads"][0]["last"])
        path.write_text(fence(obj))
    warning, = cli(*args)["warnings"]
    assert warning["items"] == [dict(id=0, marks=["last"]), dict(id=2, marks=["last"])]


@pytest.mark.parametrize("wait", [None, "1800", "300"])
@pytest.mark.parametrize("reserved", [False, True])
@pytest.mark.parametrize("texts", [1, 3])
def test_split_extends_deadline(repo, cli, tmp_path, monkeypatch, wait, reserved, texts):
    from review_run.review_queue import Queue, home

    monkeypatch.delenv("REVIEW_RUN_GEMINI_WAIT_SECONDS", raising=False)
    if wait:
        monkeypatch.setenv("REVIEW_RUN_GEMINI_WAIT_SECONDS", wait)
    commit_docs(repo, {f"{n}.md": lines_of(150_000, n) for n in "abc"[:texts]})
    options = []
    if reserved:
        head = git(repo.repo_root, "rev-parse", "HEAD")
        options = ["--queue-ticket", Queue(home()).register(str(repo.review_dir), head, kind="spec")]
        monkeypatch.delenv("REVIEW_RUN_GEMINI_WAIT_SECONDS", raising=False)  # The registration keeps its choice.

    def budget():
        item, = json.loads((tmp_path / "u1/review-owners.json").read_bytes()).values()
        return round(item["deadline"] - item["start"])

    monkeypatch.setattr("review_run.backends.gemini_web.MAX_READS", 1)
    preview = cli("--preview", *options)
    expected = int(wait) if wait else 1800 * texts
    if reserved:
        assert budget() == expected  # A gate waiting on this ticket sees the new deadline at once.
    final = payload(repo, json.loads(Path(preview["manifest"]).read_bytes()))
    for n in range(1, texts + 1):
        obj = dict(final, reads=[final["reads"][n - 1]])
        (tmp_path / f"body-{n}").write_text(fence(
            obj if n == texts else dict(reads=obj["reads"], read_errors=[], notes=[])))
    assert cli("--approve-input", preview["sha256"], *options)["validated"]
    assert budget() == expected


@pytest.mark.parametrize("part", [1, 2, 3])
@pytest.mark.parametrize("case", ["missing", "error", "swapped"])
def test_split_unread_part(repo, cli, tmp_path, monkeypatch, part, case):
    args, *_ = split_ready(repo, cli, tmp_path, monkeypatch)
    path = tmp_path / f"body-{part}"
    obj = json.loads(path.read_text()[8:-4])
    if case == "missing":
        obj["reads"] = []
    elif case == "error":
        obj["read_errors"] = [dict(id=part - 1, reason="timeout")]
    else:
        obj["reads"][0]["last"] = obj["reads"][0]["first"]
    path.write_text(fence(obj))
    info = cli(*args, rc=20)
    assert info["error"] == "read_incomplete" and not info["recoverable"] and info["validated_count"] == 0
    assert info["split"] == dict(number=part, total=3)
    assert len(sent_calls(tmp_path)) == part
    assert not (repo.review_dir / "latest.meta.json").exists()


@pytest.mark.parametrize("code,error,sent,pending", [
    (8, "RATE_LIMITED", "sent", True), (7, "STALLED", "sent", True), (3, "LOGIN_REQUIRED", "not_sent", False),
    (8, "TOOL_PATH_UNAVAILABLE", "not_sent", False),
])
@pytest.mark.parametrize("final", [True, False])
def test_split_second_request_fails(repo, cli, tmp_path, monkeypatch, code, error, sent, pending, final):
    args, *_ = split_ready(repo, cli, tmp_path, monkeypatch, 2 if final else 3)
    (tmp_path / "control-2").write_text(json.dumps(failure(code, error, sent)))
    info = cli(*args, rc=20)
    assert info["error"] == error and info["recoverable"] == pending and info["sent"] == "sent"
    assert info["split"]["number"] == 2 and info["validated_count"] == 0
    assert info["phase"] == ("reserved" if pending else "invalid")
    stalled = error == "STALLED"
    info = cli("recover", rc=0 if pending and final and not stalled else 20)
    if stalled and final:  # A stalled lease has closed its gate, as for an unsplit review.
        assert info["late"] and not info["recoverable"] and info["validated_count"] == 0
    elif pending and final:
        assert info["validated"] and [r["turn"] for r in info["requests"]] == [1, 2]
    elif pending:
        # A recovered middle answer carries no verdict, and recover never sends the next question.
        assert info["error"] == "split_interrupted" and not info["recoverable"]
    assert [c[0] for c in sent_calls(tmp_path)].count("run") == 2


@pytest.mark.parametrize("when", ["before", "after"])
def test_split_crash_never_sends_again(repo, cli, tmp_path, monkeypatch, when):
    from review_run import google
    from review_run.review_queue import Queue

    args, *_ = split_ready(repo, cli, tmp_path, monkeypatch, 2)
    relaunch = Queue.relaunch

    def crash(*a, **k):
        if when == "after":
            relaunch(*a, **k)
        raise KeyboardInterrupt

    with monkeypatch.context() as mp:
        mp.setattr(Queue, "relaunch", crash)
        with pytest.raises(KeyboardInterrupt):
            cli(*args)
    info = cli("recover", rc=20)
    assert info["error"] == "split_interrupted" and not info["recoverable"]
    assert [c[0] for c in sent_calls(tmp_path)] == ["run"]
    with google.locked(repo.review_dir) as series:
        assert series.state["rounds"][0]["phase"] == "invalid" and not series.state["pending"]
    assert cli("--preview")["files"]


@pytest.mark.parametrize("reason", ["cancelled", "queue_timeout"])
def test_split_closed_between_requests(repo, cli, tmp_path, monkeypatch, reason):
    from review_run.review_queue import Queue

    args, *_ = split_ready(repo, cli, tmp_path, monkeypatch, 2)
    relaunch = Queue.relaunch

    def closed(self, key, series, *rest):
        if reason == "cancelled":
            Queue(self.home).close(key, series)
        else:
            deadline = self.status(key, series)["deadline"]
            self.clock = lambda: deadline
        relaunch(self, key, series, *rest)

    monkeypatch.setattr(Queue, "relaunch", closed)
    info = cli(*args, rc=20)
    assert info["error"] == info["gemini"] == reason and info["phase"] == "invalid"
    assert info["split"] == dict(number=1, total=2) and len(sent_calls(tmp_path)) == 1


def test_split_model_mismatch(repo, cli, tmp_path, monkeypatch):
    args, *_ = split_ready(repo, cli, tmp_path, monkeypatch, 2)
    (tmp_path / "control-2").write_text(json.dumps({
        "code": 11, "ok": False, "status": "failed",
        "error": dict(code="MODEL_MISMATCH", message="other", phase=None), "model.usage": "mismatched"}))
    info = cli(*args, rc=20)
    assert info["error"] == "model_mismatch" and info["next_action"] == "backup" and not info["recoverable"]


def test_split_prompt_changed_between_requests(repo, cli, tmp_path, monkeypatch):
    args, m, _ = split_ready(repo, cli, tmp_path, monkeypatch, 2)
    target = Path(m["followups"][0]["prompt"])
    from review_run import google

    follow = google.follow

    def tamper(*a):
        target.chmod(0o600)
        target.write_text("other")
        target.chmod(0o400)
        follow(*a)

    monkeypatch.setattr(google, "follow", tamper)
    info = cli(*args, rc=20)
    assert info["error"] == "input_changed" and info["phase"] == "invalid"
    assert len(sent_calls(tmp_path)) == 1


@pytest.mark.parametrize("limit,turns", [(2, 3), (1, 5)])
def test_split_resume_turns(repo, cli, tmp_path, monkeypatch, limit, turns):
    from review_run.backends import gemini_web as web

    args, _ = ready(repo, cli, tmp_path)
    cli(*args)
    # Two documents and the two parts of their diff take four reads.
    commit_docs(repo, {f"{n}.md": lines_of(150_000, n) for n in "ab"})
    monkeypatch.setattr(web, "MAX_READS", limit)
    preview = cli("--preview", "--resume", rc=0 if turns == 3 else 64)
    if turns > 3:
        assert preview["error"] == "invalid_resume"
        assert preview["diagnostic"] == dict(check="conversation_turns", turns=turns, limit=3)
        return
    m = json.loads(Path(preview["manifest"]).read_bytes())
    final = payload(repo, m)
    for n in (1, 2):
        reads = [r for r, f in zip(final["reads"], m["files"]) if f["request"] == n]
        obj = dict(final, reads=reads) if n == 2 else dict(reads=reads, read_errors=[], notes=[])
        (tmp_path / f"body-{n + 1}").write_text(fence(obj))
    info = cli("--approve-input", preview["sha256"], "--resume")
    assert info["turn"] == 3 and [r["turn"] for r in info["requests"]] == [2, 3]


@pytest.mark.parametrize("files,listed", [
    ([10] * 256, [256]),
    ([10] * 257, [256, 1]),
    ([10] * 512, [256, 256]),
    # Large documents fill files one by one. Small ones around them fill the list.
    ([10] * 200 + [150_000] * 60 + [10] * 200, [200 + 56, 4 + 200]),
])
def test_split_by_listed_copies(repo, files, listed):
    info = bundle_preview(repo, {f"f{i}": lines_of(n).encode() for i, n in enumerate(files)})
    counts = [sum(f.get("request", 1) == n for f in info["files"]) for n in range(1, len(listed) + 1)]
    assert sum(counts) == len(files) and len(info.get("prompts", [1])) == len(listed)
    assert max(counts) <= 256
    assert all(len({f["path"] for f in info["files"] if f.get("request", 1) == n}) <= 90
               for n in range(1, len(listed) + 1))
    for path in reads_of(info["files"]):
        assert len({f.get("request") for f in info["files"] if f["path"] == path}) == 1
    if len(files) != 460:
        assert counts == listed


def test_split_needs_too_many_questions(repo, monkeypatch):
    from review_run.backends import gemini_web as web

    monkeypatch.setattr(web, "MAX_READS", 1)
    files = {f"f{i}": lines_of(150_000).encode() for i in range(4)}
    with pytest.raises(web.Stop, match="snapshot_limit"):
        bundle_preview(repo, files)
    assert not list(repo.review_dir.rglob("read-*.txt"))


def test_split_older_preview_is_stale(repo, cli, tmp_path, monkeypatch):
    from review_run.backends import gemini_web as web

    commit_docs(repo, {"a.md": lines_of(150_000), "b.md": lines_of(150_000)})
    args, _ = ready(repo, cli, tmp_path)
    monkeypatch.setattr(web, "MAX_READS", 1)
    assert cli(*args, rc=20)["error"] == "stale_preview"
    assert not (tmp_path / "calls").exists()


def test_split_starts_count_against_limits(tmp_path):
    from review_run.backends.gemini_web import Stop
    from review_run.review_queue import Queue

    (tmp_path / "queue-limits.json").write_text(
        '{"slots":2,"starts_per_hour":2,"min_start_interval_seconds":30}')
    now = [1000.0]
    queue = Queue(tmp_path, clock=lambda: now[0])
    queue.pause = lambda seconds: now.__setitem__(0, now[0] + seconds)
    key = queue.register("s", "sha")
    assert queue.claim(key, "s")
    queue.launch(key, "s", "r1")
    queue.relaunch(key, "s", "r1", "r2")
    assert now[0] >= 1030 and queue.status(key, "s")["request"] == "r2"
    other = queue.register("t", "sha")
    now[0] += 60
    assert not queue.claim(other, "t")  # Both starts of this hour went to the split review.
    with pytest.raises(Stop, match="queue_timeout"):
        queue.relaunch(key, "s", "r2", "r3")
    assert queue.status(key, "s")["request"] == "r2"


def test_split_code_canonical(repo, cli, canonical, tmp_path, monkeypatch):
    from review_run.backends import gemini_web as web

    code_packet(repo)
    canonical.write_text(lines_of(300_000))
    git(canonical.parent, "commit", "-qam", "long")
    pin_canonical(repo, canonical)
    monkeypatch.setattr(web, "MAX_READS", 2)
    preview = cli("--preview")
    m = json.loads(Path(preview["manifest"]).read_bytes())
    assert len(preview["prompts"]) == 2
    final = payload(repo, m)
    for n in (1, 2):
        reads = [r for r, f in zip(final["reads"], m["files"]) if f["request"] == n]
        obj = dict(final, reads=reads) if n == 2 else dict(reads=reads, read_errors=[], notes=[])
        (tmp_path / f"body-{n}").write_text(fence(obj))
    assert cli("--approve-input", preview["sha256"])["validated"]


def repair_ready(repo, cli, tmp_path, kind="spec", fail=False, *args):
    """A complete answer, the same verdict for the repair, and the approval arguments."""
    use_kind(repo, kind)
    preview = cli("--preview", *args)
    obj = payload(repo, json.loads(Path(preview["manifest"]).read_bytes()), fail)
    again = json.loads(json.dumps(dict(result=obj["result"], dispositions=obj["dispositions"])))
    return ["--approve-input", preview["sha256"], *args], obj, again


def answers(tmp_path, *texts, first=1):
    for n, text in enumerate(texts, first):
        (tmp_path / f"body-{n}").write_text(text if isinstance(text, str) else fence(text))


@pytest.mark.parametrize("kind,key,fail", [  # A failing gate result of payload() declares unread scope.
    ("code", "overall_correctness", False), ("code", "overall_correctness", True),
    ("spec", "review_scope_summary", False), ("spec", "review_scope_summary", True), ("quality-gate", "summary", False),
])
def test_repair_missing_field(repo, cli, tmp_path, kind, key, fail):
    args, obj, again = repair_ready(repo, cli, tmp_path, kind, fail)
    del obj["result"][key]
    answers(tmp_path, obj, again)
    info = cli(*args, rc=10 if fail else 0)
    assert info["validated"] and info["validated_count"] == 1 and info["turn"] == 2
    warning, = info["warnings"]
    assert warning["code"] == "repaired_format" and warning["items"] == [dict(field=key, problem="missing")]
    assert json.loads(Path(info["output_path"]).read_bytes()) == again["result"]
    assert [r["request_id"].endswith("-repair") for r in info["requests"]] == [False, True]
    evidence = json.loads(Path(info["evidence_path"]).read_bytes())
    assert evidence["repair"]["original"] == fence(obj) and evidence["repair"]["repaired"] == fence(again)
    assert evidence["reads"] == obj["reads"]
    first, second = sent_calls(tmp_path)
    assert second[second.index("--turn") + 1] == "2" and "--conversation" in second
    prompt = Path(second[second.index("--prompt-file") + 1]).read_text()
    assert f"- {key}：必須の欄がない" in prompt and '"$schema"' in prompt and "{errors}" not in prompt
    assert obj["reads"][0]["first"] not in prompt
    assert cli("recover", rc=10 if fail else 0)["warnings"] == info["warnings"]
    assert len(sent_calls(tmp_path)) == 2


@pytest.mark.parametrize("edit", [
    lambda t: "Here it is.\n" + t, lambda t: t.replace("```json", "```"), lambda t: t[8:-4],
])
def test_repair_code_block(repo, cli, tmp_path, edit):
    args, obj, again = repair_ready(repo, cli, tmp_path)
    answers(tmp_path, edit(fence(obj)), again)
    warning, = cli(*args)["warnings"]
    assert warning["items"] == [dict(field="answer", problem="block")]


@pytest.mark.parametrize("edit", [
    lambda r: r.update(reviewed_sha="1" * 40),
    lambda r: r.update(overall_explanation="一部は未確認"),
    lambda r: r.update(overall_confidence_score=7),
    lambda r: r["findings"][0].update(title="[P1] issue"),
    lambda r: r["findings"][0].update(priority=1, title="[P1] issue"),
    lambda r: r["findings"][0].update(body="仮の本文（見本）"),
])
def test_repair_is_not_asked_for_other_faults(repo, cli, tmp_path, edit):
    args, obj, again = repair_ready(repo, cli, tmp_path, "code")
    obj["result"]["findings"] = [dict(title="[P2] issue", body="broken", confidence_score=1, priority=2, code_location=dict(
        repository_relative_path="doc.md", line_range=dict(start=1, end=1)))]
    del obj["result"]["overall_correctness"]
    edit(obj["result"])
    answers(tmp_path, obj, again)
    assert cli(*args, rc=20)["error"] == "validation_failed"
    assert len(sent_calls(tmp_path)) == 1


@pytest.mark.parametrize("case", ["unread", "broken", "gate"])
def test_repair_is_not_asked_without_a_full_review(repo, cli, tmp_path, case):
    args, obj, again = repair_ready(repo, cli, tmp_path, "quality-gate" if case == "gate" else "spec", case == "gate")
    del obj["result"]["summary" if case == "gate" else "review_scope_summary"]
    if case == "unread":
        obj["reads"].pop()
    answers(tmp_path, fence(obj).replace('"result"', '"result', 1) if case == "broken" else obj, again)
    assert cli(*args, rc=20)["validated_count"] == 0
    assert len(sent_calls(tmp_path)) == 1


@pytest.mark.parametrize("edit,place", [
    (lambda r: r["findings"].pop(), "result.findings"),
    (lambda r: r["findings"].reverse(), "result.findings[0].title"),
    (lambda r: r["findings"][0].update(priority=3, title="[P3] one"), "result.findings[0].priority"),
    (lambda r: r["findings"][0].update(body="other"), "result.findings[0].body"),
    (lambda r: r["findings"][0]["code_location"]["line_range"].update(end=9),
     "result.findings[0].code_location.line_range.end"),
    (lambda r: r.update(review_status="fail", overall_correctness="patch is incorrect"), "result.review_status"),
    (lambda r: r.pop("overall_confidence_score"), "result"),
])
def test_repair_must_not_change_the_verdict(repo, cli, tmp_path, edit, place):
    args, obj, again = repair_ready(repo, cli, tmp_path, "code")
    location = dict(repository_relative_path="doc.md", line_range=dict(start=1, end=1))
    again["result"]["findings"] = [
        dict(title=f"[P2] {n}", body=n, confidence_score=1, priority=2, code_location=location) for n in ("one", "two")]
    obj["result"] = json.loads(json.dumps(again["result"]))
    del obj["result"]["overall_correctness"]
    again = json.loads(json.dumps(again))
    edit(again["result"])
    answers(tmp_path, obj, again)
    info = cli(*args, rc=20)
    assert info["error"] == "repair_changed" and not info["recoverable"] and info["validated_count"] == 0
    assert dict(field=place, problem="changed") in info["diagnostic"]["errors"]
    assert len(sent_calls(tmp_path)) == 2
    assert not (repo.review_dir / "latest.meta.json").exists()


@pytest.mark.parametrize("correctness,ok", [("patch is correct", True), ("patch is incorrect", False)])
def test_repair_missing_verdict_must_agree(repo, cli, tmp_path, correctness, ok):
    args, obj, again = repair_ready(repo, cli, tmp_path, "code")
    del obj["result"]["overall_correctness"]
    again["result"]["overall_correctness"] = correctness
    answers(tmp_path, obj, again)
    assert cli(*args, rc=0 if ok else 20)["validated"] is ok


@pytest.mark.parametrize("severity,ok", [("P2", True), ("P3", False)])
def test_repair_gate_severity_under_another_name(repo, cli, tmp_path, severity, ok):
    args, obj, again = repair_ready(repo, cli, tmp_path, "quality-gate")
    obj["result"]["findings"][0] = misnamed(obj["result"]["findings"][0], "severity", "priority")
    again["result"]["findings"][0]["severity"] = severity
    answers(tmp_path, obj, again)
    info = cli(*args, rc=0 if ok else 20)
    if not ok:
        assert info["diagnostic"]["errors"] == [dict(field="result.findings[0].severity", problem="changed")]


def test_repair_cannot_drop_a_gap_report(repo, cli, tmp_path):
    args, obj, again = repair_ready(repo, cli, tmp_path, "quality-gate")
    obj["result"]["not_reviewed"] = ["src"]
    answers(tmp_path, obj, again)
    assert cli(*args, rc=20)["error"] == "repair_changed"


def test_repair_only_once(repo, cli, tmp_path):
    args, obj, _ = repair_ready(repo, cli, tmp_path)
    del obj["result"]["review_scope_summary"]
    answers(tmp_path, obj, dict(result=obj["result"], dispositions=[]))
    info = cli(*args, rc=20)
    assert info["error"] == "validation_failed" and not info["recoverable"]
    assert len(sent_calls(tmp_path)) == 2
    assert cli("recover", rc=20)["error"] == "validation_failed" and len(sent_calls(tmp_path)) == 2
    # The repair used the second of the three questions.
    assert json.loads((repo.review_dir / "state.json").read_bytes())["conversation"]["turn"] == 2


@pytest.mark.parametrize("texts", [2, 3])
def test_repair_after_split_review(repo, cli, tmp_path, monkeypatch, texts):
    args, *_ = split_ready(repo, cli, tmp_path, monkeypatch, texts)
    path = tmp_path / f"body-{texts}"
    obj = json.loads(path.read_text()[8:-4])
    again = dict(result=dict(obj["result"]), dispositions=[])
    del obj["result"]["review_scope_summary"]
    answers(tmp_path, obj, again, first=texts)
    info = cli(*args, rc=0 if texts == 2 else 20)
    assert len(sent_calls(tmp_path)) == 3  # No question is left after three.
    if texts == 2:
        assert [r["turn"] for r in info["requests"]] == [1, 2, 3]
        assert len(json.loads(Path(info["evidence_path"]).read_bytes())["reads"]) == 2
    else:
        assert info["error"] == "validation_failed"


@pytest.mark.parametrize("wait", [None, "900"])
def test_repair_extends_deadline(repo, cli, tmp_path, monkeypatch, wait):
    monkeypatch.delenv("REVIEW_RUN_GEMINI_WAIT_SECONDS", raising=False)
    if wait:
        monkeypatch.setenv("REVIEW_RUN_GEMINI_WAIT_SECONDS", wait)
    args, obj, again = repair_ready(repo, cli, tmp_path)
    del obj["result"]["review_scope_summary"]
    answers(tmp_path, obj, again)
    cli(*args)
    item, = json.loads((tmp_path / "u1/review-owners.json").read_bytes()).values()
    assert round(item["deadline"] - item["start"]) == (900 if wait else 3600) and len(item["restarts"]) == 1


@pytest.mark.parametrize("code,error,sent,pending", [
    (8, "RATE_LIMITED", "sent", True), (3, "LOGIN_REQUIRED", "not_sent", False)])
def test_repair_request_fails(repo, cli, tmp_path, code, error, sent, pending):
    args, obj, again = repair_ready(repo, cli, tmp_path)
    del obj["result"]["review_scope_summary"]
    answers(tmp_path, obj, again)
    (tmp_path / "control-2").write_text(json.dumps(failure(code, error, sent)))
    info = cli(*args, rc=20)
    assert info["error"] == error and info["recoverable"] is pending
    info = cli("recover", rc=0 if pending else 20)
    assert info["validated"] is pending
    assert [c[0] for c in sent_calls(tmp_path)].count("run") == 2


@pytest.mark.parametrize("when", ["before", "after"])
def test_repair_crash_never_sends_again(repo, cli, tmp_path, monkeypatch, when):
    from review_run.review_queue import Queue

    args, obj, again = repair_ready(repo, cli, tmp_path)
    del obj["result"]["review_scope_summary"]
    answers(tmp_path, obj, again)
    relaunch = Queue.relaunch

    def crash(*a, **k):
        if when == "after":
            relaunch(*a, **k)
        raise KeyboardInterrupt

    with monkeypatch.context() as mp:
        mp.setattr(Queue, "relaunch", crash)
        with pytest.raises(KeyboardInterrupt):
            cli(*args)
    info = cli("recover", rc=20)
    assert info["error"] == "validation_failed" and not info["recoverable"]
    assert [c[0] for c in sent_calls(tmp_path)] == ["run"]
    assert cli("--preview")["files"]


def test_repair_closed_gate(repo, cli, tmp_path, monkeypatch):
    from review_run.review_queue import Queue

    args, obj, again = repair_ready(repo, cli, tmp_path)
    del obj["result"]["review_scope_summary"]
    answers(tmp_path, obj, again)
    relaunch = Queue.relaunch

    def closed(self, key, series, *a, **k):
        Queue(self.home).close(key, series)
        relaunch(self, key, series, *a, **k)

    monkeypatch.setattr(Queue, "relaunch", closed)
    info = cli(*args, rc=20)
    assert info["late"] and not info["recoverable"] and len(sent_calls(tmp_path)) == 1


def test_repair_keeps_dispositions(repo, cli, tmp_path):
    args, obj, _ = repair_ready(repo, cli, tmp_path, "spec", True)
    answers(tmp_path, obj)
    cli(*args, rc=10)
    args, obj, again = repair_ready(repo, cli, tmp_path)
    assert len(obj["dispositions"]) == 1
    obj["dispositions"][0]["note"] = "x"
    again["dispositions"][0]["status"] = "superseded"
    answers(tmp_path, obj, again)
    info = cli(*args, rc=20)
    assert info["error"] == "repair_changed"
    assert info["diagnostic"]["errors"] == [dict(field="dispositions[0].status", problem="changed")]


def test_alike():
    from review_run.google import alike

    for old, new in (("1", 1), ("P1", 1), ("a\nb", "a b"), ("issue", "[P1] issue"), ("/r/a.py", "a.py"), ("./a", "a")):
        assert alike(old, new, "/r")
    for old, new in (("[P1] x", "[P2] x"), ("/r/b/a.py", "a.py"), ("a", "b"), (None, "None"), ([1], "1"), ("P1", 2)):
        assert not alike(old, new, "/r")


_KEY_HEADER = b"-----BEGIN " + b"PRIVATE KEY-----"


@pytest.mark.parametrize("source", ["before", "after", "patch"])
@pytest.mark.parametrize("suffix", [b'"+"y"*5000+"end"', b'",'])
def test_header_only_fixture(source, suffix):
    from review_run.backends.gemini_web import Stop, text_only

    raw = b'"' + _KEY_HEADER + suffix
    for path in ("tests/a.py", "src/a.py", ""):
        args = (raw, 20, path, source)
        if source == "patch":
            args = (b"diff --git a/a b/a\n+" + raw, 20, "diff.patch", source, None, [path])
        if path == "tests/a.py":
            text_only(*args)
        else:
            with pytest.raises(Stop) as caught:
                text_only(*args)
            assert caught.value.diagnostic["check"] == "private_key"


@pytest.mark.parametrize("prefix", [b"sk-", b"ghp_", b"github_pat_", b"glpat-", b"AKIA",
                                    b"AIza", b"xoxa-", b"xoxb-", b"xoxp-", b"xoxr-"])
def test_fixture_token_body(prefix):
    from review_run.backends.gemini_web import Stop, text_only

    sequence = b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    for body in (b"A" * 16, sequence[:16]):
        text_only(prefix + body, 20, "tests/a.py")
        for path in ("", "a.py"):
            with pytest.raises(Stop, match="unsafe_input"):
                text_only(prefix + body, 20, path)
    for body in (b"A" * 8 + b"B" + b"A" * 7, b"FAKE1234" * 2,
                 sequence[:16] + b" " + prefix + b"FAKE1234" * 2):
        with pytest.raises(Stop) as caught:
            text_only(prefix + body, 20, "tests/a.py")
        assert caught.value.diagnostic["check"] == "known_token"


def test_fixture_token_entire_run():
    from review_run.backends.gemini_web import Stop, text_only

    token = b"ghp_" + b"0123456789abcDEFGHIJKLMNOPQRSTUVWXYZ"
    text_only(token, 20, "tests/a.py")
    for raw in (token + b"0", token + b"-", token + b"_", token[:20] + b"X",
                b"ghp_" + b"example-test-fake", b"ghp_" + b"a" * 10000 + b"A"):
        with pytest.raises(Stop) as caught:
            text_only(raw, 20, "tests/a.py")
        assert caught.value.diagnostic["check"] == "known_token"


@pytest.mark.parametrize("marker,check", [(_KEY_HEADER, "private_key"), (b"ghp_" + b"A" * 16, "known_token")])
def test_fixture_marker_scope(marker, check):
    from review_run.backends.gemini_web import Stop, text_only

    section = b"diff --git a/a b/a\n+" + marker + b"\n"
    text_only(section, 20, "diff.patch", "patch", None, ["tests/a.py"])
    for source in ("prompt", "packet", "campaign", "patch"):
        with pytest.raises(Stop) as caught:
            text_only(marker, 20, "tests/a.py", source)
        assert caught.value.diagnostic["check"] == check
    for paths in (["tests/a.py", "src/b.py"], ["tests/a.py"], []):
        with pytest.raises(Stop) as caught:
            text_only(section * 2, 20, "diff.patch", "patch", None, paths)
        assert caught.value.diagnostic["check"] == check


def test_fixture_key_body():
    from review_run.backends.gemini_web import Stop, text_only

    for gap in (b"\n", br"\n", b'" +\n"', b"\nProc-Type: 4,ENCRYPTED\nDEK-Info: AES-256-CBC,00\n",
                b"\n-----END PRIVATE KEY-----\n", b"." * 4097 + _KEY_HEADER, b"." * 4064,
                _KEY_HEADER + b"." * 4050):
        with pytest.raises(Stop) as caught:
            text_only(_KEY_HEADER + gap + b"Az9+/" * 12 + b"abcd", 20, "tests/a.py")
        assert caught.value.diagnostic["check"] == "private_key"
    text_only(_KEY_HEADER + b"." * 4065 + b"A" * 32, 20, "tests/a.py")
    for sign in (b"+", b"-"):
        raw = b"diff --git a/a b/a\n" + sign + _KEY_HEADER + b"\n" + sign + b"A" * 64
        with pytest.raises(Stop) as caught:
            text_only(raw, 20, "diff.patch", "patch", None, ["tests/a.py"])
        assert caught.value.diagnostic["check"] == "private_key"


def test_fixture_checks_continue():
    from review_run.backends.gemini_web import Stop, text_only

    raw = _KEY_HEADER + b"\nghp_" + b"a" * 16 + b"\n"
    for suffix, check in ((b"DB_PASSWORD" + b"=x", "env_assignment"), (b"\0", "nul"),
                          (b"ghp_" + b"Fake1234" * 2, "known_token"),
                          (b"password = " + b'"' + b"Fake1234" * 2 + b'"', "secret_assignment")):
        with pytest.raises(Stop) as caught:
            text_only(raw + suffix, 20, "tests/a.py")
        assert caught.value.diagnostic["check"] == check


def test_many_fixture_markers():
    import time
    from review_run.backends.gemini_web import text_only

    raw = (_KEY_HEADER + b"\nghp_" + b"A" * 16 + b"\n") * 50000
    start = time.process_time()
    text_only(raw, 20, "tests/a.py")
    assert time.process_time() - start < 10


@pytest.mark.parametrize("kind", ["spec", "code"])
def test_google_priority_spelling(repo, fake, kind):
    from review_run.google import Stop, validate

    use_kind(repo, kind)
    row = reserve(repo, fake)
    obj = payload(repo, row["manifest"], True)
    finding = obj["result"]["findings"][0]
    for n in range(4):
        finding.update(priority=n, title=f"[P{n}] issue")
        code, expected, check = validate(repo, row, fence(obj))
        assert code == 10 and check["status"] == "fail"
        for value in (f"P{n}", f" p{n}\t", str(n)):
            finding["priority"] = value
            actual, parsed, report = validate(repo, row, fence(obj))
            assert (actual, parsed) == (code, expected)
            warning, = report.pop("warnings")
            assert report == check
            assert warning["code"] == "corrected_priority"
            assert warning["items"] == [{"field": "findings[0].priority", "from": value, "to": n}]
    finding["title"] = "[P1] issue"
    for value in ("high", "P1/P2", "P1相当", "1.0", 1.5, True, False, "", " ", "P4", "01", "P 1", "１", None):
        finding["priority"] = value
        with pytest.raises(Stop):
            validate(repo, row, fence(obj))


@pytest.mark.parametrize("status,coverage", [("pass", "complete"), ("pass", "incomplete"), ("fail", "complete"), ("pass", None)])
def test_gate_coverage_repair(repo, cli, tmp_path, status, coverage):
    args, obj, again = repair_ready(repo, cli, tmp_path, "quality-gate")
    result = obj["result"]
    del result["summary"], result["prior_obligation_dispositions"]
    for item in result["perspectives"]:
        item["name"] = item.pop("id")
        item["status"] = status
        if coverage:
            item["coverage"] = coverage
    answers(tmp_path, obj, again)
    if (status, coverage) != ("pass", "complete"):
        assert cli(*args, rc=20)["error"] == "validation_failed"
        assert len(sent_calls(tmp_path)) == 1
        return
    info = cli(*args)
    assert info["validated"] and len(sent_calls(tmp_path)) == 2
    assert json.loads(Path(info["output_path"]).read_bytes()) == again["result"]
    warning = next(w for w in info["warnings"] if w["code"] == "corrected_field_name")
    assert {"field": "perspectives[0]", "from": "coverage", "to": "status"} in warning["items"]
