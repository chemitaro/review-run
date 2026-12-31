"""Exercise the public pin command and its outputs as review inputs."""

import json
import os
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

import pytest

from test_review_run import commit_fixture, content_ref, make_fake_contracts, run_mock_review
from review_run.cli import main


def test_pin_appends_fixed_documents_and_runs(tmp_path, capsys):
    make_fake_contracts(tmp_path)
    tracked = tmp_path / "requirement.md"
    modified = tmp_path / "plan.md"
    for path in (tracked, modified):
        path.write_text("Original", encoding="utf-8")
    commit_fixture(tmp_path, tracked.name, modified.name)
    modified.write_text("Changed", encoding="utf-8")
    untracked = tmp_path / "decision.md"
    untracked.write_text("New decision", encoding="utf-8")
    outside = tmp_path.with_name(tmp_path.name + "-external.md")
    outside.write_text("External authority", encoding="utf-8")
    alias = tmp_path / "linked.md"
    alias.symlink_to(outside)
    packet = tmp_path / "packet.json"
    original = {"objective": "review this change", "documents": [{"path": tracked.name, "role": "requirement"}],
                "additional_instructions": ["Preserve keys"]}
    packet.write_text(json.dumps(original), encoding="utf-8")

    assert main([
        "pin", "--repo", str(tmp_path), "--packet", str(packet), "--doc", f"plan={modified.name}",
        "--doc", f"decision={untracked.name}", "--doc", f"authority={alias.name}",
    ]) == 0, capsys.readouterr()
    summary = json.loads(capsys.readouterr().out)
    added = [content_ref(modified, "plan"), content_ref(untracked, "decision"), content_ref(outside, "authority")]
    assert summary == {"ok": True, "packet": str(packet), "documents": added}
    written = json.loads(packet.read_bytes())
    assert list(written) == ["packet_version", *original]
    assert written == {**original, "packet_version": 2, "documents": [*original["documents"], *added]}
    for kind in ("spec", "code"):
        assert run_mock_review(
            tmp_path, "--kind", kind, "--packet", str(packet), "--provider", "anthropic", "--billing", "sub-only",
            "--model", "test",
        ) == 0, capsys.readouterr()
        result = json.loads(capsys.readouterr().out)
        meta = json.loads(Path(result["meta_path"]).read_bytes())
        assert [item["pin"] for item in meta["spec_bindings"]] == ["commit", "sha256", "sha256", "sha256"]


@pytest.mark.parametrize("dirty", [True, False])
def test_pin_replace_refreshes_worktree_binding(tmp_path, capsys, monkeypatch, dirty):
    repo = tmp_path / "repo"
    repo.mkdir()
    head = commit_fixture(repo)
    document = tmp_path / "external.md"
    document.write_text("Revised specification", encoding="utf-8")
    contract = make_fake_contracts(tmp_path)
    monkeypatch.setenv("REVIEW_CONTRACT_DIR", str(contract))
    state = {"head": head, "branch": "test", "dirty": dirty, "digest": "b" * 64}
    (contract / "worktree-digest.py").write_text(f"print({json.dumps(state)!r})\n", encoding="utf-8")
    packet = tmp_path / "packet.json"
    original = {"packet_version": 2, "objective": "preserve", "expected_sha": "0" * 40,
                "worktree": "clean" if dirty else "dirty", "documents": []}
    if not dirty:
        original["worktree_digest"] = "a" * 64
    packet.write_text(json.dumps(original), encoding="utf-8")
    args = ["pin", "--repo", str(repo), "--packet", str(packet), "--doc", f"spec={document}", "--replace"]
    assert main([*args, "--dry-run"]) == 0, capsys.readouterr()
    draft = json.loads(capsys.readouterr().out)
    assert json.loads(packet.read_bytes()) == original
    assert draft["worktree"] == ("dirty" if dirty else "clean")
    assert draft["expected_sha"] == head
    if dirty:
        assert draft["worktree_digest"] == "b" * 64
    else:
        assert "worktree_digest" not in draft
    assert draft["documents"] == [content_ref(document)]
    assert draft["objective"] == "preserve"
    assert main(args) == 0, capsys.readouterr()
    assert json.loads(packet.read_bytes()) == draft


@pytest.mark.parametrize("tracked", [True, False])
def test_pin_replace_does_not_invalidate_its_own_digest(tmp_path, capsys, monkeypatch, tracked):
    repo = tmp_path / "repo"
    repo.mkdir()
    packet = repo / "packet.json"
    original = b'{"worktree":"clean","documents":[]}'
    packet.write_bytes(original)
    (repo / "spec.md").write_text("Revised", encoding="utf-8")
    head = commit_fixture(repo, "spec.md", *([packet.name] if tracked else []))
    contract = make_fake_contracts(tmp_path)
    monkeypatch.setenv("REVIEW_CONTRACT_DIR", str(contract))
    state = {"head": head, "dirty": not tracked, "digest": "c" * 64}
    (contract / "worktree-digest.py").write_text(f"print({json.dumps(state)!r})\n", encoding="utf-8")
    assert main(["pin", "--repo", str(repo), "--packet", str(packet), "--replace", "--doc", "spec=spec.md"]) == 64
    assert "ignored" in json.loads(capsys.readouterr().out)["error"]
    assert packet.read_bytes() == original


@pytest.mark.parametrize("rejected", [False, True])
def test_pin_replace_matches_run_auto_numbering(tmp_path, capsys, rejected):
    make_fake_contracts(tmp_path)
    doc = tmp_path / "spec.md"
    doc.write_text("Revised", encoding="utf-8")
    commit_fixture(tmp_path, doc.name)
    review = tmp_path.with_name(tmp_path.name + "-review")
    review.mkdir()
    first = review / "round-1.json"
    first.write_text("{}", encoding="utf-8")
    if rejected:
        (review / "round-2.check.json").write_text('{"valid":false}', encoding="utf-8")
    packet = tmp_path / "packet.json"
    original = {"output_path": str(first), "documents": []}
    packet.write_text(json.dumps(original), encoding="utf-8")
    args = ["pin", "--repo", str(tmp_path), "--packet", str(packet), "--doc", "spec=spec.md", "--replace"]
    assert main([*args, "--dry-run"]) == 0, capsys.readouterr()
    draft = json.loads(capsys.readouterr().out)
    assert json.loads(packet.read_bytes()) == original
    assert draft["output_path"] == str(review / ("round-3.json" if rejected else "round-2.json"))
    for _ in range(2):
        assert main(args) == 0, capsys.readouterr()
        capsys.readouterr()
        assert json.loads(packet.read_bytes()) == draft
    assert run_mock_review(
        tmp_path, "--packet", str(packet), "--provider", "anthropic", "--billing", "sub-only", "--model", "test",
    ) == 0, capsys.readouterr()
    assert json.loads(capsys.readouterr().out)["output_path"] == draft["output_path"]


def test_pin_preserves_custom_output_and_legacy_worktree_path(tmp_path, capsys):
    (tmp_path / "spec.md").write_text("Revised", encoding="utf-8")
    head = commit_fixture(tmp_path, "spec.md")
    packet = tmp_path / "packet.json"
    custom = str(tmp_path / "spec-1.json")
    original = {"worktree": str(tmp_path), "expected_sha": "0" * 40, "output_path": custom}
    packet.write_text(json.dumps(original), encoding="utf-8")
    args = ["pin", "--repo", str(tmp_path), "--packet", str(packet), "--doc", "spec=spec.md"]
    assert main(args) == 0, capsys.readouterr()
    appended = json.loads(packet.read_bytes())
    assert all(appended[key] == value for key, value in original.items())
    assert main([*args, "--replace"]) == 0, capsys.readouterr()
    assert json.loads(packet.read_bytes()) == {**appended, "expected_sha": head}


def test_pin_directory_order_and_dry_run_replacement(tmp_path, capsys):
    folder = tmp_path / "specs"
    folder.mkdir()
    explicit = tmp_path / "decision.md"
    explicit.write_text("Decision", encoding="utf-8")
    (tmp_path / "linked-target.md").write_text("Design", encoding="utf-8")
    for name in ("plan.md", "requirement.md", "requirement.cue", "spec.cue", "README.md"):
        (folder / name).write_text(name, encoding="utf-8")
    (folder / "design.md").symlink_to("../linked-target.md")
    commit_fixture(tmp_path)
    packet = tmp_path / "existing.json"
    original = b'{"objective":"unchanged","packet_version":2,"documents":[{"path":"old.md","role":"spec"}]}\n'
    packet.write_bytes(original)
    args = ["pin", "--repo", str(tmp_path), "--packet", str(packet), "--dir", "specs",
            "--doc", "decision=decision.md", "--replace"]
    assert main([*args, "--dry-run"]) == 0
    captured = capsys.readouterr()
    draft = json.loads(captured.out)
    assert packet.read_bytes() == original
    assert list(draft) == ["objective", "packet_version", "documents"]
    assert [ref["role"] for ref in draft["documents"]] == ["decision", "requirement", "requirement", "design", "plan", "spec"]
    assert [Path(ref["path"]).name for ref in draft["documents"]] == [
        "decision.md", "requirement.cue", "requirement.md", "linked-target.md", "plan.md", "spec.cue",
    ]
    assert captured.err == f"review-run pin: skipped {folder / 'README.md'}\n"
    assert main(args) == 0, capsys.readouterr()
    assert json.loads(packet.read_bytes()) == draft


@pytest.mark.parametrize("args", [
    [], ["--doc", "unknown=spec.md"], ["--doc", "spec=missing.md"], ["--dir", "empty"],
    ["--doc", "spec=spec.md", "--doc", "decision=alias.md"],
    ["--format", "authority-paths", "--replace", "--doc", "spec.md"],
])
def test_pin_rejects_invalid_requests_without_writing(tmp_path, capsys, args):
    (tmp_path / "spec.md").write_text("Original", encoding="utf-8")
    (tmp_path / "alias.md").symlink_to("spec.md")
    (tmp_path / "empty").mkdir()
    packet = tmp_path / "packet.json"
    assert main(["pin", "--repo", str(tmp_path), "--packet", str(packet), *args]) == 64
    assert json.loads(capsys.readouterr().out)["ok"] is False
    assert not packet.exists()


@pytest.mark.parametrize(("contents", "reason"), [
    (b'{"packet_version":1}', "packet_version"),
    (b'{"packet_version":2,"documents":{}}', "documents"),
    (b'{"packet_version":2,"documents":[],"documents":[]}', "duplicate key"),
    (b'{"documents":[{"path":"alias.md","role":"spec"}]}', "duplicate specification document"),
])
def test_pin_preserves_invalid_or_duplicate_existing_packet(tmp_path, capsys, contents, reason):
    (tmp_path / "spec.md").write_text("Original", encoding="utf-8")
    (tmp_path / "alias.md").symlink_to("spec.md")
    packet = tmp_path / "packet.json"
    packet.write_bytes(contents)
    assert main(["pin", "--repo", str(tmp_path), "--packet", str(packet), "--doc", "plan=spec.md"]) == 64
    assert reason in json.loads(capsys.readouterr().out)["error"]
    assert packet.read_bytes() == contents


def test_pin_atomic_replace_failure_preserves_original(tmp_path, capsys, monkeypatch):
    source = tmp_path / "spec.md"
    source.write_text("Contract", encoding="utf-8")
    packet = tmp_path / "packet.json"
    original = b'{"objective":"retain me"}\n'
    packet.write_bytes(original)
    before = set(tmp_path.iterdir())

    def reject_replace(src, dst):
        assert Path(src).parent == Path(dst).parent == tmp_path
        assert json.loads(Path(src).read_bytes())["packet_version"] == 2
        raise OSError("test replace failure")

    monkeypatch.setattr(os, "replace", reject_replace)
    assert main(["pin", "--repo", str(tmp_path), "--packet", str(packet), "--doc", "spec=spec.md"]) == 64
    assert "test replace failure" in json.loads(capsys.readouterr().out)["error"]
    assert packet.read_bytes() == original
    assert set(tmp_path.iterdir()) == before


@pytest.fixture
def pinned_campaign(tmp_path, capsys):
    tracked = tmp_path / "design.md"
    tracked.write_text("Design before review", encoding="utf-8")
    head = commit_fixture(tmp_path, tracked.name)
    external = tmp_path.with_name(tmp_path.name + "=decision.md")
    external.write_text("A governing decision", encoding="utf-8")
    assert main([
        "pin", "--repo", str(tmp_path), "--format", "authority-paths", "--doc", f"design={tracked.name}",
        "--doc", str(external),
    ]) == 0, capsys.readouterr()
    authorities = json.loads(capsys.readouterr().out)
    assert authorities == [tracked.name, {"path": str(external), "sha256": sha256(external.read_bytes()).hexdigest()}]
    campaign = tmp_path / "campaign.json"
    campaign.write_text(json.dumps({
        "schema_version": 2, "kind": "final_quality_gate_campaign", "campaign_id": "pin-integration",
        "repository": str(tmp_path), "branch": "test", "base_sha": head, "objective": "Review the pinned design",
        "scope": {"summary": "Pin integration", "included": ["design"], "excluded": [], "directly_affected_contracts": []},
        "authority_paths": authorities, "record_paths": ["report.md"],
        "active_perspectives": ["functional-correctness", "requirements-closure"], "review_questions": [],
        "additional_instructions": [], "test_commands": ["pytest"], "assurance": "standard", "second_opinion": "none",
    }), encoding="utf-8")
    return campaign, head


def test_pinned_authority_paths_run_quality_gate(tmp_path, capsys, pinned_campaign):
    make_fake_contracts(tmp_path)
    campaign, head = pinned_campaign
    assert run_mock_review(
        tmp_path, "--kind", "quality-gate", "--campaign", str(campaign), "--expected-sha", head,
        "--provider", "anthropic", "--billing", "sub-only", "--model", "test",
    ) == 0, capsys.readouterr()
    summary = json.loads(capsys.readouterr().out)
    meta = json.loads(Path(summary["meta_path"]).read_bytes())
    assert meta["spec_binding_source"]["type"] == "campaign"
    assert [(doc["role"], doc["pin"]) for doc in meta["spec_bindings"]] == [("authority", "commit"), ("authority", "sha256")]


def test_pinned_authority_paths_pass_installed_campaign_validator(pinned_campaign):
    validator = Path.home() / ".agents/libexec/review-contracts/validate-review.py"
    if not validator.is_file():
        pytest.skip("installed review-contracts campaign validator is unavailable")
    campaign, head = pinned_campaign
    result = subprocess.run(
        [sys.executable, str(validator), "--kind", "campaign", "--campaign", str(campaign), "--expected-sha", head],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
