// Renders the staged_diff payload attached by the confirm-gated tools
// (planning/services.py's issue_token calls; agentchat/tools.py's
// confirm_transcript) so Accept/Reject shows the real list, not just prose.
import styled from "styled-components";

import type { PlanOp } from "../../api/types";
import { summarizeOp } from "../../utils/opSummary";

export default function StagedDiff({
  stagedDiff,
  unknownCodes,
}: {
  stagedDiff: Record<string, unknown>;
  // only meaningful for the transcript_confirm shape: codes the catalog
  // doesn't recognize (get_transcript_draft's `unknown_codes`)
  unknownCodes?: Set<string>;
}) {
  if (Array.isArray(stagedDiff.ops)) {
    const ops = stagedDiff.ops as PlanOp[];
    return (
      <List data-cy="staged-diff-ops">
        {ops.map((op, i) => (
          <li key={i}>{summarizeOp(op)}</li>
        ))}
      </List>
    );
  }

  if (Array.isArray(stagedDiff.replaces_terms)) {
    const terms = stagedDiff.replaces_terms as string[];
    return terms.length > 0 ? (
      <List data-cy="staged-diff-terms">
        {terms.map((term) => (
          <li key={term}>{term}</li>
        ))}
      </List>
    ) : (
      <Empty>No unlocked terms to replace.</Empty>
    );
  }

  if (stagedDiff.courses && typeof stagedDiff.courses === "object") {
    const courses = stagedDiff.courses as Record<string, string[]>;
    const termNames = Object.keys(courses).filter((t) => t !== "");
    const transferCodes = courses[""] ?? [];
    return (
      <CourseGroups data-cy="staged-diff-courses">
        {termNames.map((term) => (
          <CourseGroup key={term}>
            <TermName>{term}</TermName>
            <CodeList codes={courses[term]} unknownCodes={unknownCodes} />
          </CourseGroup>
        ))}
        {transferCodes.length > 0 && (
          <CourseGroup>
            <TermName>Transfer credit</TermName>
            <CodeList codes={transferCodes} unknownCodes={unknownCodes} />
          </CourseGroup>
        )}
      </CourseGroups>
    );
  }

  // unknown shape: impact_summary above still describes it in prose
  return null;
}

function CodeList({ codes, unknownCodes }: { codes: string[]; unknownCodes?: Set<string> }) {
  return (
    <Codes>
      {codes.map((code) => (
        <CodeChip key={code} $unknown={unknownCodes?.has(code) ?? false}>
          {code}
        </CodeChip>
      ))}
    </Codes>
  );
}

const List = styled.ul`
  margin: 6px 0 0 18px;
  padding: 0;
  font-size: 13px;
`;

const Empty = styled.p`
  margin: 6px 0 0;
  font-size: 13px;
  color: #727272;
  font-style: italic;
`;

const CourseGroups = styled.div`
  margin-top: 6px;
  display: flex;
  flex-direction: column;
  gap: 6px;
`;

const CourseGroup = styled.div``;

const TermName = styled.div`
  font-size: 12px;
  font-weight: 600;
  color: #555;
  margin-bottom: 2px;
`;

const Codes = styled.div`
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
`;

const CodeChip = styled.span<{ $unknown: boolean }>`
  font-size: 12px;
  border-radius: 4px;
  padding: 2px 6px;
  background: ${(p) => (p.$unknown ? "#fdeaea" : "#eef2f7")};
  color: ${(p) => (p.$unknown ? "#b32222" : "#444")};
  font-weight: ${(p) => (p.$unknown ? 600 : 400)};
`;
