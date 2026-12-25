// "What if I fail a course, take a term off, or take fewer credits?" Every
// change replans on the server and saves nothing.

import { useEffect, useRef, useState } from "react";
import {
  GoAlert,
  GoArrowLeft,
  GoArrowRight,
  GoCalendar,
  GoCheckCircle,
  GoClock,
  GoStack,
  GoSync,
  GoXCircle,
} from "react-icons/go";
import { Link } from "react-router-dom";
import styled from "styled-components";

import { api } from "../api/client";
import type { WhatIfPayload } from "../api/types";

const NOTHING = { fail: "", away: "", max_credits: "" };
const LIGHTEST = 12; // full-time minimum

export default function WhatIf() {
  const [choice, setChoice] = useState(NOTHING);
  const [data, setData] = useState<WhatIfPayload | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const latest = useRef(0);

  useEffect(() => {
    const request = ++latest.current;
    api
      .post<WhatIfPayload>("/api/plan/what-if", {
        fail: choice.fail,
        away: choice.away,
        max_credits: choice.max_credits ? Number(choice.max_credits) : null,
      })
      .then((result) => request === latest.current && setData(result))
      .catch((e: Error) => request === latest.current && setError(e.message))
      .finally(() => request === latest.current && setBusy(false));
  }, [choice]);

  const pick = (part: Partial<typeof NOTHING>) => {
    setChoice({ ...choice, ...part });
    setBusy(true);
    setError(null);
  };
  const changed = Object.values(choice).some(Boolean);
  const { baseline, options, scenario } = data ?? {};
  // whole credits below the student's current limit
  const loads = Array.from({ length: 24 }, (_, i) => 24 - i).filter(
    (n) => n >= LIGHTEST && n < (options?.max_credits ?? 0),
  );

  return (
    <Page>
      <Back to="/planner">
        <GoArrowLeft aria-hidden /> My planner
      </Back>
      <h1>What if…</h1>
      <p>Pick a setback to see when you'd finish and which courses would move. Your plan won't change.</p>

      {options && (
        <Choices>
          <label>
            <span>
              <GoXCircle aria-hidden /> I fail
            </span>
            <select value={choice.fail} onChange={(e) => pick({ fail: e.target.value })} data-cy="what-if-fail">
              <option value="">nothing</option>
              <optgroup label="Planned">
                {options.planned.map((c) => (
                  <option key={c.code} value={c.code}>{`${c.code} (${c.term})`}</option>
                ))}
              </optgroup>
              {options.taken.length > 0 && (
                <optgroup label="Already taken">
                  {options.taken.map((c) => (
                    <option key={c.code} value={c.code}>{`${c.code} (${c.term})`}</option>
                  ))}
                </optgroup>
              )}
            </select>
          </label>
          <label>
            <span>
              <GoCalendar aria-hidden /> I take off
            </span>
            <select value={choice.away} onChange={(e) => pick({ away: e.target.value })} data-cy="what-if-away">
              <option value="">no terms</option>
              {options.away.map((t) => (
                <option key={t}>{t}</option>
              ))}
            </select>
          </label>
          <label>
            <span>
              <GoStack aria-hidden /> Each term I take
            </span>
            <select
              value={choice.max_credits}
              onChange={(e) => pick({ max_credits: e.target.value })}
              data-cy="what-if-load"
            >
              <option value="">my usual load</option>
              {loads.map((n) => (
                <option key={n} value={n}>{`${n} credits at most`}</option>
              ))}
            </select>
          </label>
          {changed && (
            <Reset type="button" onClick={() => pick(NOTHING)}>
              <GoSync aria-hidden /> Start over
            </Reset>
          )}
        </Choices>
      )}

      {error && <Notice role="alert">{error}</Notice>}
      {!data && busy && <p role="status">Planning…</p>}

      {baseline && !error && (
        <Results aria-busy={busy} $busy={busy}>
          <div role="status">
            <Answer baseline={baseline} scenario={scenario ?? null} />
          </div>

          {baseline.problems.length > 0 && (
            <Notice>
              <strong>Your current plan has a problem to fix first:</strong>
              <ul>
                {baseline.problems.map((p) => (
                  <li key={p}>{p}</li>
                ))}
              </ul>
            </Notice>
          )}

          {scenario?.possible && <Changes scenario={scenario} />}
          <Terms baseline={baseline} scenario={scenario ?? null} />

          <Fine>
            {baseline.generated && <li>Your board is empty, so this starts from a plan made for you.</li>}
            {baseline.added.length > 0 && (
              <li>
                Your board isn't finished, so {baseline.added.length} more{" "}
                {baseline.added.length === 1 ? "course was" : "courses were"} filled in to compare.
              </li>
            )}
            <li>
              A failed course is retaken, not swapped for another one. Extra terms are only in fall and spring, and
              courses are assumed to run in any term this app has no schedule for.
            </li>
            {data!.not_checked.length > 0 && <li>Not fully checked: {data!.not_checked.join(", ")}.</li>}
            <li>
              This isn't official advising. Check with your advisor and the{" "}
              <a href="https://www.registrar.illinois.edu/academic-records/dars-audit/" target="_blank" rel="noreferrer">
                official degree audit
              </a>
              . Money, visas and the rules on repeating a course aren't covered here.
            </li>
          </Fine>
        </Results>
      )}
    </Page>
  );
}

type Baseline = WhatIfPayload["baseline"];
type Scenario = WhatIfPayload["scenario"];
type Possible = Extract<Scenario, { possible: true }>;

function Answer({ baseline, scenario }: { baseline: Baseline; scenario: Scenario }) {
  if (!scenario) {
    return (
      <Headline $tone="plain" data-cy="what-if-answer">
        <GoCalendar aria-hidden />
        <strong>{baseline.terms.length ? `Now: your last term is ${baseline.finish}` : "You have no courses left to plan"}</strong>
      </Headline>
    );
  }
  if (!scenario.possible) {
    return (
      <Headline $tone="bad" data-cy="what-if-answer">
        <GoAlert aria-hidden />
        <div>
          <strong>No plan fits, even with six extra terms</strong>
          <p>Try a higher credit limit, or undo one of the changes.</p>
        </div>
      </Headline>
    );
  }
  const { extra_terms: extra, finish } = scenario;
  const later = extra > 0;
  return (
    <Headline $tone={later ? "late" : "good"} data-cy="what-if-answer">
      {later ? <GoClock aria-hidden /> : <GoCheckCircle aria-hidden />}
      <div>
        <strong>
          {extra === 0
            ? `You'd still finish in ${finish}`
            : `You'd finish in ${finish}, ${count(Math.abs(extra), "term")} ${later ? "later" : "sooner"}`}
        </strong>
        {later && <p>Instead of {baseline.finish}.</p>}
      </div>
    </Headline>
  );
}

function Changes({ scenario }: { scenario: Possible }) {
  const { failed, moved } = scenario;
  if (!failed && moved.length === 0) return <p>No courses would move.</p>;
  return (
    <Table data-cy="what-if-changes">
      <caption>What changes</caption>
      <thead>
        <tr>
          <th scope="col">Course</th>
          <th scope="col">Now</th>
          <th scope="col">Would be</th>
        </tr>
      </thead>
      <tbody>
        {failed && (
          <tr>
            <Course code={failed.code} title={failed.title} />
            <td>{failed.from}</td>
            <td>
              <GoSync aria-hidden />{" "}
              {failed.term === failed.from
                ? `Retake in ${failed.retake}`
                : `Fail in ${failed.term}, retake in ${failed.retake}`}
            </td>
          </tr>
        )}
        {moved.map((c) => (
          <tr key={c.code}>
            <Course code={c.code} title={c.title} />
            <td>{c.from}</td>
            <td>
              <GoArrowRight aria-hidden /> {c.to}
            </td>
          </tr>
        ))}
      </tbody>
    </Table>
  );
}

function Course({ code, title }: { code: string; title: string }) {
  return (
    <th scope="row">
      {code} <small>{title}</small>
    </th>
  );
}

function Terms({ baseline, scenario }: { baseline: Baseline; scenario: Scenario }) {
  const after = scenario?.possible ? scenario.terms : null;
  const shown = after ?? baseline.terms;
  if (shown.length === 0) return null;
  const heaviest = Math.max(...shown.map((t) => t.credits));
  return (
    <details data-cy="what-if-terms">
      <summary>
        See every term (the heaviest is {heaviest} credits)
      </summary>
      <Table>
        <caption>{after ? "The new plan" : "Your plan now"}</caption>
        <thead>
          <tr>
            <th scope="col">Term</th>
            <th scope="col">Credits</th>
            <th scope="col">Courses</th>
          </tr>
        </thead>
        <tbody>
          {shown.map((t) => (
            <tr key={t.term}>
              <th scope="row">{t.term}</th>
              <td>{t.credits}</td>
              <td>{t.courses.map((c) => c.code).join(", ")}</td>
            </tr>
          ))}
        </tbody>
      </Table>
    </details>
  );
}

const count = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

const Page = styled.main`
  max-width: 820px;
  margin: 0 auto;
  padding: 24px 20px 60px;
  display: flex;
  flex-direction: column;
  gap: 16px;
  font-size: 14px;
  line-height: 1.5;
  color: #444;

  h1 {
    font-size: 24px;
    color: #222;
  }
  svg {
    flex-shrink: 0;
    vertical-align: -2px;
  }
  summary {
    cursor: pointer;
    font-weight: 600;
    color: #222;
  }
  details table {
    margin-top: 12px;
  }
`;

const Back = styled(Link)`
  align-self: flex-start;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: #b34303;
  font-weight: 600;
  text-decoration: none;

  &:hover {
    text-decoration: underline;
  }
`;

const Choices = styled.div`
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
  gap: 14px;
  padding: 16px;
  border: 1px solid #e3e3e3;
  border-radius: 8px;
  background: #f8f9fa;

  label {
    display: flex;
    flex-direction: column;
    gap: 5px;
    font-weight: 600;
    color: #222;
  }
  select {
    padding: 9px 10px;
    border: 1px solid #ccc;
    border-radius: 5px;
    background: #fff;
    font: inherit;
    font-weight: 400;
    width: 100%;
  }
`;

const Reset = styled.button`
  grid-column: 1 / -1;
  justify-self: start;
  border: none;
  background: transparent;
  padding: 0;
  color: #b34303;
  font: inherit;
  font-weight: 600;
  cursor: pointer;
`;

const Results = styled.div<{ $busy: boolean }>`
  display: flex;
  flex-direction: column;
  gap: 18px;
  opacity: ${(p) => (p.$busy ? 0.5 : 1)};
`;

const TONES = {
  plain: { bg: "#f8f9fa", border: "#e3e3e3", fg: "#333" },
  good: { bg: "#e7f7ee", border: "#b9e2c9", fg: "#19673a" },
  late: { bg: "#fdf3e3", border: "#f2d9a0", fg: "#7a5000" },
  bad: { bg: "#fdeaea", border: "#f2c4c4", fg: "#b32222" },
};

const Headline = styled.div<{ $tone: keyof typeof TONES }>`
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 16px;
  border-radius: 8px;
  border: 1px solid ${(p) => TONES[p.$tone].border};
  background: ${(p) => TONES[p.$tone].bg};
  color: ${(p) => TONES[p.$tone].fg};

  strong {
    font-size: 18px;
  }
  svg {
    font-size: 24px;
  }
`;

const Table = styled.table`
  width: 100%;
  border-collapse: collapse;
  text-align: left;

  caption {
    text-align: left;
    font-weight: 600;
    font-size: 16px;
    color: #222;
    padding-bottom: 6px;
  }
  th,
  td {
    padding: 8px 10px 8px 0;
    border-bottom: 1px solid #e3e3e3;
    vertical-align: top;
  }
  thead th {
    font-size: 12px;
    color: #666;
  }
  small {
    display: block;
    font-weight: 400;
    font-size: 12px;
    color: #666;
  }
`;

const Notice = styled.div`
  background: #fdf3e3;
  border: 1px solid #f2d9a0;
  border-radius: 5px;
  padding: 10px 14px;
  color: #7a5000;

  ul {
    margin: 6px 0 0;
    padding-left: 18px;
  }
`;

const Fine = styled.ul`
  margin: 0;
  padding-left: 18px;
  font-size: 12px;
  color: #666;

  a {
    color: #b34303;
  }
`;
