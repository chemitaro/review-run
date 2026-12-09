import { spawn } from "node:child_process";
import { stat } from "node:fs/promises";
import { isAbsolute } from "node:path";
import { StringDecoder } from "node:string_decoder";

export const ALLOWED_SUBCOMMANDS = [
  "status", "diff", "show", "log", "rev-parse", "ls-files", "merge-base", "branch",
] as const;
export type Subcommand = typeof ALLOWED_SUBCOMMANDS[number];

export const MAX_ARGS = 64;
export const MAX_ARG_LENGTH = 4096;
export class GitArgError extends Error {}

const DIFF_FLAGS = [
  "-p", "--patch", "--stat", "--numstat", "--shortstat", "--summary", "--name-only",
  "--name-status", "--raw", "--no-color", "--word-diff", "-w", "--ignore-all-space", "-b",
  "--ignore-space-change", "--ignore-blank-lines", "-M", "--find-renames", "--no-renames",
  "--full-index", "--no-ext-diff", "--no-textconv",
];
const HISTORY_FLAGS = ["--oneline", "--abbrev-commit", "--no-abbrev-commit", "--decorate", "--no-decorate"];
const DIFF_PATTERNS = [
  /^-U\d{1,4}$/, /^--unified=\d{1,4}$/, /^--diff-filter=[ACDMRTUXBacdmrtuxb*]{1,16}$/,
  /^--word-diff=(plain|porcelain|none)$/, /^-M\d{1,3}%?$/,
];
const HISTORY_PATTERNS = [
  // Git also expands signature placeholders with whitespace modifiers after `%`.
  /^--(format|pretty)=(?![\s\S]*%[+\- ]*G)[\s\S]{0,512}$/,
  /^--date=(relative|local|iso|iso-strict|rfc|short|raw|unix|default)$/,
  /^--decorate=(short|full|no)$/,
];
const MERGE_DIFF_PATTERN = /^--diff-merges=(off|none|first-parent|1|separate|combined|c|dense-combined|cc)$/;

export const OPTION_FLAGS: Record<Subcommand, readonly string[]> = {
  status: [
    "-s", "--short", "-b", "--branch", "--long", "--porcelain", "--porcelain=v1", "--porcelain=v2",
    "-z", "--ignored", "--no-renames", "--renames", "--ahead-behind", "--no-ahead-behind",
  ],
  diff: [...DIFF_FLAGS, "--cached", "--staged", "--merge-base", "-R", "--check"],
  show: [...DIFF_FLAGS, ...HISTORY_FLAGS, "-s", "--no-patch", "--cc"],
  log: [
    ...DIFF_FLAGS, ...HISTORY_FLAGS, "--follow", "--graph", "--reverse", "--all", "--merges",
    "--no-merges", "--first-parent", "--date-order", "--topo-order", "--left-right", "--cc",
  ],
  "rev-parse": [
    "--verify", "-q", "--quiet", "--short", "--abbrev-ref", "--symbolic-full-name",
    "--show-toplevel", "--show-prefix", "--is-inside-work-tree",
  ],
  "ls-files": [
    "-c", "--cached", "-m", "--modified", "-d", "--deleted", "-o", "--others", "--exclude-standard",
    "-s", "--stage", "-z", "--full-name", "--error-unmatch",
  ],
  "merge-base": ["--is-ancestor", "--all", "--octopus"],
  branch: ["--show-current"],
};

export const OPTION_PATTERNS: Record<Subcommand, readonly RegExp[]> = {
  status: [/^--untracked-files=(no|normal|all)$/, /^-u(no|normal|all)$/],
  diff: DIFF_PATTERNS,
  show: [...DIFF_PATTERNS, ...HISTORY_PATTERNS, MERGE_DIFF_PATTERN],
  log: [
    ...DIFF_PATTERNS, ...HISTORY_PATTERNS, MERGE_DIFF_PATTERN,
    /^-\d{1,6}$/, /^--max-count=\d{1,6}$/, /^--skip=\d{1,6}$/,
    /^--(since|until|after|before)=[0-9A-Za-z:._ +-]{1,64}$/, /^--(author|committer|grep)=.{1,256}$/,
    /^-S.{1,256}$/, /^-G.{1,256}$/,
  ],
  "rev-parse": [/^--short=\d{1,2}$/],
  "ls-files": [],
  "merge-base": [],
  branch: [],
};

const COUNT_OPTION = { "-n": /^\d{1,6}$/ };
export const VALUE_OPTIONS: Record<Subcommand, Record<string, RegExp>> = {
  status: {}, diff: {}, show: COUNT_OPTION, log: COUNT_OPTION,
  "rev-parse": {}, "ls-files": {}, "merge-base": {}, branch: {},
};

function isSubcommand(value: string): value is Subcommand {
  return ALLOWED_SUBCOMMANDS.some((subcommand) => subcommand === value);
}

export function buildGitArgv(args: string[]): string[] {
  if (!Array.isArray(args) || args.length === 0 || args.length > MAX_ARGS) {
    throw new GitArgError(`git_readonly requires 1 to ${MAX_ARGS} arguments`);
  }
  for (const arg of args) {
    if (typeof arg !== "string" || arg.length > MAX_ARG_LENGTH || arg.includes("\0")) {
      throw new GitArgError(`git_readonly arguments must be strings of at most ${MAX_ARG_LENGTH} characters without NUL`);
    }
  }
  const [subcommand, ...tokens] = args;
  if (!isSubcommand(subcommand)) {
    throw new GitArgError("git_readonly subcommand is not allowed");
  }
  if (subcommand === "branch" && (tokens.length !== 1 || tokens[0] !== "--show-current")) {
    throw new GitArgError("git_readonly permits only branch --show-current");
  }

  let pathsOnly = false;
  for (let i = 0; i < tokens.length; i++) {
    const token = tokens[i];
    if (!pathsOnly && token === "--") {
      pathsOnly = true;
    } else if (!pathsOnly && Object.hasOwn(VALUE_OPTIONS[subcommand], token)) {
      if (i + 1 >= tokens.length || !VALUE_OPTIONS[subcommand][token].test(tokens[i + 1])) {
        throw new GitArgError("git_readonly option value is not allowed");
      }
      i++;
    } else if (token.startsWith("-")) {
      if (pathsOnly || (!OPTION_FLAGS[subcommand].includes(token)
        && !OPTION_PATTERNS[subcommand].some((pattern) => pattern.test(token)))) {
        throw new GitArgError("git_readonly option is not allowed");
      }
    } else if (token.startsWith("/") || token.split("/").includes("..")) {
      throw new GitArgError("git_readonly requires repository-relative paths");
    }
  }

  const protections = ["diff", "show", "log"].includes(subcommand) ? ["--no-ext-diff", "--no-textconv"] : [];
  return ["--no-pager", "--no-optional-locks", subcommand, ...protections, ...tokens];
}

export const MIN_GIT_VERSION = [2, 45] as const;
export const MAX_OUTPUT_BYTES = 64 * 1024;
export const MAX_STDERR_BYTES = 8 * 1024;
export const TIMEOUT_MS = 15_000;

export class GitVersionError extends Error {}

export interface GitRunResult {
  exitCode: number | null;
  stdout: string;
  stderr: string;
  truncated: boolean;
  timedOut: boolean;
}

export function gitChildEnv(base: Record<string, string | undefined>): Record<string, string> {
  const env: Record<string, string> = {};
  for (const [key, value] of Object.entries(base)) {
    if (value !== undefined && !key.startsWith("GIT_") && !key.endsWith("_API_KEY")) {
      env[key] = value;
    }
  }
  return {
    ...env,
    GIT_PAGER: "cat",
    PAGER: "cat",
    GIT_TERMINAL_PROMPT: "0",
    GIT_OPTIONAL_LOCKS: "0",
    GIT_NO_LAZY_FETCH: "1",
  };
}

export function parseGitVersion(stdout: string): [number, number, number] | null {
  const match = /^git version (\d+)\.(\d+)(?:\.(\d+))?(?=\s|$)/.exec(stdout);
  if (!match) return null;
  const version: [number, number, number] = [Number(match[1]), Number(match[2]), Number(match[3] ?? 0)];
  return version.every(Number.isSafeInteger) ? version : null;
}

interface CaptureOptions {
  cwd?: string;
  env: Record<string, string>;
  timeoutMs: number;
  maxOutputBytes: number;
  signal?: AbortSignal;
}

function captureGit(cmd: string, argv: string[], options: CaptureOptions): Promise<GitRunResult> {
  return new Promise((resolve, reject) => {
    const { cwd, env, timeoutMs, maxOutputBytes, signal } = options;
    const child = spawn(cmd, argv, { cwd, env, shell: false, stdio: ["ignore", "pipe", "pipe"] });
    const stdout: Buffer[] = [];
    const stderr: Buffer[] = [];
    let stdoutBytes = 0;
    let stderrBytes = 0;
    let truncated = false;
    let timedOut = false;
    const kill = () => {
      child.kill("SIGKILL");
      child.stdout.destroy();
      child.stderr.destroy();
    };
    const timeout = setTimeout(() => {
      timedOut = true;
      kill();
    }, timeoutMs);
    signal?.addEventListener("abort", kill, { once: true });
    if (signal?.aborted) kill();

    child.stdout.on("data", (chunk: Buffer) => {
      const stored = chunk.subarray(0, maxOutputBytes - stdoutBytes);
      if (stored.length) stdout.push(stored);
      stdoutBytes += stored.length;
      if (stored.length < chunk.length && !truncated) {
        truncated = true;
        clearTimeout(timeout);
        kill();
      }
    });
    child.stderr.on("data", (chunk: Buffer) => {
      const stored = chunk.subarray(0, MAX_STDERR_BYTES - stderrBytes);
      if (stored.length) stderr.push(stored);
      stderrBytes += stored.length;
    });
    child.on("error", reject);
    child.on("close", (exitCode: number | null) => {
      clearTimeout(timeout);
      signal?.removeEventListener("abort", kill);
      const stdoutBuffer = Buffer.concat(stdout);
      resolve({
        exitCode,
        // Do not emit a partial UTF-8 code point at the truncation boundary.
        stdout: truncated ? new StringDecoder("utf8").write(stdoutBuffer) : stdoutBuffer.toString("utf8"),
        stderr: Buffer.concat(stderr).toString("utf8"),
        truncated,
        timedOut,
      });
    });
  });
}

const gitVersions = new Map<string, Promise<void>>();

async function checkGitVersion(gitCmd: string, env: Record<string, string>): Promise<void> {
  const result = await captureGit(gitCmd, ["--version"], {
    env, timeoutMs: TIMEOUT_MS, maxOutputBytes: MAX_STDERR_BYTES,
  }).catch(() => null);
  const version = result?.exitCode === 0 && !result.truncated ? parseGitVersion(result.stdout) : null;
  const [minMajor, minMinor] = MIN_GIT_VERSION;
  if (!version || version[0] < minMajor || (version[0] === minMajor && version[1] < minMinor)) {
    throw new GitVersionError(`git_readonly requires git >= ${minMajor}.${minMinor} (GIT_NO_LAZY_FETCH); found ${version?.join(".") ?? "unknown"}`);
  }
}

export function ensureGitVersion(gitCmd: string, env: Record<string, string>): Promise<void> {
  let checked = gitVersions.get(gitCmd);
  if (!checked) {
    checked = checkGitVersion(gitCmd, env);
    gitVersions.set(gitCmd, checked);
  }
  return checked;
}

interface RunOptions {
  gitCmd?: string;
  timeoutMs?: number;
  maxOutputBytes?: number;
  signal?: AbortSignal;
}

export async function runGitReadonly(repoRoot: string, args: string[], opts: RunOptions = {}): Promise<GitRunResult> {
  const argv = buildGitArgv(args);
  if (!isAbsolute(repoRoot) || !(await stat(repoRoot).catch(() => null))?.isDirectory()) {
    throw new GitArgError("git_readonly requires an absolute repository directory");
  }
  const env = gitChildEnv(process.env);
  const { gitCmd = "git", timeoutMs = TIMEOUT_MS, maxOutputBytes = MAX_OUTPUT_BYTES, signal } = opts;
  await ensureGitVersion(gitCmd, env);
  return captureGit(gitCmd, argv, { cwd: repoRoot, env, timeoutMs, maxOutputBytes, signal });
}

export function formatGitResult(result: GitRunResult): string {
  const lines = [`exit_code: ${result.exitCode}`, result.stdout];
  if (result.truncated) lines.push(`[git_readonly: output truncated at ${MAX_OUTPUT_BYTES} bytes]`);
  if (result.timedOut) lines.push(`[git_readonly: timed out after ${TIMEOUT_MS} ms]`);
  if (result.stderr) lines.push(`stderr:\n${result.stderr}`);
  return lines.join("\n");
}
