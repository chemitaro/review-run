// PreToolUse never approves the original shell text. The replacement runs
// the same bounded, shell-free Git implementation used by Pi.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { buildGitArgv, formatGitResult, runGitReadonly } from "./pi_extensions/readonly_git_core.ts";

const quote = value => "'" + value.replaceAll("'", "'\\''") + "'";

if (process.argv[2] === "run") {
  const result = await runGitReadonly(process.cwd(), process.argv.slice(3));
  console.log(formatGitResult(result));
  process.exitCode = result.exitCode ?? 1;
} else {
  const output = { hookEventName: "PreToolUse", permissionDecision: "deny",
    permissionDecisionReason: "Only simple read-only git commands are allowed." };
  try {
    const { tool_input: { command } } = JSON.parse(readFileSync(0, "utf8"));
    if (/^git [a-zA-Z0-9_./:@~%=,+^ -]+$/u.test(command)) {
      const args = command.trim().split(/ +/).slice(1);
      buildGitArgv(args);
      const argv = [process.execPath, fileURLToPath(import.meta.url), "run", ...args];
      output.updatedInput = { command: argv.map(quote).join(" "), run_in_background: false };
      output.permissionDecision = "allow";
      delete output.permissionDecisionReason;
    }
  } catch {
    // Malformed calls and unsupported arguments stay denied.
  }
  console.log(JSON.stringify({ hookSpecificOutput: output }));
}
