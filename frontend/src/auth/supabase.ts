// supabase-js is AUTH ONLY — all data reads/writes go through the Django API.
// Dev mode: set VITE_DEV_USER_ID to bypass Supabase via the X-Dev-User-Id
// header (backend needs DJANGO_DEBUG=1 DEV_AUTH_BYPASS=1).

import { createClient, type SupabaseClient } from "@supabase/supabase-js";

const url = import.meta.env.VITE_SUPABASE_URL as string | undefined;
const anonKey = import.meta.env.VITE_SUPABASE_ANON_KEY as string | undefined;

export const DEV_USER_ID = (import.meta.env.VITE_DEV_USER_ID as string | undefined) || null;

export const supabase: SupabaseClient | null =
  url && anonKey ? createClient(url, anonKey) : null;

export async function getAccessToken(): Promise<string | null> {
  if (!supabase) return null;
  const { data } = await supabase.auth.getSession();
  return data.session?.access_token ?? null;
}
