// Runtime validation for every SSE frame at the wire boundary — malformed
// frames are logged and dropped rather than passed through.
import { z } from "zod";

const planOpSchema = z.discriminatedUnion("op", [
  z.object({
    op: z.literal("add"),
    code: z.string(),
    term: z.string(),
    title: z.string().optional(),
    credits: z.number().nullable().optional(),
    geneds: z.array(z.string()).optional(),
  }),
  z.object({ op: z.literal("remove"), code: z.string(), term: z.string() }),
  z.object({
    op: z.literal("move"),
    code: z.string(),
    from_term: z.string(),
    to_term: z.string(),
    title: z.string().optional(),
    credits: z.number().nullable().optional(),
    geneds: z.array(z.string()).optional(),
  }),
  z.object({ op: z.literal("clear_term"), term: z.string() }),
  z.object({ op: z.literal("reorder"), term: z.string(), codes: z.array(z.string()) }),
]);

const violationSchema = z.object({
  type: z.string(),
  severity: z.enum(["hard", "soft"]),
  subject: z.string(),
  detail: z.string(),
});

const planPatchDataSchema = z.object({
  plan_version: z.number(),
  ops: z.array(planOpSchema),
  violations: z.array(violationSchema),
  event_id: z.number(),
  actor: z.string(),
});

// Wire shape is SchedulliniError.to_dict() (core/exceptions.py); only the
// fields ChatPane/StagedDiff actually read are required, rest passthrough.
const confirmRequestDataSchema = z
  .object({
    token: z.string(),
    impact_summary: z.string(),
    staged_diff: z.record(z.string(), z.unknown()),
  })
  .passthrough();

const highlightDataSchema = z.object({
  codes: z.array(z.string()),
  style: z.enum(["info", "warn", "success"]),
  note: z.string(),
});

const usageDataSchema = z.object({
  input_tokens: z.number(),
  output_tokens: z.number(),
  cache_read_input_tokens: z.number(),
  cache_creation_input_tokens: z.number(),
  cost_millicents: z.number(),
});

export const sseEventSchema = z.discriminatedUnion("type", [
  z.object({ type: z.literal("message_start"), data: z.object({ turn_id: z.string() }).passthrough() }),
  z.object({ type: z.literal("text_delta"), data: z.object({ text: z.string() }) }),
  z.object({ type: z.literal("tool_start"), data: z.object({ tool: z.string() }).passthrough() }),
  z.object({
    type: z.literal("tool_result"),
    data: z.object({ is_error: z.boolean() }).passthrough(),
  }),
  z.object({ type: z.literal("plan_patch"), data: planPatchDataSchema }),
  z.object({ type: z.literal("confirm_request"), data: confirmRequestDataSchema }),
  z.object({
    type: z.literal("suggestions"),
    data: z.object({ kind: z.string(), options: z.array(z.string()) }).passthrough(),
  }),
  z.object({ type: z.literal("highlight"), data: highlightDataSchema }),
  z.object({
    type: z.literal("message_end"),
    data: z
      .object({ turn_id: z.string(), stop_reason: z.string(), iterations: z.number(), usage: usageDataSchema })
      .passthrough(),
  }),
  z.object({ type: z.literal("error"), data: z.object({}).passthrough() }),
]);

export type ValidatedSSEEvent = z.infer<typeof sseEventSchema>;
