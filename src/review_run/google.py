"""Google review series, distinct from the retrying provider loop."""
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
