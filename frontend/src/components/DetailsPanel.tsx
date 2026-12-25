// The student's own details: major, terms and completed courses. This is how
// you set up a plan without the AI advisor, which needs an API key.

import { useEffect, useRef, useState } from "react";
import styled from "styled-components";

import { ApiError, api, uploadFile } from "../api/client";
import type { Me, TranscriptUpload } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { usePlanStore } from "../state/planStore";
import { currentTerm, futureTerms, nextTerm, pastTerms } from "../utils/terms";
import AddCourseModal from "./board/AddCourseModal";

const TRANSFER = "Transfer or AP";
const NOW = currentTerm();

export default function DetailsPanel() {
  const { activeDevUserId } = useAuth();
  const { fetchPlan, fetchProgress } = usePlanStore();
  const [me, setMe] = useState<Me | null>(null);
  const [majors, setMajors] = useState<string[]>([]);
  const [transcriptId, setTranscriptId] = useState("");
  const [adding, setAdding] = useState(false);
  const [busy, setBusy] = useState<"saving" | "reading" | null>(null);
  const [message, setMessage] = useState<{ text: string; bad?: boolean } | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    let current = true; // a second load must not overwrite what's been typed since the first
    Promise.all([api.get<Me>("/api/me"), api.get<{ majors: { name: string }[] }>("/api/catalog/majors")])
      .then(([saved, list]) => {
        if (!current) return;
        const names = list.majors.map((m) => m.name);
        setMajors(names);
        const start = saved.start_term ?? nextTerm(NOW);
        setMe({
          ...saved,
          major: saved.major ?? names[0] ?? null,
          start_term: start,
          grad_term: saved.grad_term ?? futureTerms(start)[7],
        });
      })
      .catch((e: Error) => current && setMessage({ text: `Couldn't load your details: ${e.message}`, bad: true }));
    return () => {
      current = false;
    };
  }, [activeDevUserId]);

  if (!me) {
    return <Panel>{message ? <p role="alert">{message.text}</p> : <p role="status">Loading…</p>}</Panel>;
  }

  const change = (part: Partial<Me>) => {
    setMe({ ...me, ...part });
    setMessage(null);
  };

  const addCourse = (code: string) => {
    setAdding(false);
    if (!me.completed.some((c) => c.code === code)) change({ completed: [...me.completed, { code, term: NOW }] });
  };

  const readTranscript = async (file: File) => {
    setBusy("reading");
    setMessage(null);
    try {
      const { id, draft } = await uploadFile<TranscriptUpload>("/api/transcripts", file);
      const found = Object.entries(draft.terms).flatMap(([term, codes]) => codes.map((code) => ({ code, term })));
      if (found.length === 0) {
        setMessage({ text: "No courses found in that PDF. You can add them by hand.", bad: true });
        return;
      }
      const codes = new Set(found.map((c) => c.code));
      setMe({ ...me, completed: [...me.completed.filter((c) => !codes.has(c.code)), ...found] });
      setTranscriptId(id);
      const unknown = draft.unknown_codes.length
        ? ` This app's catalog doesn't have ${draft.unknown_codes.join(", ")}, so those count for no credits.`
        : "";
      setMessage({ text: `Found ${codes.size} courses. Remove any you didn't pass, then save.${unknown}` });
    } catch (e) {
      setMessage({ text: e instanceof ApiError ? e.message : "Couldn't read that PDF.", bad: true });
    } finally {
      setBusy(null);
    }
  };

  const save = async () => {
    setBusy("saving");
    setMessage(null);
    try {
      const saved = await api.post<Me>("/api/me", {
        major: me.major,
        start_term: me.start_term,
        grad_term: me.grad_term,
        max_credits: me.max_credits,
        completed: Object.fromEntries(me.completed.map((c) => [c.code, c.term])),
        transcript_id: transcriptId,
      });
      setMe(saved);
      setTranscriptId("");
      await Promise.all([fetchPlan(), fetchProgress()]);
      setMessage({ text: "Saved. Press “Generate plan” above the board to plan the rest." });
    } catch (e) {
      setMessage({ text: (e as Error).message, bad: true });
    } finally {
      setBusy(null);
    }
  };

  return (
    <>
    <Panel
      as="form"
      data-cy="details-panel"
      onSubmit={(e: React.FormEvent) => {
        e.preventDefault();
        void save();
      }}
    >
      <h2>My details</h2>
      <Field>
        Major
        <select value={me.major ?? ""} onChange={(e) => change({ major: e.target.value })}>
          {majors.map((name) => (
            <option key={name}>{name}</option>
          ))}
        </select>
      </Field>
      <Row>
        <Field>
          First term to plan
          <select value={me.start_term ?? ""} onChange={(e) => change({ start_term: e.target.value })}>
            {futureTerms(NOW, me.start_term ?? "").map((t) => (
              <option key={t}>{t}</option>
            ))}
          </select>
        </Field>
        <Field>
          Graduating
          <select value={me.grad_term ?? ""} onChange={(e) => change({ grad_term: e.target.value })}>
            {futureTerms(NOW, me.grad_term ?? "").map((t) => (
              <option key={t}>{t}</option>
            ))}
          </select>
        </Field>
      </Row>
      <Field>
        Most credits per term
        <input
          type="number"
          min={6}
          max={24}
          value={me.max_credits || ""}
          onChange={(e) => change({ max_credits: Number(e.target.value) })}
        />
      </Field>

      <h3>Completed courses</h3>
      {me.completed.length === 0 && <p>None yet. Add them here, or read them from a transcript PDF.</p>}
      <Courses hidden={me.completed.length === 0}>
        {me.completed.map(({ code, term }) => (
          <li key={code}>
            <strong>{code}</strong>
            <select
              aria-label={`When you took ${code}`}
              value={term}
              onChange={(e) =>
                change({ completed: me.completed.map((c) => (c.code === code ? { code, term: e.target.value } : c)) })
              }
            >
              <option value="">{TRANSFER}</option>
              {pastTerms(NOW, term).map((t) => (
                <option key={t}>{t}</option>
              ))}
            </select>
            <button
              type="button"
              aria-label={`Remove ${code}`}
              onClick={() => change({ completed: me.completed.filter((c) => c.code !== code) })}
            >
              ×
            </button>
          </li>
        ))}
      </Courses>
      <Row>
        <Secondary type="button" onClick={() => setAdding(true)} data-cy="add-completed">
          Add a course
        </Secondary>
        <Secondary type="button" disabled={busy !== null} onClick={() => fileRef.current?.click()}>
          {busy === "reading" ? "Reading…" : "Read a transcript PDF"}
        </Secondary>
      </Row>
      <input
        ref={fileRef}
        type="file"
        accept="application/pdf"
        hidden
        data-cy="details-transcript"
        onChange={(e) => {
          const file = e.target.files?.[0];
          if (file) void readTranscript(file);
          e.target.value = "";
        }}
      />

      <Primary type="submit" disabled={busy !== null} data-cy="save-details">
        {busy === "saving" ? "Saving…" : "Save"}
      </Primary>
      {message && (
        <Message role={message.bad ? "alert" : "status"} $bad={message.bad}>
          {message.text}
        </Message>
      )}
      {!me.chat_available && (
        <Fine>
          The AI advisor is off because no API key is set. Planning works without it; the README says how to turn it
          on. This isn't official advising: check any real plan with your advisor.
        </Fine>
      )}
    </Panel>
    {/* outside the form, so its buttons and Enter key don't save the details */}
    {adding && (
      <AddCourseModal title="Add a completed course" onClose={() => setAdding(false)} onAdd={addCourse} />
    )}
    </>
  );
}

const Panel = styled.section`
  display: flex;
  flex-direction: column;
  gap: 14px;
  height: 100%;
  padding: 22px 20px;
  font-size: 14px;
  line-height: 1.5;
  color: #444;
  overflow-y: auto;

  h2 {
    font-size: 18px;
    color: #222;
  }
  h3 {
    font-size: 14px;
    margin-top: 8px;
    color: #222;
  }
  select,
  input[type="number"] {
    padding: 9px 10px;
    border: 1px solid #ccc;
    border-radius: 5px;
    font: inherit;
    font-weight: 400;
    width: 100%;
    background: #fff;
  }
`;

const Field = styled.label`
  display: flex;
  flex-direction: column;
  gap: 5px;
  font-weight: 600;
`;

const Row = styled.div`
  display: flex;
  gap: 12px;

  > * {
    flex: 1;
    min-width: 0;
  }
`;

const Courses = styled.ul`
  list-style: none;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;

  &[hidden] {
    display: none;
  }
  li {
    display: grid;
    grid-template-columns: 90px 1fr 28px;
    gap: 8px;
    align-items: center;
  }
  select {
    padding: 5px 8px;
  }
  button {
    border: none;
    background: transparent;
    font-size: 18px;
    color: #666;
    cursor: pointer;
  }
`;

const Primary = styled.button`
  border: none;
  border-radius: 5px;
  background: #cc4c04;
  color: #fff;
  padding: 10px;
  font: inherit;
  font-weight: 600;
  cursor: pointer;

  &:disabled {
    opacity: 0.6;
    cursor: wait;
  }
`;

const Secondary = styled(Primary)`
  background: #fff;
  color: #b34303;
  border: 1px solid #cc4c04;
  padding: 7px;
`;

const Message = styled.p<{ $bad?: boolean }>`
  color: ${(p) => (p.$bad ? "#b32222" : "#1d6b34")};
`;

const Fine = styled.p`
  font-size: 12px;
  color: #666;
`;
