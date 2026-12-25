// supabase-js is AUTH ONLY — all data reads/writes go through the Django API.
// Dev mode: VITE_DEV_USER_ID enables the X-Dev-User-Id bypass (backend needs
// DJANGO_DEBUG=1 DEV_AUTH_BYPASS=1); the active id can then be switched at
// runtime (devUserId.set) to test as a different profile without a rebuild.

import { createClient, type SupabaseClient } from "@supabase/supabase-js";

const url = import.meta.env.VITE_SUPABASE_URL as string | undefined;
const anonKey = import.meta.env.VITE_SUPABASE_ANON_KEY as string | undefined;

const ENV_DEV_USER_ID = (import.meta.env.VITE_DEV_USER_ID as string | undefined) || null;
const STORAGE_KEY = "schedullini.devUserId";
const HISTORY_KEY = "schedullini.devUserHistory";
const MAX_HISTORY = 10;

function readStored(): string | null {
  try {
    return localStorage.getItem(STORAGE_KEY);
  } catch {
    return null;
  }
}

function readHistory(): string[] {
  try {
    const raw = JSON.parse(localStorage.getItem(HISTORY_KEY) || "[]");
    return Array.isArray(raw) ? raw.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return [];
  }
}

function writeHistory(ids: string[]) {
  try {
    localStorage.setItem(HISTORY_KEY, JSON.stringify(ids));
  } catch {
    /* private browsing / storage disabled */
  }
}

let current: string | null = ENV_DEV_USER_ID ? readStored() || ENV_DEV_USER_ID : null;
const listeners = new Set<() => void>();

export const devUserId = {
  /** Whether dev-bypass is configured at all (VITE_DEV_USER_ID set at build). */
  enabled: Boolean(ENV_DEV_USER_ID),
  get: () => current,
  /** Switch the active dev user id — persists across reloads. No-op if dev-bypass isn't configured. */
  set(id: string) {
    if (!ENV_DEV_USER_ID) return;
    current = id;
    try {
      localStorage.setItem(STORAGE_KEY, id);
    } catch {
      /* private browsing / storage disabled — id still works for this tab's session */
    }
    writeHistory([id, ...readHistory().filter((x) => x !== id)].slice(0, MAX_HISTORY));
    listeners.forEach((fn) => fn());
  },
  /** Reset to the build-time default id. */
  reset() {
    if (!ENV_DEV_USER_ID) return;
    devUserId.set(ENV_DEV_USER_ID);
  },
  /** Every id switched to before, most-recent first (current one included if it's ever been set explicitly). */
  history: readHistory,
  subscribe(fn: () => void): () => void {
    listeners.add(fn);
    return () => listeners.delete(fn);
  },
};

/** The copy start.sh builds: one person on their own computer, so nothing to sign in to or out of. */
export const isLocalApp = devUserId.enabled && !import.meta.env.DEV;

export const supabase: SupabaseClient | null = url && anonKey ? createClient(url, anonKey) : null;

export async function getAccessToken(): Promise<string | null> {
  if (!supabase) return null;
  const { data } = await supabase.auth.getSession();
  return data.session?.access_token ?? null;
}
