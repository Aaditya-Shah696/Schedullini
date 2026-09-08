import { useRef } from "react";
import styled from "styled-components";

import type { CourseDetail } from "../../api/types";
import { useModalBehavior } from "../../hooks/useModalBehavior";

export default function CourseDetailModal({
  course,
  onClose,
}: {
  course: CourseDetail;
  onClose: () => void;
}) {
  const dialogRef = useRef<HTMLDivElement>(null);
  useModalBehavior(dialogRef, onClose);

  return (
    <Overlay onClick={onClose}>
      <Modal
        ref={dialogRef}
        onClick={(e) => e.stopPropagation()}
        data-cy="course-detail-modal"
        role="dialog"
        aria-modal="true"
        aria-label={`${course.code}: ${course.title}`}
        tabIndex={-1}
      >
        <Header>
          <div>
            <h2>{course.code}</h2>
            <Subtitle>{course.title}</Subtitle>
          </div>
          <CloseBtn onClick={onClose} aria-label="Close">
            ×
          </CloseBtn>
        </Header>
        <Meta>
          <Chip>{course.credits ?? "?"} credits</Chip>
          {course.avg_gpa != null && <Chip>avg GPA {course.avg_gpa}</Chip>}
          {course.geneds.map((g) => (
            <ChipMuted key={g}>{g.replaceAll("_", " ")}</ChipMuted>
          ))}
        </Meta>
        {course.description && <Description>{course.description}</Description>}
        {course.prereqs.length > 0 && (
          <Section>
            <strong>Prerequisites</strong>
            <ul>
              {course.prereqs.map((group, i) => (
                <li key={i}>{group.join(" or ")}</li>
              ))}
            </ul>
          </Section>
        )}
        {course.prereq_text && (
          <Section>
            <strong>Additional prerequisite notes</strong>
            <p>{course.prereq_text}</p>
          </Section>
        )}
        {course.coreqs.length > 0 && (
          <Section>
            <strong>Concurrent registration</strong>
            <ul>
              {course.coreqs.map((group, i) => (
                <li key={i}>{group.join(" or ")}</li>
              ))}
            </ul>
          </Section>
        )}
      </Modal>
    </Overlay>
  );
}

const Overlay = styled.div`
  width: 100vw;
  height: 100vh;
  position: fixed;
  top: 0;
  left: 0;
  background-color: rgba(0, 0, 0, 0.7);
  display: grid;
  place-items: center;
  z-index: 40;
`;

const Modal = styled.div`
  width: 520px;
  max-height: 75vh;
  overflow-y: auto;
  background: #fff;
  border-radius: 8px;
  padding: 24px;
  display: flex;
  flex-direction: column;
  gap: 14px;

  h2 {
    font-size: 20px;
  }
  ul {
    margin: 6px 0 0 18px;
    padding: 0;
  }
`;

const Header = styled.div`
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
`;

const Subtitle = styled.div`
  color: #555;
  font-size: 14px;
`;

const CloseBtn = styled.button`
  border: none;
  background: transparent;
  font-size: 22px;
  cursor: pointer;
  color: #666;
`;

const Meta = styled.div`
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
`;

const Chip = styled.span`
  background: #cc4c04;
  color: #fff;
  border-radius: 4px;
  padding: 3px 8px;
  font-size: 12px;
  font-weight: 600;
`;

const ChipMuted = styled(Chip)`
  background: #eef2f7;
  color: #444;
  font-weight: 500;
`;

const Description = styled.p`
  font-size: 14px;
  line-height: 1.5;
  color: #333;
`;

const Section = styled.div`
  font-size: 13px;
  color: #333;

  p {
    margin-top: 4px;
  }
`;
