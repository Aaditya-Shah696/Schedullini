// Stands in for the chat pane in the demo, which has no AI advisor.

import { useEffect, useState } from "react";
import styled from "styled-components";

import { api } from "../api/client";
import { fetchDemoInfo, startDemo } from "../auth/startDemo";

export default function DemoPanel() {
  const [majors, setMajors] = useState<string[]>([]);
  const [major, setMajor] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void fetchDemoInfo().then((info) => setMajors(info.majors));
    void api
      .get<{ major: string | null }>("/api/me")
      .then((me) => setMajor(me.major ?? ""))
      .catch(() => {});
  }, []);

  const pick = async (next: string) => {
    const previous = major;
    setMajor(next);
    setBusy(true);
    setError(null);
    try {
      await startDemo(next);
    } catch {
      setMajor(previous);
      setError("Couldn't switch majors. Please try again in a minute.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Panel data-cy="demo-panel">
      <h2>You're in the demo</h2>
      <p>
        This is a sample Illinois student with a first year finished. The solver has planned the rest of the
        degree around prerequisites, credit limits and requirements.
      </p>
      <label htmlFor="demo-major">Major</label>
      <select id="demo-major" value={major} disabled={busy} onChange={(e) => void pick(e.target.value)}>
        {(majors.length ? majors : [major]).map((m) => (
          <option key={m} value={m}>
            {m}
          </option>
        ))}
      </select>
      {busy && <p role="status">Planning…</p>}
      {error && <p role="alert">{error}</p>}
      <h3>Things to try</h3>
      <ul>
        <li>Drag a course to an earlier term and see which rule it breaks.</li>
        <li>Remove a required course and watch the requirements list.</li>
        <li>Press “Generate plan” to have the solver repair the board.</li>
        <li>Open “What if…” to see what failing a course would do.</li>
      </ul>
      <Fine>
        The full app adds an AI advisor you can chat with, which is off here. Sample students are deleted after a
        day. This isn't official advising: check any real plan with your advisor.
      </Fine>
    </Panel>
  );
}

const Panel = styled.section`
  display: flex;
  flex-direction: column;
  gap: 12px;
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
  label {
    font-weight: 600;
  }
  select {
    padding: 9px 10px;
    border: 1px solid #ccc;
    border-radius: 5px;
    font: inherit;
    width: 100%;
  }
  ul {
    padding-left: 18px;
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
`;

const Fine = styled.p`
  font-size: 12px;
  color: #666;
  margin-top: 8px;
`;
