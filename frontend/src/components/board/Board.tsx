// The semester board: server-state projection, dnd-kit drags -> POST
// /api/plan/edits -> instant deterministic badges (<100ms), no LLM call.

import { DndContext, type DragEndEvent } from "@dnd-kit/core";
import { useState } from "react";
import { GoQuestion } from "react-icons/go";
import { Link } from "react-router-dom";
import styled, { css, keyframes } from "styled-components";

import { ApiError } from "../../api/client";
import type { CourseDetail, Violation } from "../../api/types";
import { api } from "../../api/client";
import { usePlanStore } from "../../state/planStore";
import { useChatStore } from "../../state/chatStore";
import AddCourseModal from "./AddCourseModal";
import CourseDetailModal from "./CourseDetailModal";
import TermColumn from "./TermColumn";

interface BoardProps {
  showReqs: boolean;
  chatAvailable: boolean;
  // export spans Board + the requirements sidebar (separate subtrees) —
  // Planner owns the PDF call, this just triggers it
  onExport: () => void;
  exporting: boolean;
}

export default function Board({ showReqs, chatAvailable, onExport, exporting }: BoardProps) {
  const { plan, loading, violations, highlights, applyEdits, undo, generate, error, fetchPlan } = usePlanStore();
  const sendToChat = useChatStore((s) => s.send);
  const [addTerm, setAddTerm] = useState<string | null>(null);
  const [detail, setDetail] = useState<CourseDetail | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  // soft violations from the edit just applied — distinct from `violations`
  // above (whole-board state used for per-card badges)
  const [editViolations, setEditViolations] = useState<Violation[] | null>(null);

  const [generating, setGenerating] = useState(false);
  // set while asking whether to replace a board that already has courses
  const [replaceToken, setReplaceToken] = useState<string | null>(null);
  const [notes, setNotes] = useState<string[]>([]);

  const handleGenerate = async (confirmToken?: string) => {
    setGenerating(true);
    setReplaceToken(null);
    setEditViolations(null);
    try {
      const result = await generate(confirmToken);
      setNotes(result.notes);
    } catch (e) {
      if (e instanceof ApiError && e.code === "confirmation_required") {
        setReplaceToken(String(e.body.token));
      } else if (e instanceof ApiError && e.code === "version_conflict") {
        await fetchPlan();
        flash("Plan changed elsewhere — refreshed.");
      } else {
        flash((e as Error).message);
      }
    } finally {
      setGenerating(false);
    }
  };

  const flash = (message: string) => {
    setToast(message);
    window.setTimeout(() => setToast(null), 4000);
  };

  const run = async (ops: Parameters<typeof applyEdits>[0]) => {
    try {
      const result = await applyEdits(ops);
      const soft = result.violations.filter((v) => v.severity === "soft");
      setEditViolations(soft.length > 0 ? soft : null);
    } catch (e) {
      if (e instanceof ApiError && e.code === "hard_violation") {
        const first = (e.body.violations as { detail: string }[] | undefined)?.[0];
        flash(first?.detail ?? "That change isn't allowed.");
      } else if (e instanceof ApiError && e.code === "version_conflict") {
        await fetchPlan();
        flash("Plan changed elsewhere — refreshed.");
      } else {
        flash((e as Error).message);
      }
    }
  };

  const handleUndo = async () => {
    setEditViolations(null); // the change the banner was about no longer stands
    try {
      await undo();
    } catch (e) {
      if (e instanceof ApiError && (e.code === "hard_violation" || e.code === "not_found")) {
        flash(e.message);
      } else if (e instanceof ApiError && e.code === "version_conflict") {
        await fetchPlan();
        flash("Plan changed elsewhere — refreshed.");
      } else {
        flash((e as Error).message);
      }
    }
  };

  const handleDragEnd = (event: DragEndEvent) => {
    const { active, over } = event;
    if (!over || !plan) return;
    const [code, fromTerm] = String(active.id).split("@@");
    const toTerm = String(over.id);
    if (!code || fromTerm === toTerm) return;
    void run([{ op: "move", code, from_term: fromTerm, to_term: toTerm }]);
  };

  const handleView = async (code: string) => {
    try {
      const data = await api.get<CourseDetail>(`/api/catalog/courses/${encodeURIComponent(code)}`);
      setDetail(data);
    } catch (e) {
      flash(e instanceof ApiError ? e.message : `Couldn't load ${code}.`);
    }
  };

  if (!plan) {
    if (error) return <Empty>{`Couldn't load your plan: ${error}`}</Empty>;
    // first load, nothing cached — skeleton columns instead of a bare text line
    return (
      <Wrapper data-cy="board-skeleton">
        <SkeletonToolbar />
        <Grid>
          {Array.from({ length: 4 }, (_, i) => (
            <SkeletonColumn key={i} />
          ))}
        </Grid>
      </Wrapper>
    );
  }

  return (
    <Wrapper>
      <Toolbar>
        <Btn onClick={onExport} disabled={exporting} data-cy="export-pdf">
          {exporting ? "Exporting…" : "Export to PDF"}
        </Btn>
        <BtnSecondary onClick={() => void handleGenerate()} disabled={generating} data-cy="generate">
          {generating ? "Planning…" : "Generate plan"}
        </BtnSecondary>
        <BtnSecondary onClick={() => void handleUndo()} data-cy="undo">
          Undo last change
        </BtnSecondary>
        <WhatIfLink to="/what-if" data-cy="what-if">
          <GoQuestion aria-hidden /> What if…
        </WhatIfLink>
        <Version data-cy="plan-version">v{plan.plan_version}</Version>
        {/* background refetch with cached data already shown — distinct from the skeleton (nothing yet) state above */}
        {loading && <RefreshingPill data-cy="refreshing-pill">refreshing…</RefreshingPill>}
      </Toolbar>
      {toast && <Toast data-cy="toast">{toast}</Toast>}
      {replaceToken && (
        <ViolationBanner role="alertdialog" aria-label="Replace this plan?" data-cy="replace-confirm">
          <span>Replace every future term with a new plan? You can undo it afterwards.</span>
          <BannerActions>
            <FixBtn onClick={() => void handleGenerate(replaceToken)} data-cy="replace-accept">
              Replace plan
            </FixBtn>
            <FixBtn onClick={() => setReplaceToken(null)}>Keep mine</FixBtn>
          </BannerActions>
        </ViolationBanner>
      )}
      {notes.length > 0 && (
        <Notes data-cy="plan-notes">
          <summary>
            {notes.length} {notes.length === 1 ? "note" : "notes"} about this plan
          </summary>
          <ul>
            {notes.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        </Notes>
      )}
      {editViolations && (
        <ViolationBanner role="alert" data-cy="violation-banner">
          <ul>
            {editViolations.map((v, i) => (
              <li key={i}>{v.detail}</li>
            ))}
          </ul>
          <BannerActions>
            {chatAvailable && <FixBtn
              onClick={() => {
                const detail = editViolations.map((v) => v.detail).join("; ");
                void sendToChat(`Fix these on my board: ${detail}`);
                setEditViolations(null);
              }}
              data-cy="fix-violations"
            >
              Ask the advisor to fix
            </FixBtn>}
            <DismissBannerBtn onClick={() => setEditViolations(null)} aria-label="Dismiss">
              ×
            </DismissBannerBtn>
          </BannerActions>
        </ViolationBanner>
      )}
      <DndContext onDragEnd={handleDragEnd}>
        <Grid>
          {plan.terms.map((term) => (
            <TermColumn
              key={term.term}
              data={term}
              violations={violations}
              highlights={highlights}
              showReqs={showReqs}
              onAddCourse={setAddTerm}
              onRemove={(code, termName) => void run([{ op: "remove", code, term: termName }])}
              onView={(code) => void handleView(code)}
            />
          ))}
          {plan.terms.length === 0 && (
            <Empty>
              Your board is empty. Fill in your details, then press “Generate plan”.
            </Empty>
          )}
        </Grid>
      </DndContext>
      {plan.transfer.length > 0 && (
        <Transfer>
          <strong>Transfer / AP credit:</strong>{" "}
          {plan.transfer.map((c) => c.code).join(", ")}
        </Transfer>
      )}
      {addTerm && (
        <AddCourseModal
          title={`Add a course to ${addTerm}`}
          onClose={() => setAddTerm(null)}
          onAdd={(code) => {
            setAddTerm(null);
            void run([{ op: "add", code, term: addTerm }]);
          }}
        />
      )}
      {detail && <CourseDetailModal course={detail} onClose={() => setDetail(null)} />}
    </Wrapper>
  );
}

const Wrapper = styled.div`
  display: flex;
  flex-direction: column;
  gap: 14px;
  width: 100%;
`;

const Toolbar = styled.div`
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
`;

const Btn = styled.button`
  text-decoration: none;
  color: #fff;
  background-color: #cc4c04;
  border-radius: 5px;
  padding: 10px 20px;
  font-size: 14px;
  cursor: pointer;
  font-weight: 600;
  transition: all 0.2s;
  border: none;
  font-family: inherit;
  white-space: nowrap;

  &:hover {
    box-shadow: 0 5px 20px rgba(0, 0, 0, 0.15);
    transform: translateY(-2px);
  }

  &:disabled {
    opacity: 0.6;
    cursor: not-allowed;
    box-shadow: none;
    transform: none;
  }
`;

const BtnSecondary = styled(Btn)`
  background-color: #fff;
  color: #cc4c04;
  border: 1px solid #ff5f05;
`;

const WhatIfLink = styled(Link)`
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 10px 6px;
  color: #b34303;
  font-size: 14px;
  font-weight: 600;
  white-space: nowrap;
`;

const Version = styled.span`
  margin-left: auto;
  font-size: 12px;
  color: #727272;
`;

const Grid = styled.div`
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 20px;

  @media (max-width: 1500px) {
    grid-template-columns: 1fr;
  }
`;

const shimmer = keyframes`
  0% { background-position: -200px 0; }
  100% { background-position: 200px 0; }
`;

// `css` required to interpolate the Keyframes object — a plain template string throws at runtime
const skeletonBlock = css`
  border-radius: 5px;
  background: linear-gradient(90deg, #eee 25%, #f5f5f5 37%, #eee 63%);
  background-size: 400px 100%;
  animation: ${shimmer} 1.4s ease infinite;
`;

const SkeletonToolbar = styled.div`
  ${skeletonBlock}
  height: 38px;
  width: 260px;
`;

const SkeletonColumn = styled.div`
  ${skeletonBlock}
  height: 220px;
`;

const RefreshingPill = styled.span`
  font-size: 11px;
  color: #727272;
  background: #f2f2f2;
  border-radius: 10px;
  padding: 2px 10px;
`;

const Empty = styled.div`
  color: #727272;
  padding: 40px;
  text-align: center;
  grid-column: 1 / -1;
`;

const Toast = styled.div.attrs({ role: "alert" })`
  background: #fdeaea;
  color: #b32222;
  border: 1px solid #f2c4c4;
  border-radius: 5px;
  padding: 10px 14px;
  font-size: 13px;
`;

const ViolationBanner = styled.div`
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  background: #fdf3e3;
  border: 1px solid #f2d9a0;
  border-radius: 5px;
  padding: 10px 14px;
  font-size: 13px;
  color: #7a5000;

  ul {
    margin: 0;
    padding-left: 18px;
  }
`;

const Notes = styled.details`
  font-size: 13px;
  color: #555;

  summary {
    cursor: pointer;
  }
  ul {
    margin: 6px 0 0;
    padding-left: 18px;
  }
`;

const BannerActions = styled.div`
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
`;

const FixBtn = styled.button`
  border: 1px solid #9a6b00;
  color: #7a5000;
  background: #fff;
  border-radius: 5px;
  padding: 5px 12px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  font-family: inherit;
  white-space: nowrap;

  &:hover {
    background: #fdecc8;
  }
`;

const DismissBannerBtn = styled.button`
  border: none;
  background: transparent;
  color: #7a5000;
  font-size: 18px;
  line-height: 1;
  cursor: pointer;
  padding: 0 2px;
`;

const Transfer = styled.div`
  font-size: 13px;
  color: #555;
`;
