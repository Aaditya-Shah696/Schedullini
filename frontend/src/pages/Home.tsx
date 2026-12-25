import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import styled, { css } from "styled-components";

import { DEFAULT_DEMO_MAJOR, fetchDemoInfo, startDemo } from "../auth/startDemo";
import { demoSession } from "../auth/demo";
import { devUserId, supabase } from "../auth/supabase";

export default function Home() {
  const navigate = useNavigate();
  const [demoOn, setDemoOn] = useState<boolean | null>(null);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void fetchDemoInfo().then((info) => setDemoOn(info.enabled));
  }, []);

  const tryDemo = async () => {
    setStarting(true);
    setError(null);
    try {
      await startDemo(DEFAULT_DEMO_MAJOR);
      navigate("/planner");
    } catch {
      setError("The demo couldn't start. Please try again in a minute.");
      setStarting(false);
    }
  };

  return (
    <Main>
      <h1>Schedullini</h1>
      <p>
        Plan your Illinois degree. Enter your major and the courses you've
        finished, and it fills in the remaining semesters and checks
        prerequisites, credit limits and requirements as you move things around.
      </p>
      {/* hidden until we know which buttons apply, so they don't swap under the cursor */}
      <BtnGroup style={{ visibility: demoOn === null ? "hidden" : "visible" }}>
        {(devUserId.enabled || !demoOn) && (
          <BtnLink to="/planner" onClick={() => demoSession.end()}>
            Open my planner
          </BtnLink>
        )}
        {demoOn && (
          <DemoBtn
            type="button"
            onClick={() => void tryDemo()}
            disabled={starting}
            $secondary={devUserId.enabled}
            data-cy="try-demo"
          >
            {starting ? "Starting…" : "Try the demo"}
          </DemoBtn>
        )}
        {/* a demo-only or local copy has no accounts to sign in to */}
        {!devUserId.enabled && (supabase || !demoOn) && <BtnLinkSecondary to="/login">Sign in</BtnLinkSecondary>}
      </BtnGroup>
      {demoOn && <Hint>The demo uses a sample student. No sign-up needed.</Hint>}
      {error && <Hint role="alert">{error}</Hint>}
    </Main>
  );
}

const button = css`
  text-decoration: none;
  color: #fff;
  background-color: #cc4c04;
  border: none;
  border-radius: 5px;
  padding: 10px 20px;
  font-size: 14px;
  font-family: inherit;
  cursor: pointer;
  font-weight: 600;
  transition: all 0.2s;

  &:hover {
    box-shadow: 0 5px 20px rgba(0, 0, 0, 0.15);
    position: relative;
    transform: translateY(-2px);
  }

  &:disabled {
    opacity: 0.6;
    cursor: wait;
  }
`;

// <Link>, not a plain <a href> — an internal route change shouldn't force a full page reload
const BtnLink = styled(Link)`
  ${button}
`;

const secondary = css`
  background-color: #fff;
  color: #cc4c04;
  border: 1px solid #ff5f05;
`;

const DemoBtn = styled.button<{ $secondary: boolean }>`
  ${button}
  ${(p) => p.$secondary && secondary}
`;

const Hint = styled.small`
  display: block;
  margin-top: 18px;
  color: #666;
`;

const BtnLinkSecondary = styled(BtnLink)`
  ${secondary}
`;

const BtnGroup = styled.div`
  display: flex;
  justify-content: center;
  gap: 30px;
  margin-top: 40px;
`;

const Main = styled.main`
  position: absolute;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%);
  text-align: center;
  max-width: 560px;

  p {
    margin-top: 12px;
    color: #555;
    line-height: 1.5;
  }
`;
