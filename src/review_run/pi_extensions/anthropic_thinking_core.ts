// Pi 0.73.1 decides adaptive thinking by model-name substrings that predate Claude 5, so it sends
// thinking.type "enabled" or "disabled", which Claude 5 models reject. This rewrites such requests.

const CLAUDE_MODEL = /^claude-[a-z]+-(\d+)(?:[-.]|$)/;
const PASSED_THROUGH = new Set(["medium", "high", "xhigh", "max"]);
const LOWERED = new Set(["off", "minimal", "low"]);

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function anthropicEffort(effort: string | undefined): string {
  if (effort !== undefined && LOWERED.has(effort)) return "low";
  if (effort !== undefined && PASSED_THROUGH.has(effort)) return effort;
  return "high";
}

export function rewriteAnthropicThinking(payload: unknown, effort: string | undefined): unknown {
  if (!isRecord(payload) || typeof payload.model !== "string") return payload;
  const match = CLAUDE_MODEL.exec(payload.model);
  if (match === null || Number(match[1]) < 5) return payload;
  const thinking = payload.thinking;
  if (!isRecord(thinking) || (thinking.type !== "enabled" && thinking.type !== "disabled")) return payload;
  const outputConfig = isRecord(payload.output_config) ? payload.output_config : {};
  return {
    ...payload,
    thinking: { type: "adaptive", display: thinking.display ?? "summarized" },
    output_config: { ...outputConfig, effort: anthropicEffort(effort) },
  };
}
