// devUserId and `supabase` are module-level, read at import time, so each
// branch mocks "./supabase" and re-imports AuthContext fresh via
// vi.resetModules() + a dynamic import.
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

function fakeDevUserId(enabled: boolean, id: string | null = null) {
  return {
    enabled,
    get: vi.fn().mockReturnValue(id),
    set: vi.fn(),
    reset: vi.fn(),
    subscribe: vi.fn().mockReturnValue(() => {}),
  };
}

async function loadAuthContext(mock: {
  devUserId: ReturnType<typeof fakeDevUserId>;
  supabase: unknown;
}) {
  vi.resetModules();
  vi.doMock("./supabase", () => ({
    ...mock,
    getAccessToken: vi.fn().mockResolvedValue(null),
  }));
  return import("./AuthContext");
}

function fakeSupabase(session: { user: { email: string } } | null) {
  return {
    auth: {
      getSession: vi.fn().mockResolvedValue({ data: { session } }),
      onAuthStateChange: vi.fn().mockReturnValue({ data: { subscription: { unsubscribe: vi.fn() } } }),
      signOut: vi.fn().mockResolvedValue({}),
    },
  };
}

describe("AuthContext", () => {
  beforeEach(() => {
    vi.resetModules();
  });

  afterEach(() => {
    vi.doUnmock("./supabase");
  });

  it("dev bypass: ready and signed in immediately, no Supabase involved", async () => {
    const { AuthProvider, useAuth } = await loadAuthContext({
      devUserId: fakeDevUserId(true, "dev-user-1"),
      supabase: null,
    });
    const { result } = renderHook(() => useAuth(), { wrapper: AuthProvider });

    expect(result.current.ready).toBe(true);
    expect(result.current.signedIn).toBe(true);
    expect(result.current.email).toBe("dev@localhost");
    expect(result.current.devBypassEnabled).toBe(true);
    expect(result.current.activeDevUserId).toBe("dev-user-1");
  });

  it("neither Supabase nor dev bypass configured: ready immediately, but signed OUT", async () => {
    const { AuthProvider, useAuth } = await loadAuthContext({
      devUserId: fakeDevUserId(false),
      supabase: null,
    });
    const { result } = renderHook(() => useAuth(), { wrapper: AuthProvider });

    expect(result.current.ready).toBe(true);
    expect(result.current.signedIn).toBe(false);
    expect(result.current.email).toBeNull();
    expect(result.current.devBypassEnabled).toBe(false);
  });

  it("Supabase configured with an existing session: ready flips true once getSession resolves, signed in", async () => {
    const client = fakeSupabase({ user: { email: "student@illinois.edu" } });
    const { AuthProvider, useAuth } = await loadAuthContext({
      devUserId: fakeDevUserId(false),
      supabase: client,
    });
    const { result } = renderHook(() => useAuth(), { wrapper: AuthProvider });

    // Starts not-ready — an async session check is genuinely pending.
    expect(result.current.ready).toBe(false);

    await waitFor(() => expect(result.current.ready).toBe(true));
    expect(result.current.signedIn).toBe(true);
    expect(result.current.email).toBe("student@illinois.edu");
  });

  it("Supabase configured with no session: ready flips true, signed out", async () => {
    const client = fakeSupabase(null);
    const { AuthProvider, useAuth } = await loadAuthContext({
      devUserId: fakeDevUserId(false),
      supabase: client,
    });
    const { result } = renderHook(() => useAuth(), { wrapper: AuthProvider });

    await waitFor(() => expect(result.current.ready).toBe(true));
    expect(result.current.signedIn).toBe(false);
    expect(result.current.email).toBeNull();
  });

  it("signOut clears signedIn when Supabase is configured", async () => {
    const client = fakeSupabase({ user: { email: "student@illinois.edu" } });
    const { AuthProvider, useAuth } = await loadAuthContext({
      devUserId: fakeDevUserId(false),
      supabase: client,
    });
    const { result } = renderHook(() => useAuth(), { wrapper: AuthProvider });
    await waitFor(() => expect(result.current.ready).toBe(true));

    await act(async () => {
      await result.current.signOut();
    });

    expect(client.auth.signOut).toHaveBeenCalledTimes(1);
    expect(result.current.signedIn).toBe(false);
  });

  it("switching the dev user updates activeDevUserId reactively", async () => {
    let onChange: () => void = () => {};
    const mock = fakeDevUserId(true, "dev-user-1");
    mock.subscribe.mockImplementation((fn: () => void) => {
      onChange = fn;
      return () => {};
    });
    const { AuthProvider, useAuth } = await loadAuthContext({ devUserId: mock, supabase: null });
    const { result } = renderHook(() => useAuth(), { wrapper: AuthProvider });

    expect(result.current.activeDevUserId).toBe("dev-user-1");
    mock.get.mockReturnValue("dev-user-2");
    act(() => onChange());
    expect(result.current.activeDevUserId).toBe("dev-user-2");
  });
});
