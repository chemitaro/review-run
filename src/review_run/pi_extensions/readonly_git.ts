import type { ExtensionAPI } from "@mariozechner/pi-coding-agent";
import { Type } from "typebox";
import { formatGitResult, GitArgError, MAX_ARGS, runGitReadonly } from "./readonly_git_core.ts";

export default function (pi: ExtensionAPI): void {
  pi.registerTool({
    name: "git_readonly",
    label: "git (read-only)",
    description: 'Read Git state in the repository under review. Pass the argv after git, such as ["diff", "--stat", "main...HEAD"]. Allowed commands are status, diff, show, log, rev-parse, ls-files, merge-base, and branch --show-current.',
    parameters: Type.Object({
      args: Type.Array(Type.String(), { minItems: 1, maxItems: MAX_ARGS }),
    }),
    async execute(_toolCallId, { args }, signal) {
      const repoRoot = process.env.REVIEW_RUN_PI_REPO_ROOT;
      if (!repoRoot) {
        throw new GitArgError("git_readonly requires REVIEW_RUN_PI_REPO_ROOT");
      }
      const result = await runGitReadonly(repoRoot, args, { signal });
      return { content: [{ type: "text", text: formatGitResult(result) }], details: {} };
    },
  });
}
