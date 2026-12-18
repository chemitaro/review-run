import assert from "node:assert/strict";
import { test } from "node:test";

const { rewriteAnthropicThinking } = await import("../../src/review_run/pi_extensions/anthropic_thinking_core.ts");

function request(model: string, thinking: Record<string, unknown>) {
  return { model, max_tokens: 32000, messages: [{ role: "user", content: "review" }], thinking };
}

test("Claude 5 requests use adaptive thinking with the review-run effort", () => {
  for (const model of ["claude-opus-5-5", "claude-fable-5-2", "claude-sonnet-5-5-20261201", "claude-opus-6"]) {
    for (const thinking of [{ type: "enabled", budget_tokens: 16000 }, { type: "disabled" }]) {
      for (const [effort, sent] of [["medium", "medium"], ["off", "low"], ["xhigh", "xhigh"]]) {
        const original = request(model, thinking);
        const snapshot = structuredClone(original);
        const rewritten = rewriteAnthropicThinking(original, effort) as Record<string, unknown>;
        assert.deepEqual(rewritten, {
          ...snapshot, thinking: { type: "adaptive", display: "summarized" }, output_config: { effort: sent },
        });
        assert.deepEqual(original, snapshot);
      }
    }
  }
});

test("effort maps like Pi's own levels and keeps output_config and display", () => {
  const cases: [string | undefined, string][] = [
    ["minimal", "low"], ["low", "low"], ["high", "high"], ["max", "max"], [undefined, "high"], ["unknown", "high"],
  ];
  for (const [effort, sent] of cases) {
    const original = {
      ...request("claude-opus-5-5", { type: "enabled", budget_tokens: 1024, display: "omitted" }),
      output_config: { format: { type: "json_schema" } },
    };
    const rewritten = rewriteAnthropicThinking(original, effort) as Record<string, any>;
    assert.deepEqual(rewritten.thinking, { type: "adaptive", display: "omitted" });
    assert.deepEqual(rewritten.output_config, { format: { type: "json_schema" }, effort: sent });
  }
});

test("other requests are returned unchanged", () => {
  const unchanged: unknown[] = [
    request("claude-opus-4-5", { type: "enabled", budget_tokens: 1024 }),
    request("claude-sonnet-4-6", { type: "disabled" }),
    request("claude-opus-5-5", { type: "adaptive" }),
    { model: "claude-opus-5-5", messages: [] },
    { model: "gpt-6.3-astra", reasoning: { effort: "high" }, input: [] },
    { model: "claude-3-5-sonnet-20241022", thinking: { type: "enabled", budget_tokens: 1024 } },
    null, "text", [],
  ];
  for (const payload of unchanged) {
    assert.equal(rewriteAnthropicThinking(payload, "medium"), payload);
  }
});

test("the extension returns undefined unless it rewrites the request", async () => {
  const { default: register } = await import("../../src/review_run/pi_extensions/anthropic_thinking.ts");
  const handlers = new Map<string, (event: { payload: unknown }) => unknown>();
  register({ on: (name: string, handler: any) => handlers.set(name, handler) } as any);
  const handler = handlers.get("before_provider_request")!;
  const previous = process.env.REVIEW_RUN_PI_EFFORT;
  process.env.REVIEW_RUN_PI_EFFORT = "medium";
  try {
    assert.equal(handler({ payload: request("claude-opus-4-5", { type: "enabled" }) }), undefined);
    assert.deepEqual(
      (handler({ payload: request("claude-opus-5-5", { type: "enabled" }) }) as any).output_config,
      { effort: "medium" },
    );
  } finally {
    if (previous === undefined) delete process.env.REVIEW_RUN_PI_EFFORT;
    else process.env.REVIEW_RUN_PI_EFFORT = previous;
  }
});
