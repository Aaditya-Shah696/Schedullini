// Board state: a projection of server plan state (localStorage demoted to an
// offline cache for instant paint). plan_patch frames apply optimistically
// with a version guard — on a version gap, refetch GET /api/plan.

import { create } from "zustand";

import { api } from "../api/client";
import { demoSession } from "../auth/demo";
import type {
  CourseDetail,
  Highlight,
  PlanOp,
  PlanPatch,
  PlanPayload,
  ProgressPayload,
  Violation,
} from "../api/types";

const CACHE_KEY = "schedullini.plan.cache.v2";

export interface EditResult {
  applied: boolean;
  plan_version: number;
  violations: Violation[];
  event_id?: number;
}

export interface GenerateResult {
  applied: boolean;
  plan_version: number;
  violations: Violation[];
  notes: string[];
  unplaced: string[];
}

interface PlanStore {
  plan: PlanPayload | null;
  progress: ProgressPayload | null;
  // true when the last fetchProgress failed and the sidebar shows stale data, not silently a fresh read
  progressStale: boolean;
  violations: Violation[];
  highlights: Highlight[];
  loading: boolean;
  error: string | null;

  fetchPlan: () => Promise<void>;
  fetchProgress: () => Promise<void>;
  applyEdits: (ops: PlanOp[]) => Promise<EditResult>;
  undo: (eventId?: number) => Promise<void>;
  /** Fill the board with the solver, no chat. A filled board throws a 428 whose body has the confirm token. */
  generate: (confirmToken?: string) => Promise<GenerateResult>;
  /** Forget the current student, including the offline cache. */
  reset: () => void;
  onPlanPatch: (patch: PlanPatch) => void;
  addHighlight: (highlight: Highlight) => void;
  clearHighlights: () => void;
  backfillMissingCardData: (ops: PlanOp[]) => Promise<void>;
}

export const usePlanStore = create<PlanStore>((set, get) => ({
  plan: loadCache(),
  progress: null,
  progressStale: false,
  violations: [],
  highlights: [],
  loading: false,
  error: null,

  fetchPlan: async () => {
    set({ loading: true, error: null });
    try {
      const plan = await api.get<PlanPayload>("/api/plan");
      saveCache(plan);
      set({ plan, loading: false });
    } catch (e) {
      set({ error: (e as Error).message, loading: false });
    }
  },

  fetchProgress: async () => {
    try {
      const progress = await api.get<ProgressPayload>("/api/plan/progress");
      set({ progress, progressStale: false, violations: progress.violations });
    } catch {
      // keep rendering the last-known progress rather than blanking, but flag it as stale
      set({ progressStale: true });
    }
  },

  applyEdits: async (ops: PlanOp[]) => {
    const version = get().plan?.plan_version;
    const result = await api.post<EditResult>("/api/plan/edits", {
      ops,
      plan_version: version,
    });
    // Deterministic response < 100ms: reconcile from the server for exactness.
    await get().fetchPlan();
    void get().fetchProgress();
    return result;
  },

  undo: async (eventId?: number) => {
    // event-targeted: passing the specific card's event_id lets the backend
    // reject (409, not_latest) a stale click instead of silently undoing a
    // different, newer batch
    const version = get().plan?.plan_version;
    await api.post("/api/plan/undo", { plan_version: version, event_id: eventId });
    await get().fetchPlan();
    void get().fetchProgress();
  },

  generate: async (confirmToken?: string) => {
    const result = await api.post<GenerateResult>("/api/plan/generate", {
      plan_version: get().plan?.plan_version,
      confirm_token: confirmToken,
    });
    await get().fetchPlan();
    void get().fetchProgress();
    return result;
  },

  reset: () => {
    try {
      localStorage.removeItem(CACHE_KEY);
    } catch {
      /* storage blocked */
    }
    set({ plan: null, progress: null, progressStale: false, violations: [], highlights: [], error: null });
  },

  onPlanPatch: (patch: PlanPatch) => {
    const current = get().plan;
    if (!current || patch.plan_version !== current.plan_version + 1) {
      // Version gap (concurrent actor / missed frame): refetch, don't guess.
      void get().fetchPlan();
      void get().fetchProgress();
      return;
    }
    set({
      // advances latest_undoable_event_id to this batch's event_id —
      // otherwise a second diff card in the same session never disables
      // the first one's Undo button
      plan: {
        ...applyOpsLocally(current, patch.ops),
        plan_version: patch.plan_version,
        latest_undoable_event_id: patch.event_id,
      },
      violations: patch.violations,
    });
    void get().fetchProgress();
    // usually a no-op since ops carry title/credits/geneds already; only
    // fires a lookup for an op that arrived without them (older event,
    // different write path), instead of leaving a stub card
    void get().backfillMissingCardData(patch.ops);
  },

  backfillMissingCardData: async (ops: PlanOp[]) => {
    // type-guard predicate, not a plain boolean filter — a plain filter
    // wouldn't narrow the union, so `op.code` below wouldn't compile
    // (clear_term/reorder have no `code`)
    type EnrichableOp = Extract<PlanOp, { op: "add" | "move" }>;
    const needsLookup = ops.filter(
      (op): op is EnrichableOp => (op.op === "add" || op.op === "move") && Boolean(op.code) && op.title === undefined,
    );
    for (const op of needsLookup) {
      try {
        const detail = await api.get<CourseDetail>(`/api/catalog/courses/${encodeURIComponent(op.code)}`);
        set((state) => {
          if (!state.plan) return state;
          const terms = state.plan.terms.map((t) => ({
            ...t,
            cards: t.cards.map((c) =>
              c.code === op.code && c.title === c.code
                ? { ...c, title: detail.title, credits: detail.credits, geneds: detail.geneds }
                : c,
            ),
          }));
          return { plan: { ...state.plan, terms } };
        });
      } catch {
        /* best effort — the card stays a {title: code} stub, still usable */
      }
    }
  },

  addHighlight: (highlight: Highlight) => {
    set({ highlights: [...get().highlights, highlight] });
    window.setTimeout(() => {
      set({ highlights: get().highlights.filter((h) => h !== highlight) });
    }, 12000);
  },

  clearHighlights: () => set({ highlights: [] }),
}));

// Never show one student's cached board to another.
demoSession.subscribe(() => usePlanStore.getState().reset());

// Pure reducer — unit-tested; keep free of store references.
export function applyOpsLocally(plan: PlanPayload, ops: PlanOp[]): PlanPayload {
  const terms = plan.terms.map((t) => ({ ...t, cards: [...t.cards] }));

  const findTerm = (name: string) => terms.find((t) => t.term === name);
  const takeCard = (code: string, termName: string) => {
    const term = findTerm(termName);
    if (!term) return null;
    const idx = term.cards.findIndex((c) => c.code === code);
    if (idx === -1) return null;
    const [card] = term.cards.splice(idx, 1);
    term.credits -= card.credits ?? 0;
    return card;
  };
  const putCard = (card: { code: string; title: string; credits: number | null; geneds: string[] }, termName: string) => {
    let term = findTerm(termName);
    if (!term) {
      term = { term: termName, locked: false, cards: [], credits: 0 };
      terms.push(term);
      terms.sort((a, b) => termKey(a.term) - termKey(b.term));
    }
    term.cards.push(card);
    term.credits += card.credits ?? 0;
  };

  for (const op of ops) {
    if (op.op === "add" && op.code && op.term) {
      // falls back to a {title: code} stub only when title/credits/geneds
      // are genuinely absent (backfillMissingCardData then fetches the real card)
      putCard(
        { code: op.code, title: op.title ?? op.code, credits: op.credits ?? null, geneds: op.geneds ?? [] },
        op.term,
      );
    } else if (op.op === "remove" && op.code && op.term) {
      takeCard(op.code, op.term);
    } else if (op.op === "move" && op.code && op.from_term && op.to_term) {
      const existing = takeCard(op.code, op.from_term);
      const card = existing ?? {
        code: op.code,
        title: op.title ?? op.code,
        credits: op.credits ?? null,
        geneds: op.geneds ?? [],
      };
      putCard(card, op.to_term);
    } else if (op.op === "clear_term" && op.term) {
      const term = findTerm(op.term);
      if (term) {
        term.cards = [];
        term.credits = 0;
      }
    } else if (op.op === "reorder" && op.term && op.codes) {
      const term = findTerm(op.term);
      if (term) {
        const byCode = new Map(term.cards.map((c) => [c.code, c]));
        term.cards = op.codes.map((code) => byCode.get(code)).filter((c): c is (typeof term.cards)[number] => !!c);
      }
    } else if (op.op === "edit_credits" && op.code && op.term) {
      const term = findTerm(op.term);
      const card = term?.cards.find((c) => c.code === op.code);
      if (term && card) {
        term.credits += (op.credits ?? 0) - (card.credits ?? 0);
        card.credits = op.credits ?? null;
      }
    }
  }
  return { ...plan, terms };
}

export function termKey(term: string): number {
  const [season, year] = term.split(" ");
  const seasonIdx = { Spring: 0, Summer: 1, Fall: 2 }[season as "Spring" | "Summer" | "Fall"] ?? 0;
  return parseInt(year, 10) * 4 + seasonIdx;
}

function loadCache(): PlanPayload | null {
  try {
    const raw = localStorage.getItem(CACHE_KEY);
    return raw ? (JSON.parse(raw) as PlanPayload) : null;
  } catch {
    return null;
  }
}

function saveCache(plan: PlanPayload): void {
  try {
    localStorage.setItem(CACHE_KEY, JSON.stringify(plan));
  } catch {
    /* storage full/blocked — cache is best-effort */
  }
}
