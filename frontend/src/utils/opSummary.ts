// shared one-line summary of a PlanOp, used by both the diff card (applied)
// and the confirm card's staged list (not yet applied), so the two don't drift
import type { PlanOp } from "../api/types";

export function summarizeOp(op: PlanOp): string {
  switch (op.op) {
    case "clear_term":
      return `cleared ${op.term}`;
    case "move":
      return `${op.code}: ${op.from_term} → ${op.to_term}`;
    case "reorder":
      return `reordered ${op.term} (${(op.codes ?? []).join(", ")})`;
    case "add":
    case "remove":
    default:
      return `${op.op} ${op.code} (${op.term})`;
  }
}
