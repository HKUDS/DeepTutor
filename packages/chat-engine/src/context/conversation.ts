import type {
  ContextSeed,
  JsonRecord,
  Message,
  Round,
  ToolSchema,
} from "../native/types.js";

import { fitRequest } from "./request-budget.js";
export function estimateText(text: string): number {
  // Explicitly approximate: avoid loading a large tokenizer into either runtime.
  // Provider-reported usage remains the authoritative billing count.
  let ascii = 0,
    other = 0;
  for (const char of text) {
    if (char.codePointAt(0)! < 128) ascii++;
    else other++;
  }
  return Math.ceil(ascii / 3 + other * 2);
}
export function estimateValue(value: unknown): number {
  if (typeof value === "string") return estimateText(value);
  if (Array.isArray(value))
    return value.reduce((sum, x) => sum + estimateValue(x), 0);
  if (value && typeof value === "object") {
    const x = value as JsonRecord;
    if (["image_url", "input_image", "image"].includes(String(x.type)))
      return 4096;
    return Object.entries(x).reduce(
      (sum, [key, v]) => sum + estimateText(key) + estimateValue(v),
      0,
    );
  }
  return value == null ? 0 : 1;
}
const estimate = estimateValue;

// Mirrors deeptutor/agents/loop/prompt_blocks.py retracted_snapshot: a
// replayed "tools" list goes away because native schemas replace it, not
// because there are no tools.
const RETRACTION_TEXT = new Map<string, string>([
  [
    "tools",
    "Tools are now provided as native function schemas; this list no longer applies.",
  ],
]);
export function retractedSnapshot(name: string): string {
  const text =
    RETRACTION_TEXT.get(name) ??
    "This section is now empty; earlier values no longer apply.";
  return `[Runtime context: ${name}]\n${text}`;
}

export class Conversation {
  readonly messages: Message[];
  readonly turnStart: number;
  private lastBudget: JsonRecord = {};
  private lastTools: ToolSchema[] = [];
  private transient: { after: number; messages: Message[] }[] = [];
  private projectionBoundary: number;
  private exclusions: [number, number][] = [];
  private calibration: JsonRecord | undefined;
  private windowLimit = 0;
  constructor(readonly seed: ContextSeed) {
    if (seed.calibration?.counter === "character_estimate") {
      this.calibrate(
        Number(seed.calibration.estimated),
        Number(seed.calibration.observed),
      );
    }
    this.messages = [{ role: "system", content: seed.system }, ...seed.history];
    this.turnStart = this.messages.length;
    const prior = new Map<string, unknown>();
    for (const message of this.messages)
      if (typeof message._context_snapshot === "string")
        prior.set(message._context_snapshot, message.content);
    const snapshots = { ...seed.snapshots };
    for (const name of [...prior.keys()].sort()) {
      if (!(name in snapshots)) snapshots[name] = retractedSnapshot(name);
    }
    for (const [name, value] of Object.entries(snapshots)) {
      if (prior.get(name) !== value)
        this.messages.push({
          role: "user",
          content: value,
          _context_snapshot: name,
        });
    }
    this.messages.push(structuredClone(seed.user));
    this.projectionBoundary = this.messages.length;
  }

  appendInstruction(text: string): void {
    const last = this.messages.at(-1);
    if (last?.role === "user" && typeof last.content === "string")
      last.content = `${last.content.trimEnd()}\n\n${text}`;
    else if (last?.role === "user" && Array.isArray(last.content)) {
      last.content = [...last.content, { type: "text", text }];
    } else this.messages.push({ role: "user", content: text });
  }

  appendAssistant(round: Round): void {
    const message: Message = { role: "assistant", content: round.text || null };
    if (round.toolCalls.length)
      message.tool_calls = round.toolCalls.map((c) => ({
        id: c.id,
        type: "function",
        function: { name: c.name, arguments: c.arguments },
      }));
    if (round.reasoning) {
      message.reasoning_content = round.reasoning;
      message._provider_response_state = { reasoning_content: round.reasoning };
    }
    this.messages.push(message);
  }

  beginTools(calls: { id: string; name: string }[]): void {
    this.messages.push(
      ...calls.map((call, index) => ({
        role: "tool",
        tool_call_id: call.id,
        name: call.name,
        content:
          index >= 15
            ? "Tool call not executed: this round is limited to 15 calls."
            : "[Tool result unavailable: execution was interrupted. Do not assume the side effect failed.]",
      })),
    );
  }

  appendTools(messages: Message[], transient: Message[]): void {
    this.messages.push(...messages);
    if (transient.length)
      this.transient.push({ after: this.messages.length, messages: transient });
  }
  resolveTool(callId: string, content: string): void {
    const message = [...this.messages]
      .reverse()
      .find((m) => m.role === "tool" && m.tool_call_id === callId);
    if (!message) throw new Error("Paused tool result is missing");
    message.content = content;
  }
  foldCheckpoint(summary: string): void {
    // Compact only request projection. The durable turn retains every effect,
    // including completed tool results before the checkpoint.
    this.exclusions.push([this.projectionBoundary, this.messages.length]);
    this.messages.push({
      role: "system",
      content: `[Context checkpoint]\n${summary}`,
    });
    this.projectionBoundary = this.messages.length;
  }

  private factor = 1;
  private calibrate(estimated: number, observed: number) {
    if (
      Number.isSafeInteger(estimated) &&
      estimated >= 256 &&
      Number.isSafeInteger(observed) &&
      observed > 0
    ) {
      this.calibration = { counter: "character_estimate", estimated, observed };
      this.factor = Math.max(1, Math.min(2, observed / estimated));
    }
  }
  tightenWindow(): boolean {
    if (this.windowLimit) return false;
    this.windowLimit = Math.max(
      1,
      Math.min(
        Math.floor(this.seed.contextWindow * 0.8),
        Number(this.lastBudget.input_tokens) +
          Number(this.lastBudget.reserved_output_tokens),
      ),
    );
    return true;
  }
  observe(usage: JsonRecord): void {
    const observed = Number(usage.prompt_tokens ?? usage.input_tokens);
    const estimated = Number(this.lastBudget.used_tokens);
    if (!Number.isSafeInteger(observed) || observed <= 0 || usage.estimated)
      return;
    this.calibrate(estimated, observed);
    this.lastBudget.input_tokens = observed;
    this.lastBudget.calibrated = true;
    this.lastBudget.available_tokens = Math.max(
      0,
      Number(this.lastBudget.window) -
        observed -
        Number(this.lastBudget.reserved_output_tokens) -
        Number(this.lastBudget.safety_margin_tokens),
    );
  }

  project(tools: ToolSchema[]) {
    const working: Message[] = [];
    for (const [index, message] of this.messages.entries()) {
      if (this.exclusions.some(([start, end]) => index >= start && index < end))
        continue;
      working.push(message);
      for (const image of this.transient)
        if (image.after === index + 1) working.push(...image.messages);
    }
    // History is immutable; projection only changes message envelopes/content
    // arrays. Share large text/image strings instead of cloning the full graph.
    const messages = working.map((original) => {
      const m = { ...original };
      delete m._context_snapshot;
      const state = m._provider_response_state as JsonRecord | undefined;
      if (
        m.role === "assistant" &&
        state?.reasoning_content &&
        !m.reasoning_content
      )
        m.reasoning_content = state.reasoning_content;
      delete m._provider_response_state;
      return m;
    });
    const projectImages = (indices: number[]) => {
      const seenImages = new Set<string>();
      for (const i of indices) {
        const raw = working[i]!;
        if (raw.role !== "user" || !Array.isArray(raw.content)) continue;
        messages[i]!.content = raw.content.map((block: JsonRecord) => {
          if (block.type !== "image_url") return block;
          const url = String(
            (block.image_url as JsonRecord | undefined)?.url ?? "",
          );
          if (!url.startsWith("data:image/")) return block;
          const key = JSON.stringify(block);
          if (seenImages.has(key))
            return {
              type: "text",
              text: "[Image already supplied earlier in this conversation.]",
            };
          seenImages.add(key);
          return block;
        });
      }
    };
    projectImages(messages.map((_, i) => i));
    const toolTokens = estimate(tools);
    const seed = this.windowLimit
      ? {
          ...this.seed,
          contextWindow: this.windowLimit,
          windowSource: "default",
        }
      : this.seed;
    const fit = fitRequest(
      seed,
      working,
      messages,
      toolTokens,
      estimate,
      this.factor,
      projectImages,
    );
    const total = fit.total - toolTokens;
    const systemTokens = estimate(
      fit.messages.filter((m) => m.role === "system"),
    );
    this.lastTools = tools;
    this.lastBudget = {
      window: seed.contextWindow,
      ...fit.budget,
      window_estimated: !seed.windowSource || seed.windowSource === "default",
      used_tokens: total + toolTokens,
      free_tokens: Math.max(0, seed.contextWindow - total - toolTokens),
      model: this.seed.model,
      counter: "character_estimate",
      deferred_tool_count: 0,
      segments: [
        { key: "system_prompt", tokens: systemTokens },
        { key: "messages", tokens: total - systemTokens },
        { key: "tool_schemas", tokens: toolTokens },
      ],
    };
    return {
      messages: fit.messages,
      snipped: fit.snipped,
      outputTokens: fit.outputTokens,
    };
  }
  budget(): JsonRecord {
    return this.lastBudget;
  }
  checkpoint(): JsonRecord {
    const messages = structuredClone(this.messages.slice(this.turnStart));
    // Record a coherent replay even when the process dies during a tool batch.
    const answered = new Set(
      messages.filter((m) => m.role === "tool").map((m) => m.tool_call_id),
    );
    const complete: Message[] = [];
    for (const message of messages) {
      complete.push(message);
      for (const call of (message.tool_calls ?? []) as JsonRecord[]) {
        if (!answered.has(call.id))
          complete.push({
            role: "tool",
            tool_call_id: call.id,
            content:
              "[Tool result unavailable: execution was interrupted. Do not assume the side effect failed.]",
          });
      }
    }
    return {
      version: 1,
      messages: complete,
      system: this.seed.system,
      tools: this.lastTools,
      route: this.seed.route,
      ...(this.calibration && { context_calibration: this.calibration }),
    };
  }
}
