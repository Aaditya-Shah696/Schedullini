import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { parseSSEChunk } from "./sse";

// suppress the expected console.error noise from dropped-frame tests below
beforeEach(() => {
  vi.spyOn(console, "error").mockImplementation(() => {});
});
afterEach(() => {
  vi.restoreAllMocks();
});

describe("parseSSEChunk", () => {
  it("parses complete frames and keeps the remainder", () => {
    const buffer =
      'event: message_start\ndata: {"turn_id":"t1"}\n\n' +
      'event: text_delta\ndata: {"text":"Hel"}\n\n' +
      "event: text_delta\ndata: {\"text\":";
    const { events, rest } = parseSSEChunk(buffer);
    expect(events).toHaveLength(2);
    expect(events[0]).toEqual({ type: "message_start", data: { turn_id: "t1" } });
    expect(events[1].data.text).toBe("Hel");
    expect(rest).toContain("text_delta");
  });

  it("skips heartbeat comments", () => {
    const usage = {
      input_tokens: 10, output_tokens: 5,
      cache_read_input_tokens: 0, cache_creation_input_tokens: 0, cost_millicents: 3,
    };
    const payload = { turn_id: "t1", stop_reason: "end_turn", iterations: 2, usage };
    const { events, rest } = parseSSEChunk(`: ping\n\nevent: message_end\ndata: ${JSON.stringify(payload)}\n\n`);
    expect(events).toHaveLength(1);
    expect(events[0].type).toBe("message_end");
    expect(rest).toBe("");
  });

  // --- zod validation at the wire boundary: drop, don't pass through ---

  it("drops a frame whose JSON failed to parse, instead of passing an empty object through", () => {
    const { events } = parseSSEChunk("event: text_delta\ndata: {broken\n\n");
    expect(events).toHaveLength(0);
  });

  it("drops a frame with an unrecognized event type", () => {
    const { events } = parseSSEChunk('event: made_up_type\ndata: {"anything":true}\n\n');
    expect(events).toHaveLength(0);
  });

  it("drops a plan_patch frame with a malformed op (the exact case the plan calls out)", () => {
    const payload = {
      plan_version: 7,
      ops: [{ op: "add", code: "CS 225" }],
      violations: [],
      event_id: 12,
      actor: "agent",
    };
    const { events } = parseSSEChunk(`event: plan_patch\ndata: ${JSON.stringify(payload)}\n\n`);
    expect(events).toHaveLength(0);
  });

  it("drops a plan_patch frame with a wrong-typed field, not just a missing one", () => {
    const payload = {
      plan_version: "seven", // should be a number
      ops: [],
      violations: [],
      event_id: 12,
      actor: "agent",
    };
    const { events } = parseSSEChunk(`event: plan_patch\ndata: ${JSON.stringify(payload)}\n\n`);
    expect(events).toHaveLength(0);
  });

  it("still delivers every OTHER valid frame in the same buffer as a dropped one", () => {
    const good = { text: "hello" };
    const buffer =
      `event: text_delta\ndata: {broken\n\n` + `event: text_delta\ndata: ${JSON.stringify(good)}\n\n`;
    const { events } = parseSSEChunk(buffer);
    expect(events).toHaveLength(1);
    expect(events[0].data).toEqual(good);
  });

  it("round-trips a plan_patch frame", () => {
    const payload = {
      plan_version: 7,
      ops: [{ op: "add", code: "CS 225", term: "Fall 2026" }],
      violations: [],
      event_id: 12,
      actor: "agent",
    };
    const frame = `event: plan_patch\ndata: ${JSON.stringify(payload)}\n\n`;
    const { events } = parseSSEChunk(frame);
    expect(events[0].type).toBe("plan_patch");
    expect(events[0].data).toEqual(payload);
  });
});
