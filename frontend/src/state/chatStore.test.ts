import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../api/sse", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api/sse")>();
  return { ...actual, streamSSE: vi.fn() };
});

import { streamSSE } from "../api/sse";
import type { ConfirmRequest, ThreadDetail } from "../api/types";
import { RETRYABLE_ERROR_CODES, friendlyMessage, useChatStore } from "./chatStore";
import { usePlanStore } from "./planStore";

const mockedStreamSSE = vi.mocked(streamSSE);

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("friendlyMessage", () => {
  it("maps known error codes to student-facing text", () => {
    expect(friendlyMessage("provider_not_configured", "raw")).toBe(
      "The advisor isn't configured on this server yet.",
    );
    expect(friendlyMessage("budget_exhausted", "raw")).toBe("Daily limit reached; resets at 00:00 UTC.");
    expect(friendlyMessage("run_already_active", "raw")).toBe("Still working on your last message — one moment.");
  });

  it("falls back to the raw message for an unmapped or missing code", () => {
    expect(friendlyMessage("some_unmapped_code", "raw backend prose")).toBe("raw backend prose");
    expect(friendlyMessage(undefined, "raw backend prose")).toBe("raw backend prose");
  });
});

describe("RETRYABLE_ERROR_CODES", () => {
  it("flags capacity/provider hiccups as retryable, not budget/config errors", () => {
    expect(RETRYABLE_ERROR_CODES.has("rate_limited")).toBe(true);
    expect(RETRYABLE_ERROR_CODES.has("provider_error")).toBe(true);
    expect(RETRYABLE_ERROR_CODES.has("budget_exhausted")).toBe(false);
    expect(RETRYABLE_ERROR_CODES.has("provider_not_configured")).toBe(false);
  });
});

describe("thread persistence and resume", () => {
  const initialState = useChatStore.getState();

  const detail: ThreadDetail = {
    id: "thread-1",
    title: "CS advising",
    run_active: false,
    messages: [
      { role: "user", text: "Plan my CS degree", turn_id: "t1" },
      { role: "assistant", text: "Here's a draft plan.", turn_id: "t1" },
    ],
    events: [
      {
        turn_id: "t1",
        event_id: 42,
        ops: [{ op: "add", code: "CS 225", term: "FA2026" }],
        plan_version: 3,
        undone: false,
        progress_delta: { newly_satisfied: [], newly_unverified: [], newly_unsatisfied: [] },
      },
    ],
    usage: { tokens_in: 10, tokens_out: 20, cost_millicents: 5 },
  };

  beforeEach(() => {
    useChatStore.setState(initialState, true);
    localStorage.clear();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("resumeThread is a no-op when this browser has no saved thread for the user", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    await useChatStore.getState().resumeThread("user-1");

    expect(fetchMock).not.toHaveBeenCalled();
    const state = useChatStore.getState();
    expect(state.threadId).toBeNull();
    expect(state.resuming).toBe(false);
    expect(state.userId).toBe("user-1");
  });

  it("rebuilds the transcript (including diff cards) from a saved thread on resume", async () => {
    // Seed localStorage the same way the app does: switchThread persists,
    // via the store's own public API rather than a hardcoded key literal.
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(200, detail)));
    useChatStore.setState({ userId: "user-1" });
    await useChatStore.getState().switchThread("thread-1");

    // Simulate a fresh page load: reset in-memory state, keep localStorage.
    useChatStore.setState(initialState, true);
    expect(useChatStore.getState().threadId).toBeNull();

    await useChatStore.getState().resumeThread("user-1");

    const state = useChatStore.getState();
    expect(state.resuming).toBe(false);
    expect(state.threadId).toBe("thread-1");
    expect(state.threadTitle).toBe("CS advising");
    expect(state.entries.map((e) => e.kind)).toEqual(["user", "assistant", "diff"]);
    const diff = state.entries.find((e) => e.kind === "diff");
    expect(diff?.kind === "diff" && diff.patch.event_id).toBe(42);
    expect(diff?.kind === "diff" && diff.undone).toBe(false);
  });

  it("drops a saved thread id that no longer resolves (deleted, wrong account)", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(200, detail)));
    useChatStore.setState({ userId: "user-1" });
    await useChatStore.getState().switchThread("thread-1");
    useChatStore.setState(initialState, true);

    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(404, { error: "not_found", message: "gone" })));
    await useChatStore.getState().resumeThread("user-1");

    expect(useChatStore.getState().threadId).toBeNull();
    expect(useChatStore.getState().resuming).toBe(false);

    // And it really was dropped, not just skipped this once.
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    await useChatStore.getState().resumeThread("user-1");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("scopes saved threads per user id so a shared device can't leak between accounts", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(200, detail)));
    useChatStore.setState({ userId: "user-1" });
    await useChatStore.getState().switchThread("thread-1");
    useChatStore.setState(initialState, true);

    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    await useChatStore.getState().resumeThread("user-2");

    expect(fetchMock).not.toHaveBeenCalled();
    expect(useChatStore.getState().threadId).toBeNull();
  });

  it("ensureThread reuses the current thread instead of creating a new one", async () => {
    useChatStore.setState({ threadId: "existing-thread" });
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    const id = await useChatStore.getState().ensureThread();

    expect(id).toBe("existing-thread");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("ensureThread creates and persists a new thread when none exists", async () => {
    useChatStore.setState({ userId: "user-1" });
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(201, { id: "new-thread", title: "" })));

    const id = await useChatStore.getState().ensureThread();

    expect(id).toBe("new-thread");
    expect(useChatStore.getState().threadId).toBe("new-thread");
    expect(localStorage.getItem("schedullini.chat.threadId.user-1")).toBe("new-thread");
  });

  it("reset clears the persisted thread id and in-memory transcript", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(200, detail)));
    useChatStore.setState({ userId: "user-1" });
    await useChatStore.getState().switchThread("thread-1");
    expect(localStorage.getItem("schedullini.chat.threadId.user-1")).toBe("thread-1");

    useChatStore.getState().reset();

    expect(useChatStore.getState().threadId).toBeNull();
    expect(useChatStore.getState().entries).toEqual([]);
    expect(localStorage.getItem("schedullini.chat.threadId.user-1")).toBeNull();
  });

  it("reset also clears board highlights from the previous conversation", () => {
    usePlanStore.setState({
      highlights: [{ codes: ["CS 225"], style: "info", note: "from the old conversation" }],
    });

    useChatStore.getState().reset();

    expect(usePlanStore.getState().highlights).toEqual([]);
  });
});

describe("resolveConfirm", () => {
  const initialState = useChatStore.getState();
  const request: ConfirmRequest = {
    requires_confirmation: true,
    token: "tok-1",
    impact_summary: "This will remove 2 courses.",
    staged_diff: { ops: [{ op: "remove", code: "CS 128", term: "Fall 2026" }] },
  };

  beforeEach(() => {
    useChatStore.setState(initialState, true);
    useChatStore.setState({ threadId: "thread-1" }); // skip ensureThread's network path
    mockedStreamSSE.mockReset();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("marks the card resolved only after send actually dispatches", async () => {
    mockedStreamSSE.mockResolvedValue(undefined);
    useChatStore.setState({
      entries: [{ kind: "confirm", id: "c1", request, resolved: null }],
    });

    await useChatStore.getState().resolveConfirm("c1", true);

    const entry = useChatStore.getState().entries.find((e) => e.id === "c1");
    expect(entry?.kind === "confirm" && entry.resolved).toBe("accepted");
    expect(mockedStreamSSE).toHaveBeenCalledTimes(1);
    const [, body] = mockedStreamSSE.mock.calls[0];
    expect(body).toEqual({ text: "Yes, apply it.", confirm: { token: "tok-1", accept: true } });
  });

  it("records a rejection distinctly from an acceptance", async () => {
    mockedStreamSSE.mockResolvedValue(undefined);
    useChatStore.setState({
      entries: [{ kind: "confirm", id: "c1", request, resolved: null }],
    });

    await useChatStore.getState().resolveConfirm("c1", false);

    const entry = useChatStore.getState().entries.find((e) => e.id === "c1");
    expect(entry?.kind === "confirm" && entry.resolved).toBe("rejected");
  });

  it("refuses while another turn is streaming, pushes a visible notice, and leaves the card open for retry", async () => {
    useChatStore.setState({
      streaming: true,
      entries: [{ kind: "confirm", id: "c1", request, resolved: null }],
    });

    await useChatStore.getState().resolveConfirm("c1", true);

    expect(mockedStreamSSE).not.toHaveBeenCalled();
    const state = useChatStore.getState();
    const confirmEntry = state.entries.find((e) => e.id === "c1");
    expect(confirmEntry?.kind === "confirm" && confirmEntry.resolved).toBeNull();
    expect(state.entries.some((e) => e.kind === "error")).toBe(true);
  });

  it("is a no-op on an already-resolved card — no duplicate send on a stray extra click", async () => {
    mockedStreamSSE.mockResolvedValue(undefined);
    useChatStore.setState({
      entries: [{ kind: "confirm", id: "c1", request, resolved: "accepted" }],
    });

    await useChatStore.getState().resolveConfirm("c1", true);

    expect(mockedStreamSSE).not.toHaveBeenCalled();
  });
});

// chat footer's cost figure — message_end carries only that turn's cost, accumulated onto the running total
describe("usage tracking", () => {
  const initialState = useChatStore.getState();

  beforeEach(() => {
    useChatStore.setState(initialState, true);
    useChatStore.setState({ threadId: "thread-1" }); // skip ensureThread's network path
    mockedStreamSSE.mockReset();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("accumulates tokens and cost across turns, rather than replacing them", async () => {
    mockedStreamSSE.mockImplementationOnce(async (_path, _body, _headers, onEvent) => {
      onEvent({ type: "message_end", data: { usage: { input_tokens: 100, output_tokens: 50, cost_millicents: 30 } } });
    });
    await useChatStore.getState().send("hi");
    expect(useChatStore.getState().usage).toEqual({ tokensIn: 100, tokensOut: 50, costMillicents: 30 });

    mockedStreamSSE.mockImplementationOnce(async (_path, _body, _headers, onEvent) => {
      onEvent({ type: "message_end", data: { usage: { input_tokens: 40, output_tokens: 10, cost_millicents: 5 } } });
    });
    await useChatStore.getState().send("again");
    expect(useChatStore.getState().usage).toEqual({ tokensIn: 140, tokensOut: 60, costMillicents: 35 });
  });

  it("seeds usage from the thread's own cumulative total on switch/resume, not zero", async () => {
    const detail: ThreadDetail = {
      id: "thread-1",
      title: "t",
      run_active: false,
      messages: [],
      events: [],
      usage: { tokens_in: 500, tokens_out: 200, cost_millicents: 75 },
    };
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(200, detail)));
    useChatStore.setState({ userId: "user-1" });

    await useChatStore.getState().switchThread("thread-1");

    expect(useChatStore.getState().usage).toEqual({ tokensIn: 500, tokensOut: 200, costMillicents: 75 });
  });

  it("resets to zero on ensureThread creating a brand-new thread, and on reset()", async () => {
    useChatStore.setState({ threadId: null, usage: { tokensIn: 10, tokensOut: 10, costMillicents: 10 } });
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(201, { id: "new-thread", title: "" })));

    await useChatStore.getState().ensureThread();
    expect(useChatStore.getState().usage).toEqual({ tokensIn: 0, tokensOut: 0, costMillicents: 0 });

    useChatStore.setState({ usage: { tokensIn: 10, tokensOut: 10, costMillicents: 10 } });
    useChatStore.getState().reset();
    expect(useChatStore.getState().usage).toEqual({ tokensIn: 0, tokensOut: 0, costMillicents: 0 });
  });
});
