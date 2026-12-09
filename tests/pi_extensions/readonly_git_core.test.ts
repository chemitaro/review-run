import assert from "node:assert/strict";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test, type TestContext } from "node:test";

test("git_readonly builds argv for read-only commands", async () => {
  const { buildGitArgv } = await import("../../src/review_run/pi_extensions/readonly_git_core.ts");
  for (const args of [
    ["status"], ["diff", "--stat", "main...HEAD"], ["show", "HEAD:README.md"],
    ["log", "-n", "5", "--", "src"], ["rev-parse", "HEAD"], ["ls-files"],
    ["merge-base", "main", "HEAD"], ["branch", "--show-current"],
  ]) {
    const protections = ["diff", "show", "log"].includes(args[0])
      ? ["--no-ext-diff", "--no-textconv"]
      : [];
    assert.deepEqual(buildGitArgv(args), [
      "--no-pager", "--no-optional-locks", args[0], ...protections, ...args.slice(1),
    ]);
  }
});

async function mockGit(t: TestContext, version: string, body: string, versionExit = 0) {
  const root = await mkdtemp(join(tmpdir(), "review-run-git-test-"));
  t.after(() => rm(root, { recursive: true, force: true }));
  const cmd = join(root, "git");
  const marker = join(root, "git-invocations.json");
  const script = `#!${process.execPath}
const fs = require('node:fs');
const args = process.argv.slice(2);
if (args[0] === '--version') {
  fs.appendFileSync(${JSON.stringify(`${marker}.version`)}, '1');
  console.log(${JSON.stringify(version)});
  process.exit(${versionExit});
}
const env = Object.fromEntries(Object.entries(process.env).filter(([key]) => key.startsWith('GIT_')));
fs.appendFileSync(${JSON.stringify(marker)}, JSON.stringify({ args, env }) + '\\n');
${body}
`;
  await writeFile(cmd, script, { mode: 0o700 });
  return { root, gitCmd: cmd, marker };
}

test("git_readonly spawns Git without a shell and with lazy fetch disabled", async (t) => {
  const { runGitReadonly } = await import("../../src/review_run/pi_extensions/readonly_git_core.ts");
  const mock = await mockGit(t, "git version 2.56.0", `process.stdout.write('read-only output');`);
  const args = ["log", "--format=%H; harmless literal /tmp/example"];
  const result = await runGitReadonly(mock.root, args, { gitCmd: mock.gitCmd });
  assert.equal(result.exitCode, 0);
  assert.equal(result.stdout, "read-only output");
  const invocation = JSON.parse(await readFile(mock.marker, "utf-8"));
  assert.deepEqual(invocation.args, ["--no-pager", "--no-optional-locks", "log", "--no-ext-diff", "--no-textconv", args[1]]);
  assert.deepEqual(invocation.env, {
    GIT_PAGER: "cat", GIT_TERMINAL_PROMPT: "0", GIT_OPTIONAL_LOCKS: "0", GIT_NO_LAZY_FETCH: "1",
  });
});

test("git_readonly accepts the documented flags and value forms", async () => {
  const { buildGitArgv } = await import("../../src/review_run/pi_extensions/readonly_git_core.ts");
  const diff = [
    "-p", "--patch", "--stat", "--numstat", "--shortstat", "--summary", "--name-only", "--name-status",
    "--raw", "--no-color", "--word-diff", "-w", "--ignore-all-space", "-b", "--ignore-space-change",
    "--ignore-blank-lines", "-M", "--find-renames", "--no-renames", "--full-index", "--no-ext-diff",
    "--no-textconv", "-U10", "--unified=12", "--diff-filter=AM", "--word-diff=porcelain", "-M50%",
  ];
  const history = [
    "--oneline", "--abbrev-commit", "--no-abbrev-commit", "--decorate", "--no-decorate",
    "--format=%H %s", "--pretty=oneline", "--date=iso-strict", "--decorate=short", "--diff-merges=first-parent",
  ];
  const examples = {
    status: [
      "-s", "--short", "-b", "--branch", "--long", "--porcelain", "--porcelain=v1", "--porcelain=v2",
      "-z", "--ignored", "--no-renames", "--renames", "--ahead-behind", "--no-ahead-behind",
      "--untracked-files=all", "-uno",
    ],
    diff: [...diff, "--cached", "--staged", "--merge-base", "-R", "--check"],
    show: [...diff, ...history, "-s", "--no-patch", "--cc"],
    log: [
      ...diff, ...history, "--follow", "--graph", "--reverse", "--all", "--merges", "--no-merges",
      "--first-parent", "--date-order", "--topo-order", "--left-right", "--cc", "-20", "--max-count=10",
      "--skip=2", "--since=2026-01-01", "--author=Name", "-Sneedle", "-Gneedle",
    ],
    "rev-parse": [
      "--verify", "-q", "--quiet", "--short", "--abbrev-ref", "--symbolic-full-name", "--show-toplevel",
      "--show-prefix", "--is-inside-work-tree", "--short=12",
    ],
    "ls-files": [
      "-c", "--cached", "-m", "--modified", "-d", "--deleted", "-o", "--others", "--exclude-standard",
      "-s", "--stage", "-z", "--full-name", "--error-unmatch",
    ],
    "merge-base": ["--is-ancestor", "--all", "--octopus"],
    branch: ["--show-current"],
  };
  for (const [subcommand, flags] of Object.entries(examples)) {
    for (const flag of flags) assert.equal(buildGitArgv([subcommand, flag]).at(-1), flag);
  }
  for (const subcommand of ["log", "show"]) {
    assert.deepEqual(buildGitArgv([subcommand, "-n", "10"]).slice(-2), ["-n", "10"]);
  }
  assert.equal(buildGitArgv(["diff", "HEAD~1.."]).at(-1), "HEAD~1..");
});

test("git_readonly rejects unsupported argv before spawning any process", async (t) => {
  const { GitArgError, runGitReadonly } = await import("../../src/review_run/pi_extensions/readonly_git_core.ts");
  const mock = await mockGit(t, "git version 2.56.0", "");
  const rejected = [
    ["commit", "-m", "x"], ["push"], ["config", "x", "y"], ["checkout", "main"], ["reset", "--hard"],
    ["clean", "-fd"], ["stash"], ["gc"], ["fetch"], ["apply"], ["grep", "x"], ["format-patch", "HEAD~1"],
    ["branch"], ["branch", "-D", "x"], ["branch", "--show-current", "x"], ["branch", "new"],
    ["log", "-c", "core.pager=sh"], ["log", "-cfoo"], ["log", "-C", "/tmp"], ["log", "-C/tmp"],
    ["diff", "--config-env=x=y"], ["status", "--git-dir=/tmp/x"], ["status", "--git-dir", "/tmp/x"],
    ["status", "--work-tree=/tmp"], ["log", "--namespace=x"], ["log", "--exec-path=/tmp"],
    ["log", "--super-prefix=x"], ["diff", "--attr-source=HEAD"], ["diff", "--ext-diff"], ["diff", "--textconv"],
    ["show", "--output=/tmp/x"], ["log", "--output", "/tmp/x"], ["diff", "--no-index", "/tmp/x", "x"],
    ["log", "--paginate"], ["diff", "--open-files-in-pager"], ["diff", "--out=/tmp/x"], ["diff", "--ext"],
    ["diff", "--text"], ["status", "--git"], ["status", "--work"], ["log", "--o"], ["log", "--rem"],
    ["log", "--sta"], ["log", "--remerge-diff"], ["show", "--remerge-diff", "HEAD"], ["diff", "--remerge-diff"],
    ["log", "-p", "--diff-merges=remerge"], ["show", "--diff-merges=r"], ["log", "--diff-merges=on"],
    ["log", "-m", "-p"], ["log", "--frobnicate"], ["diff", "--color"], ["log", "--show-signature"],
    ["log", "--format=%G?"], ["log", "--pretty=%GG"], ["log", "--format=%+G?"], ["show", "--pretty=%-GG"],
    ["log", "--format=% G?"], ["status", "-sb"], ["diff", "-pw"], ["rev-parse", "--git-path", "x"],
    ["ls-files", "--with-tree=HEAD"], ["merge-base", "--fork-point", "main"], ["log", "-"],
    ["status", "--porcelain=v3"], ["status", "--untracked-files=yes"], ["log", "-n", "abc"], ["log", "-n"],
    ["diff", "-Ufoo"], ["log", "--date=format:%c"], ["diff", "--diff-filter=Z"], ["diff", "/tmp/x", "x"],
    ["show", "../x"], ["log", "--", "a/../../x"], ["diff", "--", "--output=/tmp/x"], [],
    ["log", ...Array(64).fill("HEAD")], ["log", "a".repeat(4097)], ["log", "a\0b"], ["log", 5],
  ];
  for (const args of rejected) {
    await assert.rejects(runGitReadonly(mock.root, args as string[], { gitCmd: mock.gitCmd }), GitArgError, JSON.stringify(args));
  }
  for (const root of ["relative/path", join(mock.root, "absent"), mock.gitCmd]) {
    await assert.rejects(runGitReadonly(root, ["status"], { gitCmd: mock.gitCmd }), GitArgError);
  }
  await assert.rejects(readFile(mock.marker), { code: "ENOENT" });
  await assert.rejects(readFile(`${mock.marker}.version`), { code: "ENOENT" });
});

test("git_readonly rejects old, unknown, and failed Git version probes", async (t) => {
  const { GitVersionError, parseGitVersion, runGitReadonly } = await import("../../src/review_run/pi_extensions/readonly_git_core.ts");
  const rejected = [["git version 2.44.2", 0], ["not git", 0], ["git version 2.56.0", 1]] as const;
  for (const [version, exitCode] of rejected) {
    const mock = await mockGit(t, version, "", exitCode);
    for (let attempt = 0; attempt < 2; attempt++) {
      await assert.rejects(runGitReadonly(mock.root, ["status"], { gitCmd: mock.gitCmd }), GitVersionError);
    }
    await assert.rejects(readFile(mock.marker), { code: "ENOENT" });
    assert.equal(await readFile(`${mock.marker}.version`, "utf-8"), "1");
  }
  assert.deepEqual(parseGitVersion("git version 2.56.0"), [2, 56, 0]);
  assert.deepEqual(parseGitVersion("git version 2.54.0 (Apple Git-157)"), [2, 54, 0]);
  assert.deepEqual(parseGitVersion("git version 2.45"), [2, 45, 0]);
  assert.equal(parseGitVersion(""), null);
});

test("git_readonly filters inherited Git overrides and API keys", async () => {
  const { gitChildEnv } = await import("../../src/review_run/pi_extensions/readonly_git_core.ts");
  assert.deepEqual(gitChildEnv({
    GIT_DIR: "x", GIT_WORK_TREE: "x", GIT_EXTERNAL_DIFF: "x", GIT_CONFIG_COUNT: "1", GIT_NO_LAZY_FETCH: "0",
    OPENAI_API_KEY: "fake", ANTHROPIC_API_KEY: "fake", PATH: "/bin",
  }), {
    PATH: "/bin", GIT_PAGER: "cat", PAGER: "cat", GIT_TERMINAL_PROMPT: "0", GIT_OPTIONAL_LOCKS: "0",
    GIT_NO_LAZY_FETCH: "1",
  });
});

test("git_readonly caps UTF-8 output and marks truncation", async (t) => {
  const { formatGitResult, runGitReadonly } = await import("../../src/review_run/pi_extensions/readonly_git_core.ts");
  const mock = await mockGit(t, "git version 2.56.0", `process.stdout.write('あ'.repeat(24000));`);
  const result = await runGitReadonly(mock.root, ["log"], { gitCmd: mock.gitCmd });
  assert.equal(result.truncated, true);
  assert.equal(result.timedOut, false);
  assert.equal(result.stdout, "あ".repeat(Math.floor(65536 / 3)));
  assert.match(formatGitResult(result), /output truncated at 65536 bytes/);
});

test("git_readonly kills a Git command at the timeout", async (t) => {
  const { formatGitResult, runGitReadonly } = await import("../../src/review_run/pi_extensions/readonly_git_core.ts");
  const mock = await mockGit(t, "git version 2.56.0", "console.log(process.pid); setInterval(() => {}, 1000);");
  const result = await runGitReadonly(mock.root, ["status"], { gitCmd: mock.gitCmd, timeoutMs: 200 });
  assert.equal(result.timedOut, true);
  assert.equal(result.exitCode, null);
  assert.throws(() => process.kill(Number(result.stdout.trim()), 0), { code: "ESRCH" });
  assert.match(formatGitResult(result), /timed out/);
});
