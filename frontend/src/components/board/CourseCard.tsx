import { useDraggable } from "@dnd-kit/core";
import { useState } from "react";
import styled from "styled-components";

import type { CourseCardData, Highlight, Violation } from "../../api/types";

interface Props {
  data: CourseCardData;
  term: string;
  locked: boolean;
  violations: Violation[];
  highlight: Highlight | null;
  showReqs: boolean;
  onRemove: (code: string, term: string) => void;
  onView: (code: string) => void;
}

export default function CourseCard({
  data,
  term,
  locked,
  violations,
  highlight,
  showReqs,
  onRemove,
  onView,
}: Props) {
  // disables the drag sensor while a nested action button has hover/focus —
  // dnd-kit's pointer sensor otherwise swallows the button's click even with
  // the keyboard-sensor fix below
  const [actionDisablesDrag, setActionDisablesDrag] = useState(false);
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, transform } = useDraggable({
    id: `${data.code}@@${term}`,
    disabled: locked || actionDisablesDrag,
    // role="group" avoids axe's nested-interactive violation (buttons inside
    // a button) while staying keyboard-focusable for the drag sensor
    attributes: { role: "group", roleDescription: "draggable course card" },
  });
  // dnd-kit's KeyboardSensor only ignores a foreign keydown once its
  // activatorNode is set (defaults to null) — pointing it at the same node
  // as setNodeRef stops Enter/Space on nested buttons from triggering a drag
  const setCardRef = (node: HTMLDivElement | null) => {
    setNodeRef(node);
    setActivatorNodeRef(node);
  };

  const style: React.CSSProperties = {
    transform: transform ? `translate(${transform.x}px, ${transform.y}px)` : undefined,
    zIndex: transform ? 30 : undefined,
    animation: highlight ? "pulseHighlight 1.4s ease-in-out infinite" : undefined,
    borderColor: highlight
      ? { info: "#1b6bd8", warn: "#e8a13c", success: "#2e9e5b" }[highlight.style]
      : undefined,
  };

  const worst = violations[0];

  return (
    <Container ref={setCardRef} {...listeners} {...attributes} style={style} data-cy="course-card">
      <TopBar>
        <Row>
          <CourseCode>{data.code}</CourseCode>
          <CourseCredit>{data.credits ?? "?"}</CourseCredit>
        </Row>
        <CourseTitle>{data.title}</CourseTitle>
      </TopBar>
      {showReqs && data.geneds.length > 0 && (
        <ReqList>
          {data.geneds.map((g) => (
            <ReqListItem key={g}>{g.replaceAll("_", " ")}</ReqListItem>
          ))}
        </ReqList>
      )}
      {worst && (
        <Badge title={violations.map((v) => v.detail).join("\n")} data-cy="violation-badge">
          ⚠ {worst.type.replaceAll("_", " ")}
        </Badge>
      )}
      {highlight?.note && (
        <HighlightNote $style={highlight.style} data-cy="highlight-note">
          {highlight.note}
        </HighlightNote>
      )}
      <Overlay data-cy="card-overlay">
        <OverlayContainer>
          <Button
            onMouseEnter={() => setActionDisablesDrag(true)}
            onMouseLeave={() => setActionDisablesDrag(false)}
            onFocus={() => setActionDisablesDrag(true)}
            onBlur={() => setActionDisablesDrag(false)}
            onClick={() => onView(data.code)}
            data-cy="view-course"
          >
            View
          </Button>
          {!locked && (
            <>
              <span>|</span>
              <Button
                onMouseEnter={() => setActionDisablesDrag(true)}
                onMouseLeave={() => setActionDisablesDrag(false)}
                onFocus={() => setActionDisablesDrag(true)}
                onBlur={() => setActionDisablesDrag(false)}
                onClick={() => onRemove(data.code, term)}
                data-cy="remove-course"
              >
                Remove
              </Button>
            </>
          )}
        </OverlayContainer>
      </Overlay>
    </Container>
  );
}

const Row = styled.div`
  display: flex;
  justify-content: space-between;
`;

const Button = styled.button`
  width: fit-content;
  height: 20px;
  border: none;
  background-color: transparent;
  color: #000;
  font-size: 15px;
  font-weight: 700;
  font-family: "DM Sans", sans-serif;
  cursor: pointer;
  transition: all 200ms;
  z-index: 20;
  border-radius: 3px;

  &:hover {
    color: rgba(27, 107, 216, 1);
  }

  &:focus-visible {
    outline: 2px solid #1b6bd8;
    outline-offset: 2px;
  }
`;

const OverlayContainer = styled.div`
  display: flex;
  gap: 10px;
  color: #000;
  z-index: 10;
`;

const Overlay = styled.div`
  position: absolute;
  top: 0;
  left: 0;
  border-radius: 5px;
  width: 100%;
  height: 100%;
  display: grid;
  place-items: center;
  opacity: 0;
  backdrop-filter: blur(5px);
  transition: all 300ms;
  z-index: 20;

  &:hover,
  &:focus-within {
    opacity: 1;
  }

  /* no transition on focus-within: a headless/CI browser can defer compositor
     frames for synthetic focus() calls, leaving the fade stuck at its
     starting opacity (breaks a11y.cy.ts keyboard tests) */
  &:focus-within {
    transition-duration: 0s;
  }

  /* touch has no hover state — without this, View/Remove stay unreachable (opacity:0 forever) */
  @media (hover: none) {
    opacity: 1;
    backdrop-filter: none;
    background: rgba(255, 255, 255, 0.85);
  }
`;

const ReqListItem = styled.li`
  padding: 0;
  margin: 0;
`;

const ReqList = styled.ul`
  margin: 0;
  padding: 0 15px;
  font-size: 11px;
  color: #666;
`;

const Badge = styled.div`
  font-size: 11px;
  color: #9a5b00;
  background: #fdf2df;
  border-radius: 4px;
  padding: 2px 6px;
  align-self: stretch;
`;

const HIGHLIGHT_COLORS: Record<Highlight["style"], { fg: string; bg: string }> = {
  info: { fg: "#1b6bd8", bg: "#eef5ff" },
  warn: { fg: "#9a5b00", bg: "#fdf2df" },
  success: { fg: "#1e7a44", bg: "#e7f7ee" },
};

const HighlightNote = styled.div<{ $style: Highlight["style"] }>`
  font-size: 11px;
  font-style: italic;
  color: ${(p) => HIGHLIGHT_COLORS[p.$style].fg};
  background: ${(p) => HIGHLIGHT_COLORS[p.$style].bg};
  border-radius: 4px;
  padding: 2px 6px;
  align-self: stretch;
`;

const CourseTitle = styled.div`
  font-size: 12px;
  margin-top: 4px;
`;

const CourseCredit = styled.div`
  padding: 0 8px;
  line-height: normal;
  color: #fff;
  font-weight: 600;
  background-color: #cc4c04;
  font-size: 10px;
  border-radius: 4px;
  display: grid;
  place-items: center;
`;

const CourseCode = styled.div`
  font-weight: 600;
  font-size: 15px;
`;

const TopBar = styled.div`
  width: 100%;
`;

const Container = styled.div`
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 5px;
  width: 100%;
  height: min-content;
  box-shadow: 0 5px 10px rgba(0, 0, 0, 0.1);
  border-radius: 5px;
  border: 1px solid #ddd;
  padding: 5px 10px;
  background-color: #fff;
  cursor: pointer;
  position: relative;
`;
