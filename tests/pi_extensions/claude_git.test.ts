import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const hook = fileURLToPath(new URL("../../src/review_run/claude_git.mjs", import.meta.url));

function decision(command: string) {
  const input = JSON.stringify({ tool_input: { command } });
  return JSON.parse(execFileSync(process.execPath, [hook], { input, encoding: "utf8" })).hookSpecificOutput;
}

test("Claude denies execution, pipelines, compound commands and unsafe Git arguments", () => {
  for (const command of ["python3 -c 'print(1)'", "make", "pytest", "git diff | python3",
    "git status; make", "git log\npytest", "git show $(make)", "git diff --output=file", "git reset"]) {
    assert.equal(decision(command).permissionDecision, "deny", command);
  }
});

test("Claude replaces simple Git reads with the bounded runner", () => {
  for (const command of ["git diff --stat", "git show HEAD", "git log -1", "git status",
    "git rev-parse HEAD", "git ls-files", "git branch --show-current"]) {
    const result = decision(command);
    assert.equal(result.permissionDecision, "allow", command);
    assert.match(result.updatedInput.command, /claude_git\.mjs' 'run'/);
    assert.equal(result.updatedInput.run_in_background, false);
  }
});
