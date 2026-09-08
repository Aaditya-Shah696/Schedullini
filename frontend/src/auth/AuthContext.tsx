import {
  createContext,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";

import { DEV_USER_ID, supabase } from "./supabase";

interface AuthState {
  ready: boolean;
  signedIn: boolean;
  email: string | null;
  signOut: () => Promise<void>;
}

const AuthContext = createContext<AuthState>({
  ready: false,
  signedIn: false,
  email: null,
  signOut: async () => {},
});

export function AuthProvider({ children }: { children: ReactNode }) {
  // starts ready when no async session check is pending (dev bypass or no Supabase client)
  const [ready, setReady] = useState(Boolean(DEV_USER_ID) || !supabase);
  const [signedIn, setSignedIn] = useState(Boolean(DEV_USER_ID));
  const [email, setEmail] = useState<string | null>(DEV_USER_ID ? "dev@localhost" : null);

  useEffect(() => {
    if (!supabase) return;
    void supabase.auth.getSession().then(({ data }) => {
      setSignedIn(Boolean(data.session));
      setEmail(data.session?.user.email ?? null);
      setReady(true);
    });
    const { data: sub } = supabase.auth.onAuthStateChange((_event, session) => {
      setSignedIn(Boolean(session));
      setEmail(session?.user.email ?? null);
      setReady(true);
    });
    return () => sub.subscription.unsubscribe();
  }, []);

  const signOut = async () => {
    if (supabase) await supabase.auth.signOut();
    setSignedIn(Boolean(DEV_USER_ID));
  };

  return (
    <AuthContext.Provider value={{ ready, signedIn, email, signOut }}>
      {children}
    </AuthContext.Provider>
  );
}

export const useAuth = () => useContext(AuthContext);
