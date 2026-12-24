import {
  createContext,
  useContext,
  useEffect,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from "react";

import { demoSession } from "./demo";
import { devUserId, supabase } from "./supabase";

interface AuthState {
  ready: boolean;
  signedIn: boolean;
  email: string | null;
  signOut: () => Promise<void>;
  // a sample student, no account (see demo.ts)
  isDemo: boolean;
  // dev-bypass only — null/no-op outside it
  devBypassEnabled: boolean;
  activeDevUserId: string | null;
  switchDevUser: (id: string) => void;
}

const AuthContext = createContext<AuthState>({
  ready: false,
  signedIn: false,
  email: null,
  signOut: async () => {},
  isDemo: false,
  devBypassEnabled: false,
  activeDevUserId: null,
  switchDevUser: () => {},
});

export function AuthProvider({ children }: { children: ReactNode }) {
  // starts ready when no async session check is pending (dev bypass or no Supabase client)
  const [ready, setReady] = useState(devUserId.enabled || !supabase);
  const [signedIn, setSignedIn] = useState(devUserId.enabled);
  const [email, setEmail] = useState<string | null>(devUserId.enabled ? "dev@localhost" : null);
  const [activeDevUserId, setActiveDevUserId] = useState<string | null>(devUserId.get());
  const isDemo = useSyncExternalStore(demoSession.subscribe, demoSession.get) !== null;

  useEffect(() => {
    if (!devUserId.enabled) return;
    return devUserId.subscribe(() => setActiveDevUserId(devUserId.get()));
  }, []);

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
    if (isDemo) {
      demoSession.end();
      return;
    }
    if (supabase) await supabase.auth.signOut();
    setSignedIn(devUserId.enabled);
  };

  return (
    <AuthContext.Provider
      value={{
        ready: ready || isDemo,
        signedIn: signedIn || isDemo,
        email: isDemo ? "Sample student" : email,
        signOut,
        isDemo,
        devBypassEnabled: devUserId.enabled,
        activeDevUserId,
        switchDevUser: devUserId.set,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export const useAuth = () => useContext(AuthContext);
