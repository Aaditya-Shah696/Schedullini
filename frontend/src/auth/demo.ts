// Public demo session: a token for a throwaway sample student. The server only
// lets it open the planner and catalog, never the chat.

const STORAGE_KEY = "schedullini.demoToken";

let current: string | null = read();
const listeners = new Set<() => void>();

function read(): string | null {
  try {
    return localStorage.getItem(STORAGE_KEY);
  } catch {
    return null;
  }
}

function change(token: string | null) {
  current = token;
  try {
    if (token) localStorage.setItem(STORAGE_KEY, token);
    else localStorage.removeItem(STORAGE_KEY);
  } catch {
    /* storage disabled — the demo still works until this tab closes */
  }
  listeners.forEach((fn) => fn());
}

export const demoSession = {
  get: () => current,
  start: (token: string) => change(token),
  end: () => {
    if (current) change(null);
  },
  subscribe(fn: () => void): () => void {
    listeners.add(fn);
    return () => listeners.delete(fn);
  },
};
