// Chat transcript state + the SSE turn loop. Diff cards: one card per applied
// batch (= one PlanEvent) with one Undo. Confirm cards render Accept/Reject;
// the choice goes back as a normal message carrying the token.

import { create } from "zustand";

import { authHeaders, api } from "../api/client";
import { SSEError, streamSSE } from "../api/sse";
import type { ConfirmRequest, PlanPatch, SSEEvent, ThreadDetail } from "../api/types";
import { usePlanStore } from "./planStore";

// which thread a browser last had open, per user (a shared device must not resume the WRONG student's conversation)
const THREAD_KEY_PREFIX = "schedullini.chat.threadId.";
const threadStorageKey = (userId: string) => `${THREAD_KEY_PREFIX}${userId}`;

function saveThreadId(userId: string | null, threadId: string): void {
  if (!userId) return;
  try {
    localStorage.setItem(threadStorageKey(userId), threadId);
  } catch {
    /* storage full/blocked — persistence is best-effort */
  }
}

function clearThreadId(userId: string | null): void {
  if (!userId) return;
  try {
    localStorage.removeItem(threadStorageKey(userId));
  } catch {
    /* best-effort */
  }
}

// typed error codes (core/exceptions.py + runner.py stop/error events)
// mapped to student-facing text, not raw backend prose
const ERROR_MESSAGES: Record<string, string> = {
  provider_not_configured: "The advisor isn't configured on this server yet.",
  run_already_active: "Still working on your last message — one moment.",
  budget_exhausted: "Daily limit reached; resets at 00:00 UTC.",
  rate_limited: "The advisor is at capacity right now.",
  provider_error: "The advisor's model had a hiccup — try again.",
  internal_error: "Something went wrong on our end.",
  timeout: "That took too long and was stopped.",
};

// Codes worth a "try again" affordance rather than just an apology.
export const RETRYABLE_ERROR_CODES = new Set(["rate_limited", "provider_error"]);

export function friendlyMessage(code: string | undefined, fallback: string): string {
  return (code && ERROR_MESSAGES[code]) || fallback;
}

export interface ChatAttachment {
  name: string;
  kind: "pdf";
}

export type ChatEntry =
  | { kind: "user"; id: string; text: string; attachment?: ChatAttachment }
  | { kind: "assistant"; id: string; text: string; streaming: boolean }
  | { kind: "tool"; id: string; tool: string; done: boolean; isError: boolean }
  | { kind: "diff"; id: string; patch: PlanPatch; undone: boolean }
  | { kind: "confirm"; id: string; request: ConfirmRequest; resolved: "accepted" | "rejected" | null }
  | { kind: "error"; id: string; text: string; retry?: string };

// thread's cumulative usage for the chat footer — seeded from GET
// /api/chat/threads/<id>'s usage on resume/switch, then accumulated
// turn-by-turn from message_end (that event's usage is ONE turn's cost, not the thread total)
interface ThreadUsage {
  tokensIn: number;
  tokensOut: number;
  costMillicents: number;
}

const ZERO_USAGE: ThreadUsage = { tokensIn: 0, tokensOut: 0, costMillicents: 0 };

function threadUsageFrom(detail: ThreadDetail): ThreadUsage {
  return {
    tokensIn: detail.usage.tokens_in,
    tokensOut: detail.usage.tokens_out,
    costMillicents: detail.usage.cost_millicents,
  };
}

interface ChatStore {
  userId: string | null;
  threadId: string | null;
  threadTitle: string;
  entries: ChatEntry[];
  quickReplies: string[];
  streaming: boolean;
  abort: AbortController | null;
  resuming: boolean;
  usage: ThreadUsage;

  resumeThread: (userId: string) => Promise<void>;
  switchThread: (threadId: string) => Promise<void>;
  ensureThread: () => Promise<string>;
  // returns whether the turn was actually dispatched — false only if
  // refused (another turn streaming); true otherwise, even if it later
  // errors server-side. resolveConfirm uses this to decide whether the
  // card may show resolved.
  send: (
    text: string,
    confirm?: { token: string; accept: boolean },
    attachment?: ChatAttachment,
  ) => Promise<boolean>;
  stop: () => void;
  resolveConfirm: (id: string, accept: boolean) => Promise<void>;
  markDiffUndone: (eventId: number) => void;
  pushError: (text: string) => void;
  reset: () => void;
}

let nextId = 0;
const eid = () => `e${++nextId}`;

// rebuilds the linear transcript (text + diff cards in place) from a
// resumed thread — a diff card renders right after its assistant turn;
// this doesn't preserve exact tool-chip/text-delta ordering
function entriesFromThreadDetail(detail: ThreadDetail): ChatEntry[] {
  const eventsByTurn = new Map<string, ThreadDetail["events"]>();
  for (const e of detail.events) {
    const list = eventsByTurn.get(e.turn_id) ?? [];
    list.push(e);
    eventsByTurn.set(e.turn_id, list);
  }
  const entries: ChatEntry[] = [];
  const seenTurns = new Set<string>();
  for (const m of detail.messages) {
    entries.push(
      m.role === "user"
        ? { kind: "user", id: eid(), text: m.text }
        : { kind: "assistant", id: eid(), text: m.text, streaming: false },
    );
    if (m.role === "assistant" && m.turn_id && !seenTurns.has(m.turn_id)) {
      seenTurns.add(m.turn_id);
      for (const e of eventsByTurn.get(m.turn_id) ?? []) {
        entries.push({
          kind: "diff",
          id: eid(),
          patch: { plan_version: e.plan_version, ops: e.ops, violations: [], event_id: e.event_id, actor: "agent" },
          undone: e.undone,
        });
      }
    }
  }
  return entries;
}

export const useChatStore = create<ChatStore>((set, get) => ({
  userId: null,
  threadId: null,
  threadTitle: "",
  entries: [],
  quickReplies: [],
  streaming: false,
  abort: null,
  resuming: false,
  usage: ZERO_USAGE,

  resumeThread: async (userId: string) => {
    set({ userId });
    let saved: string | null = null;
    try {
      saved = localStorage.getItem(threadStorageKey(userId));
    } catch {
      /* storage blocked — just start fresh */
    }
    if (!saved) return;
    set({ resuming: true });
    try {
      const detail = await api.get<ThreadDetail>(`/api/chat/threads/${saved}`);
      set({
        threadId: saved,
        threadTitle: detail.title,
        entries: entriesFromThreadDetail(detail),
        usage: threadUsageFrom(detail),
      });
    } catch {
      // The saved thread is gone (deleted, wrong account) — drop the stale
      // reference rather than failing every load from here on.
      clearThreadId(userId);
    } finally {
      set({ resuming: false });
    }
  },

  switchThread: async (threadId: string) => {
    set({ resuming: true });
    try {
      const detail = await api.get<ThreadDetail>(`/api/chat/threads/${threadId}`);
      saveThreadId(get().userId, threadId);
      set({
        threadId,
        threadTitle: detail.title,
        entries: entriesFromThreadDetail(detail),
        quickReplies: [],
        usage: threadUsageFrom(detail),
      });
    } finally {
      set({ resuming: false });
    }
  },

  ensureThread: async () => {
    const existing = get().threadId;
    if (existing) return existing;
    const created = await api.post<{ id: string }>("/api/chat/threads");
    saveThreadId(get().userId, created.id);
    set({ threadId: created.id, usage: ZERO_USAGE });
    return created.id;
  },

  send: async (
    text: string,
    confirm?: { token: string; accept: boolean },
    attachment?: ChatAttachment,
  ) => {
    if (get().streaming) return false;
    const threadId = await get().ensureThread();
    const abort = new AbortController();

    const userEntry: ChatEntry = { kind: "user", id: eid(), text, attachment };
    const assistantId = eid();
    set({
      entries: [
        ...get().entries,
        userEntry,
        { kind: "assistant", id: assistantId, text: "", streaming: true },
      ],
      streaming: true,
      quickReplies: [],
      abort,
    });

    const patch = (updater: (entries: ChatEntry[]) => ChatEntry[]) =>
      set({ entries: updater(get().entries) });

    const onEvent = (event: SSEEvent) => handleEvent(event, assistantId, text, patch, set);

    try {
      await streamSSE(
        `/api/chat/threads/${threadId}/messages`,
        confirm ? { text, confirm } : { text },
        await authHeaders(),
        onEvent,
        abort.signal,
      );
    } catch (e) {
      if ((e as Error).name !== "AbortError") {
        const code = e instanceof SSEError ? e.code : undefined;
        patch((entries) => [
          ...entries,
          {
            kind: "error",
            id: eid(),
            text: friendlyMessage(code, (e as Error).message),
            retry: code && RETRYABLE_ERROR_CODES.has(code) ? text : undefined,
          },
        ]);
      }
      // Dropped stream cancels the rest of the turn; applied mutations are
      // already persisted server-side — reconcile the board.
      void usePlanStore.getState().fetchPlan();
    } finally {
      patch((entries) =>
        entries.map((entry) =>
          entry.id === assistantId && entry.kind === "assistant"
            ? { ...entry, streaming: false }
            : entry,
        ),
      );
      set({ streaming: false, abort: null });
    }
    return true;
  },

  stop: () => {
    get().abort?.abort();
  },

  resolveConfirm: async (id: string, accept: boolean) => {
    const entry = get().entries.find((e) => e.id === id);
    if (entry?.kind !== "confirm" || entry.resolved) return;

    const dispatched = await get().send(accept ? "Yes, apply it." : "No, don't apply that.", {
      token: entry.request.token,
      accept,
    });

    if (!dispatched) {
      // Refused: another turn is still streaming, so nothing was sent — the
      // card stays actionable (unresolved) for a retry once it's done.
      get().pushError("Still working on your last message — try again in a moment.");
      return;
    }
    set({
      entries: get().entries.map((e) =>
        e.id === id && e.kind === "confirm" ? { ...e, resolved: accept ? "accepted" : "rejected" } : e,
      ),
    });
  },

  markDiffUndone: (eventId: number) => {
    set({
      entries: get().entries.map((entry) =>
        entry.kind === "diff" && entry.patch.event_id === eventId
          ? { ...entry, undone: true }
          : entry,
      ),
    });
  },

  pushError: (text: string) => {
    set({ entries: [...get().entries, { kind: "error", id: eid(), text }] });
  },

  reset: () => {
    clearThreadId(get().userId);
    set({ threadId: null, threadTitle: "", entries: [], quickReplies: [], streaming: false, usage: ZERO_USAGE });
    // a fresh conversation shouldn't leave a card pulsing from the previous conversation's highlight
    usePlanStore.getState().clearHighlights();
  },
}));

function handleEvent(
  event: SSEEvent,
  assistantId: string,
  userText: string,
  patch: (updater: (entries: ChatEntry[]) => ChatEntry[]) => void,
  set: (partial: Partial<ChatStore> | ((state: ChatStore) => Partial<ChatStore>)) => void,
): void {
  const planStore = usePlanStore.getState();
  switch (event.type) {
    case "text_delta": {
      const delta = (event.data.text as string) ?? "";
      patch((entries) =>
        entries.map((entry) =>
          entry.id === assistantId && entry.kind === "assistant"
            ? { ...entry, text: entry.text + delta }
            : entry,
        ),
      );
      break;
    }
    case "tool_start": {
      patch((entries) => [
        ...entries,
        { kind: "tool", id: eid(), tool: (event.data.tool as string) ?? "tool", done: false, isError: false },
      ]);
      break;
    }
    case "tool_result": {
      patch((entries) => {
        const idx = [...entries].reverse().findIndex((e) => e.kind === "tool" && !e.done);
        if (idx === -1) return entries;
        const realIdx = entries.length - 1 - idx;
        return entries.map((entry, i) =>
          i === realIdx && entry.kind === "tool"
            ? { ...entry, done: true, isError: Boolean(event.data.is_error) }
            : entry,
        );
      });
      break;
    }
    case "plan_patch": {
      const planPatch = event.data as unknown as PlanPatch;
      planStore.onPlanPatch(planPatch);
      patch((entries) => [...entries, { kind: "diff", id: eid(), patch: planPatch, undone: false }]);
      break;
    }
    case "confirm_request": {
      const request = event.data as unknown as ConfirmRequest;
      patch((entries) => [...entries, { kind: "confirm", id: eid(), request, resolved: null }]);
      break;
    }
    case "suggestions": {
      if (event.data.kind === "quick_replies") {
        set({ quickReplies: (event.data.options as string[]) ?? [] });
      }
      break;
    }
    case "highlight": {
      planStore.addHighlight(event.data as never);
      break;
    }
    case "error": {
      const code = event.data.error as string | undefined;
      patch((entries) => [
        ...entries,
        {
          kind: "error",
          id: eid(),
          text: friendlyMessage(code, (event.data.message as string) ?? "The advisor hit an error."),
          retry: code && RETRYABLE_ERROR_CODES.has(code) ? userText : undefined,
        },
      ]);
      break;
    }
    case "message_start":
      break;
    case "message_end": {
      // this turn's cost/tokens added onto the running total — not the
      // thread's cumulative usage (that comes from GET /api/chat/threads/<id> only)
      const turnUsage = event.data.usage as
        | { input_tokens: number; output_tokens: number; cost_millicents: number }
        | undefined;
      if (turnUsage) {
        set((state) => ({
          usage: {
            tokensIn: state.usage.tokensIn + turnUsage.input_tokens,
            tokensOut: state.usage.tokensOut + turnUsage.output_tokens,
            costMillicents: state.usage.costMillicents + turnUsage.cost_millicents,
          },
        }));
      }
      break;
    }
  }
}
