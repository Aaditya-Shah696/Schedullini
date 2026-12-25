// Shared API contract types — mirror backend core/ops.py, core/sse.py,
// planning/services.plan_payload and /api/plan/progress.

export type OpKind = "add" | "remove" | "move" | "clear_term" | "reorder" | "edit_credits";

// Discriminated union on `op`, matching core/ops.py's PlanOp field-for-field
// (add/remove: code+term; move: code+from_term+to_term; clear_term: term;
// reorder: term+codes; edit_credits: code+term+credits).

// title/credits/geneds: server-added enrichment (enrich_diff_cards); present
// only on ops received back, never on ones a client sends.
interface EnrichedFields {
  title?: string;
  credits?: number | null;
  geneds?: string[];
}

export type PlanOp =
  | ({ op: "add"; code: string; term: string } & EnrichedFields)
  | { op: "remove"; code: string; term: string }
  | ({ op: "move"; code: string; from_term: string; to_term: string } & EnrichedFields)
  | { op: "clear_term"; term: string }
  | { op: "reorder"; term: string; codes: string[] }
  | { op: "edit_credits"; code: string; term: string; credits?: number | null };

export interface Violation {
  type: string;
  severity: "hard" | "soft";
  subject: string;
  detail: string;
}

export interface CourseCardData {
  code: string;
  title: string;
  credits: number | null;
  geneds: string[];
}

export interface TermData {
  term: string;
  locked: boolean;
  cards: CourseCardData[];
  credits: number;
}

export interface PlanPayload {
  plan_id: number;
  plan_version: number;
  terms: TermData[];
  transfer: CourseCardData[];
  locked_terms: string[];
  latest_undoable_event_id: number | null;
}

export interface RequirementProgress {
  key: string;
  label: string;
  kind: string;
  computed: boolean;
  needed: { courses: number; credits: number };
  satisfied_by: string[];
  remaining: { courses: number; credits: number };
  remaining_courses: {
    code: string;
    alts: string[];
    title: string | null;
    credits: number | null;
    prereqs_met: boolean | null;
    typically_offered: Record<string, boolean>;
  }[];
  candidate_count: number;
  complete: boolean;
  /** "unverified": the app can't confirm it, even if the countable part is done. */
  status: "met" | "incomplete" | "unverified";
  unmodeled_note: string;
  note: string;
}

export interface ProgressPayload {
  plan_version: number;
  degree_status: { status: "met" | "incomplete" | "unverified"; incomplete: string[]; unverified: string[] };
  total_credits: number;
  required_credits: number;
  requirements: RequirementProgress[];
  violations: Violation[];
  catalog_year_note?: string;
}

export interface CourseDetail extends CourseCardData {
  description: string;
  prereqs: string[][];
  prereq_text: string;
  coreqs: string[][];
  avg_gpa: number | null;
  typically_offered: Record<string, boolean>;
}

// --- SSE events (core/sse.py) ------------------------------------------------

export type SSEEventType =
  | "message_start"
  | "text_delta"
  | "tool_start"
  | "tool_result"
  | "plan_patch"
  | "confirm_request"
  | "suggestions"
  | "highlight"
  | "message_end"
  | "error";

export interface SSEEvent {
  type: SSEEventType;
  data: Record<string, unknown>;
}

export interface PlanPatch {
  plan_version: number;
  ops: PlanOp[];
  violations: Violation[];
  event_id: number;
  actor: string;
}

export interface ConfirmRequest {
  requires_confirmation: boolean;
  token: string;
  impact_summary: string;
  staged_diff: Record<string, unknown>;
}

export interface Highlight {
  codes: string[];
  style: "info" | "warn" | "success";
  note: string;
}

// --- chat threads ---------------------------------------------------------

export interface ThreadSummary {
  id: string;
  title: string;
  updated_at: string;
}

export interface ThreadMessage {
  role: "user" | "assistant";
  text: string;
  turn_id: string;
}

export interface ThreadEvent {
  turn_id: string;
  event_id: number;
  ops: PlanOp[];
  plan_version: number;
  undone: boolean;
  progress_delta: { newly_satisfied: string[]; newly_unverified: string[]; newly_unsatisfied: string[] };
}

export interface ThreadDetail {
  id: string;
  title: string;
  run_active: boolean;
  messages: ThreadMessage[];
  events: ThreadEvent[];
  usage: { tokens_in: number; tokens_out: number; cost_millicents: number };
}

/** POST /api/plan/what-if (planning/what_if.py). */
export interface WhatIfCourse {
  code: string;
  title: string;
  credits: number;
}

export interface WhatIfTerm {
  term: string;
  credits: number;
  courses: WhatIfCourse[];
}

export interface WhatIfPayload {
  baseline: {
    generated: boolean; // the board was empty, so the whole plan was made up
    added: string[]; // courses the board still needed
    finish: string;
    terms: WhatIfTerm[];
    problems: string[];
  };
  options: {
    planned: (WhatIfCourse & { term: string })[];
    taken: (WhatIfCourse & { term: string })[];
    away: string[];
    max_credits: number;
  };
  not_checked: string[];
  scenario:
    | null
    | { possible: false }
    | {
        possible: true;
        finish: string;
        extra_terms: number;
        terms: WhatIfTerm[];
        moved: (WhatIfCourse & { from: string; to: string })[];
        failed: (WhatIfCourse & { from: string; term: string; retake: string }) | null;
      };
}

/** GET and POST /api/me. */
export interface Me {
  user_id: string;
  major: string | null;
  start_term: string | null;
  grad_term: string | null;
  max_credits: number;
  completed: { code: string; term: string }[]; // term "" is transfer or AP credit
  chat_available: boolean;
}

export interface TranscriptUpload {
  id: string;
  status: string;
  draft: {
    terms: Record<string, string[]>;
    unknown_codes: string[];
    warnings: string[];
  };
}
