// requirements sidebar: live get_degree_progress output (engine coverage, unmodeled notes, credit total)

import styled from "styled-components";

import type { ProgressPayload } from "../../api/types";
import { usePlanStore } from "../../state/planStore";

const MARKS = { met: "✓", incomplete: "•", unverified: "?" };

function verdict({ status, incomplete, unverified }: ProgressPayload["degree_status"]): string {
  if (status === "met") return "Every requirement is met by this plan.";
  if (status === "unverified") {
    return `Everything this app can check is met. Confirm ${unverified.length} more with an advisor (marked ?).`;
  }
  const gaps = incomplete.length > 0 ? `${incomplete.length} not met yet` : "More credits needed";
  return unverified.length > 0 ? `${gaps}, and ${unverified.length} this app can't confirm (marked ?).` : `${gaps}.`;
}

export default function RequirementsSidebar() {
  const { progress, progressStale } = usePlanStore();

  if (!progress) {
    return (
      <Container>
        <Title>Requirements</Title>
        <Hint>Set your major in chat to see live degree progress.</Hint>
      </Container>
    );
  }

  const pct = Math.min(100, Math.round((progress.total_credits / progress.required_credits) * 100));

  return (
    <Container data-cy="requirements-sidebar">
      <Title>Degree progress</Title>
      {progressStale && (
        <StaleBanner data-cy="progress-stale" role="status">
          Couldn't refresh — showing the last known progress.
        </StaleBanner>
      )}
      <CreditBar>
        <CreditFill style={{ width: `${pct}%` }} />
      </CreditBar>
      <CreditLabel>
        {progress.total_credits} / {progress.required_credits} credits planned or earned
      </CreditLabel>
      <Verdict data-cy="degree-verdict">{verdict(progress.degree_status)}</Verdict>
      <List tabIndex={0}>
        {progress.requirements.map((req) => (
          <Item key={req.key} title={[req.unmodeled_note, req.note].filter(Boolean).join(" ") || undefined}>
            <ItemHeader>
              <Status $status={req.status}>{MARKS[req.status]}</Status>
              <Label>{req.label}</Label>
            </ItemHeader>
            {req.status === "incomplete" && (
              <Remaining>
                needs {req.remaining.courses > 0 && `${req.remaining.courses} course(s)`}
                {req.remaining.courses > 0 && req.remaining.credits > 0 && ", "}
                {req.remaining.credits > 0 && `${req.remaining.credits} credit(s)`}
              </Remaining>
            )}
            {req.status === "unverified" && (
              <Remaining>
                {req.computed ? "courses planned, but one rule isn't checked" : "not checked"} — confirm with an advisor
              </Remaining>
            )}
          </Item>
        ))}
      </List>
    </Container>
  );
}

const Container = styled.div`
  display: flex;
  flex-direction: column;
  border: 1px solid rgba(221, 221, 221, 0.86);
  border-radius: 5px;
  background: #fff;
`;

const Title = styled.div`
  text-align: center;
  padding: 10px 0;
  font-size: 16px;
  font-weight: 600;
  border-bottom: 1px solid rgba(221, 221, 221, 0.86);
`;

const CreditBar = styled.div`
  margin: 12px 12px 4px;
  height: 8px;
  border-radius: 4px;
  background: #eee;
  overflow: hidden;
`;

const CreditFill = styled.div`
  height: 100%;
  background: #ff5f05;
  transition: width 400ms ease;
`;

const CreditLabel = styled.div`
  font-size: 12px;
  color: #666;
  text-align: center;
  padding-bottom: 8px;
`;

const Verdict = styled.div`
  font-size: 12px;
  color: #444;
  text-align: center;
  padding: 0 12px 8px;
`;

const List = styled.div`
  display: flex;
  flex-direction: column;
  padding: 5px 0 10px;
  gap: 7px;
  max-height: 46vh;
  overflow-y: auto;
`;

const Item = styled.div`
  padding: 0 12px;
`;

const ItemHeader = styled.div`
  display: flex;
  gap: 8px;
  align-items: baseline;
`;

const Status = styled.span<{ $status: "met" | "incomplete" | "unverified" }>`
  font-weight: 700;
  color: ${(p) => ({ met: "#2e9e5b", incomplete: "#e8a13c", unverified: "#999" })[p.$status]};
  width: 12px;
`;

const Label = styled.span`
  font-size: 13px;
`;

const Remaining = styled.div`
  font-size: 11px;
  color: #727272;
  margin-left: 20px;
`;

const Hint = styled.div`
  padding: 14px;
  font-size: 13px;
  color: #727272;
`;

const StaleBanner = styled.div`
  margin: 8px 12px 0;
  padding: 6px 8px;
  font-size: 11px;
  color: #9a5b00;
  background: #fdf3e3;
  border-radius: 4px;
`;
