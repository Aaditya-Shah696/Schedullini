import { useState } from "react";
import { Navigate } from "react-router-dom";
import styled from "styled-components";

import { useAuth } from "../auth/AuthContext";
import { supabase } from "../auth/supabase";

export default function Login() {
  const { signedIn } = useAuth();
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (signedIn) return <Navigate to="/planner" replace />;

  // neither Supabase env nor VITE_DEV_USER_ID configured — show this
  // plainly instead of a form that silently no-ops
  if (!supabase) {
    return (
      <Main>
        <Card>
          <h1>Sign-in isn't configured</h1>
          <p>
            This deployment has no Supabase project configured, and no local dev bypass either.
          </p>
          <Notice>
            To use the app on your own computer, start it with <code>./start.sh</code>. For development, set{" "}
            <code>VITE_DEV_USER_ID</code> in <code>.env.local</code> and run
            the backend with <code>DEV_AUTH_BYPASS=1</code>. In production, set{" "}
            <code>VITE_SUPABASE_URL</code> and <code>VITE_SUPABASE_ANON_KEY</code>.
          </Notice>
        </Card>
      </Main>
    );
  }

  const sendMagicLink = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!supabase) {
      setError(
        "Supabase auth is not configured. For local development set VITE_DEV_USER_ID " +
          "(and run the backend with DEV_AUTH_BYPASS=1).",
      );
      return;
    }
    const { error: err } = await supabase.auth.signInWithOtp({
      email,
      options: { emailRedirectTo: `${window.location.origin}/planner` },
    });
    if (err) setError(err.message);
    else setSent(true);
  };

  const googleSignIn = async () => {
    if (!supabase) return;
    await supabase.auth.signInWithOAuth({
      provider: "google",
      options: { redirectTo: `${window.location.origin}/planner` },
    });
  };

  return (
    <Main>
      <Card>
        <h1>Sign in</h1>
        <p>Your plan follows you across devices.</p>
        {sent ? (
          <Notice>Check your email for a sign-in link.</Notice>
        ) : (
          <form onSubmit={sendMagicLink}>
            <Input
              type="email"
              required
              placeholder="you@illinois.edu"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
            <Btn type="submit">Email me a link</Btn>
          </form>
        )}
        <Divider>or</Divider>
        <BtnSecondary type="button" onClick={googleSignIn}>
          Continue with Google
        </BtnSecondary>
        {error && <ErrorText>{error}</ErrorText>}
      </Card>
    </Main>
  );
}

const Main = styled.main`
  min-height: 100vh;
  display: grid;
  place-items: center;
  background-color: #f8f9fa;
`;

const Card = styled.div`
  background: #fff;
  border: 1px solid #ddd;
  border-radius: 8px;
  padding: 36px;
  width: 360px;
  display: flex;
  flex-direction: column;
  gap: 14px;
  text-align: center;

  h1 {
    font-size: 24px;
  }
  p {
    color: #666;
    font-size: 14px;
  }
  form {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
`;

const Input = styled.input`
  padding: 10px 12px;
  border: 1px solid #ccc;
  border-radius: 5px;
  font-size: 14px;
  font-family: inherit;
`;

const Btn = styled.button`
  border: none;
  color: #fff;
  background-color: #cc4c04;
  border-radius: 5px;
  padding: 10px 20px;
  font-size: 14px;
  cursor: pointer;
  font-weight: 600;
  font-family: inherit;
  transition: all 0.2s;

  &:hover {
    box-shadow: 0 5px 20px rgba(0, 0, 0, 0.15);
    transform: translateY(-2px);
  }
`;

const BtnSecondary = styled(Btn)`
  background-color: #fff;
  color: #333;
  border: 1px solid #ccc;
`;

const Divider = styled.div`
  color: #727272;
  font-size: 12px;
`;

const Notice = styled.div.attrs({ role: "status" })`
  background: #e8f1fc;
  color: #1b6bd8;
  border-radius: 5px;
  padding: 12px;
  font-size: 14px;
`;

const ErrorText = styled.div.attrs({ role: "alert" })`
  color: #d81b1b;
  font-size: 13px;
`;
