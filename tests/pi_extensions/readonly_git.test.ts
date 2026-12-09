import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import { test } from "node:test";
import type { GitArgError } from "../../src/review_run/pi_extensions/readonly_git_core.ts";

interface RegisteredTool {
  name: string;
  parameters: unknown;
  execute(id: string, params: { args: string[] }): Promise<unknown>;
}

test("the Pi extension registers only git_readonly", async (t) => {
  const fakeType = `export const Type = {
    Object: (properties) => ({ type: 'object', properties }),
    Array: (items, limits) => ({ type: 'array', items, ...limits }),
    String: () => ({ type: 'string' }),
  };`;
  const hook = registerHooks({
    resolve(specifier, context, nextResolve) {
      if (specifier === "typebox" && context.parentURL?.endsWith("/readonly_git.ts")) {
        return { url: `data:text/javascript,${encodeURIComponent(fakeType)}`, shortCircuit: true };
      }
      return nextResolve(specifier, context);
    },
  });
  t.after(() => hook.deregister());
  const { default: register } = await import("../../src/review_run/pi_extensions/readonly_git.ts");
  const tools: RegisteredTool[] = [];
  register({ registerTool: (tool: RegisteredTool) => tools.push(tool) } as Parameters<typeof register>[0]);
  assert.equal(tools.length, 1);
  const [tool] = tools;
  assert.equal(tool.name, "git_readonly");
  assert.deepEqual(tool.parameters, {
    type: "object", properties: { args: { type: "array", items: { type: "string" }, minItems: 1, maxItems: 64 } },
  });

  const previousRoot = process.env.REVIEW_RUN_PI_REPO_ROOT;
  t.after(() => {
    if (previousRoot === undefined) delete process.env.REVIEW_RUN_PI_REPO_ROOT;
    else process.env.REVIEW_RUN_PI_REPO_ROOT = previousRoot;
  });
  delete process.env.REVIEW_RUN_PI_REPO_ROOT;
  await assert.rejects(tool.execute("call", { args: ["status"] }), /REVIEW_RUN_PI_REPO_ROOT/);
  process.env.REVIEW_RUN_PI_REPO_ROOT = process.cwd();
  const core = await import("../../src/review_run/pi_extensions/readonly_git_core.ts");
  const invalid = (error: unknown): error is GitArgError => error instanceof core.GitArgError;
  await assert.rejects(tool.execute("call", { args: ["commit"] }), invalid);
});
