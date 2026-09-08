// credit chip: red outside the 12-18 credit band, blue when the term is locked

import { useDroppable } from "@dnd-kit/core";
import { GoPlus } from "react-icons/go";
import styled from "styled-components";

import type { Highlight, TermData, Violation } from "../../api/types";
import CourseCard from "./CourseCard";

interface Props {
  data: TermData;
  violations: Violation[];
  highlights: Highlight[];
  showReqs: boolean;
  onAddCourse: (term: string) => void;
  onRemove: (code: string, term: string) => void;
  onView: (code: string) => void;
}

export default function TermColumn({
  data,
  violations,
  highlights,
  showReqs,
  onAddCourse,
  onRemove,
  onView,
}: Props) {
  const { setNodeRef, isOver } = useDroppable({ id: data.term, disabled: data.locked });

  const badCredits = (data.credits < 12 || data.credits > 18) && data.cards.length > 0;
  const termViolations = violations.filter((v) => v.subject === data.term);

  return (
    <Container style={{ outline: isOver && !data.locked ? "2px solid #1b6bd8" : "none" }} data-cy="term-column" data-term={data.term}>
      <TopBar>
        <TitleGroup>
          <SemesterTitle>{data.term.toUpperCase()}</SemesterTitle>
          <TotalCredits
            title={termViolations.map((v) => v.detail).join("\n") || undefined}
            style={{
              // full opacity: 0.85-alpha blue only hit 3.89:1 contrast against white text (WCAG AA needs 4.5:1)
              backgroundColor: data.locked
                ? "rgba(27, 107, 216, 1)"
                : badCredits
                  ? "rgba(216, 27, 27, 1)"
                  : "rgba(27, 107, 216, 1)",
            }}
            data-cy="term-credits"
          >
            {data.cards.length === 0 ? "-" : `${data.credits} credits`}
          </TotalCredits>
          {data.locked && <LockedTag>completed</LockedTag>}
        </TitleGroup>
        {!data.locked && (
          <AddCourseBtn
            onClick={() => onAddCourse(data.term)}
            data-cy="add-course"
            aria-label={`Add a course to ${data.term}`}
          >
            <GoPlus size={20} />
          </AddCourseBtn>
        )}
      </TopBar>
      <ListContainer ref={setNodeRef}>
        {data.cards.map((card) => (
          <CourseCard
            key={card.code}
            data={card}
            term={data.term}
            locked={data.locked}
            violations={violations.filter((v) => v.subject === card.code)}
            highlight={highlights.find((h) => h.codes.includes(card.code)) ?? null}
            showReqs={showReqs}
            onRemove={onRemove}
            onView={onView}
          />
        ))}
      </ListContainer>
    </Container>
  );
}

const AddCourseBtn = styled.button`
  padding: 5px;
  margin: 0;
  border: none;
  background-color: transparent;
  border-radius: 5px;
  transition: all 300ms;
  display: grid;
  place-items: center;
  cursor: pointer;

  &:hover {
    background-color: #dfdfdf;
  }

  &:focus-visible {
    outline: 2px solid #1b6bd8;
    outline-offset: 1px;
  }
`;

const TitleGroup = styled.div`
  display: flex;
  gap: 14px;
  align-items: center;
`;

const TopBar = styled.div`
  display: flex;
  justify-content: space-between;
  align-items: center;
  width: 100%;
`;

const TotalCredits = styled.div`
  font-size: 12px;
  font-weight: 600;
  color: #fff;
  border-radius: 3px;
  padding: 5px 10px;
`;

const LockedTag = styled.span`
  font-size: 11px;
  color: #727272;
`;

const ListContainer = styled.div`
  min-height: 80px;
  width: 100%;
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
  align-items: start;
`;

const SemesterTitle = styled.div`
  font-size: 18px;
  font-weight: 600;
  text-align: left;
`;

const Container = styled.div`
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 14px;
  height: min-content;
  width: 100%;
  border: 1px solid #ddd;
  border-radius: 5px;
  padding: 10px 15px;
  background-color: #f8f9fa;
`;
