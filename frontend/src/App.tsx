import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";

import { AuthProvider, useAuth } from "./auth/AuthContext";
import Home from "./pages/Home";
import Login from "./pages/Login";
import Planner from "./pages/Planner";
import WhatIf from "./pages/WhatIf";

function AuthSpinner() {
  return (
    <div
      role="status"
      aria-label="Loading"
      style={{ display: "grid", placeItems: "center", minHeight: "100vh", color: "#999", fontSize: 14 }}
    >
      Loading…
    </div>
  );
}

function Guarded({ children }: { children: React.ReactElement }) {
  const { ready, signedIn } = useAuth();
  if (!ready) return <AuthSpinner />;
  return signedIn ? children : <Navigate to="/login" replace />;
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <Routes>
          <Route path="/" element={<Home />} />
          <Route path="/login" element={<Login />} />
          <Route
            path="/planner"
            element={
              <Guarded>
                <Planner />
              </Guarded>
            }
          />
          <Route
            path="/what-if"
            element={
              <Guarded>
                <WhatIf />
              </Guarded>
            }
          />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </AuthProvider>
    </BrowserRouter>
  );
}
