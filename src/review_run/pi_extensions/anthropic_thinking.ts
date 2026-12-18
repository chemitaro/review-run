import type { ExtensionAPI } from "@mariozechner/pi-coding-agent";
import { rewriteAnthropicThinking } from "./anthropic_thinking_core.ts";

export default function (pi: ExtensionAPI): void {
  pi.on("before_provider_request", (event) => {
    const next = rewriteAnthropicThinking(event.payload, process.env.REVIEW_RUN_PI_EFFORT);
    return next === event.payload ? undefined : next;
  });
}
