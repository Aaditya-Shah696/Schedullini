// requirements sidebar: live get_degree_progress output (engine coverage, unmodeled notes, credit total)

import styled from "styled-components";

import { usePlanStore } from "../../state/planStore";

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
      <List tabIndex={0}>
        {progress.requirements.map((req) => (
          <Item key={req.key} title={req.unmodeled_note || undefined}>
            <ItemHeader>
              <Status $complete={req.complete} $computed={req.computed}>
                {req.computed ? (req.complete ? "✓" : "•") : "?"}
              </Status>
              <Label>{req.label}</Label>
            </ItemHeader>
            {req.computed && !req.complete && (
              <Remaining>
                needs {req.remaining.courses > 0 && `${req.remaining.courses} course(s)`}
                {req.remaining.courses > 0 && req.remaining.credits > 0 && ", "}
                {req.remaining.credits > 0 && `${req.remaining.credits} credit(s)`}
              </Remaining>
            )}
            {!req.computed && <Remaining>advisory — ask the advisor</Remaining>}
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

const Status = styled.span<{ $complete: boolean; $computed: boolean }>`
  font-weight: 700;
  color: ${(p) => (!p.$computed ? "#999" : p.$complete ? "#2e9e5b" : "#e8a13c")};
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
