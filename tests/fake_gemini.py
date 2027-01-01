#!/usr/bin/env python3
"""Standalone D-01/02/07 fixture. Uses only argv and the fake's private directory."""

import hashlib
import json
import os
import sys
from pathlib import Path


def sha(b):
    return hashlib.sha256(b).hexdigest()


def option(key):
    return args[args.index(key) + 1]


args = sys.argv[1:]
root = Path(__file__).parent
with (root / "calls").open("a") as log:
    print(json.dumps(args), file=log)
with (root / "queue-env").open("a") as log:
    keys = ("GEMINI_WEB_CLI_REVIEW", "QUEUE_WAIT_MS", "QUEUE_ACTIVE")
    print(json.dumps([os.getenv(k) for k in keys]), file=log)
assert "ANTHROPIC_API_KEY" not in os.environ
req = option("--request-id")
record = Path(os.environ["GEMINI_WEB_CLI_HOME"]) / "requests" / sha(req.encode())[:16]
saved = record / "saved.json"
control = json.loads((root / "control").read_text())
# A later question in one conversation can have its own answer and control.
turn_file = root / f"control-{option('--turn')}" if args[0] == "run" else None
if turn_file and turn_file.exists():
    control = json.loads(turn_file.read_text())
if args[0] == "run":
    assert args[1] == "task" and "--thinking" not in args and "--out" not in args
    prompt = Path(option("--prompt-file")).read_bytes().decode()
    tool = option("--require-tool-mention")
    assert tool == "@Desktop Commander" and tool in prompt
    conv = option("--conversation") if "--conversation" in args else None
    n = int(option("--turn"))
    model = option("--model")
    key = ["gemini-web-cli/request/v2", "task", model, None, prompt, conv, n, tool]
    turn = dict(
        version=2,
        target_conv=conv,
        index=n,
        required_tool=tool,
        request_hash=sha(json.dumps(key, ensure_ascii=False, separators=(",", ":")).encode()),
        baseline=dict(user_queries=n - 1, model_responses=n - 1, prefix_sha256=sha(b"[]")),
        mentions=[dict(text=tool, tool=True)],
    )
    record.mkdir(parents=True)
    obj = dict(
        schema=1,
        ev="result",
        req=req,
        run="try-1",
        kind="task",
        record=str(record),
        status="completed",
        code=0,
        ok=True,
        sent="sent",
        conv=conv or "ABC_1",
        replayed=False,
        error=None,
        turn=turn,
        personal_intelligence="unavailable",
        model=dict(requested=model, selected=model, usage="unavailable", observed=None),
        answer=None,
    )
    if control.get("sent") != "not_sent":
        with (root / "sends").open("a") as log:
            print(req, file=log)
else:
    assert args == [args[0], "--request-id", req]
    if not saved.exists():
        print(
            json.dumps(
                dict(
                    schema=1,
                    ev="result",
                    req=req,
                    run=None,
                    record=None,
                    kind=None,
                    ok=False,
                    code=2,
                    status="failed",
                    sent="not_sent",
                    conv=None,
                    replayed=False,
                    answer=None,
                    model=None,
                    error=dict(code="REQUEST_NOT_FOUND", message="missing", phase=None),
                )
            )
        )
        sys.exit(2)
    obj = json.loads(saved.read_text())
    if args[0] == "recover" and obj["code"] and obj["sent"] != "not_sent":
        attempt = int(obj["run"].split("-")[1]) + 1
        obj.update(run=f"try-{attempt}", code=0, status="completed", sent="sent", ok=True,
                   conv=obj["conv"] or "ABC_1", error=None, replayed=False)
    elif args[0] == "recover" and not obj["code"]:
        obj["replayed"] = True
fresh = args[0] != "status" and not obj["replayed"]
if fresh and (not control.get("code") or control.get("code") == 11 and "answer" not in control):
    answer = record / "runs" / obj["run"] / "answer.md"
    answer.parent.mkdir(parents=True)
    own = root / f"body-{obj['turn']['index']}"
    body = (own if own.exists() else root / "body").read_bytes()
    answer.write_bytes(body)
    obj["answer"] = dict(via="copy-button", path=str(answer), out=None, chars=len(body.decode()), sha256=sha(body))
for key, val in control.items():
    dest = obj
    *parts, last = key.split(".")
    for k in parts:
        dest = dest[k]
    dest[last] = val
if fresh:
    saved.write_text(json.dumps(obj))
if "warning" in obj:
    print(json.dumps(dict(ev="warning", message=obj["warning"])), file=sys.stderr)
print(json.dumps(obj))
sys.exit(0 if args[0] == "status" else obj["code"])
