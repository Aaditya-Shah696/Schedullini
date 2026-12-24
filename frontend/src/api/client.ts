// Fetch wrapper: attaches auth headers, raises typed ApiError on non-2xx.

import { demoSession } from "../auth/demo";
import { devUserId, getAccessToken } from "../auth/supabase";

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public body: Record<string, unknown> = {},
  ) {
    super(message);
  }
}

export async function authHeaders(): Promise<Record<string, string>> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const token = await getAccessToken();
  const demo = demoSession.get();
  if (demo) headers.Authorization = `Bearer ${demo}`;
  else if (token) headers.Authorization = `Bearer ${token}`;
  else if (devUserId.get()) headers["X-Dev-User-Id"] = devUserId.get()!;
  return headers;
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(path, {
    method,
    headers: await authHeaders(),
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await res.text();
  let data: Record<string, unknown> = {};
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    /* non-JSON error body */
  }
  if (!res.ok) {
    if (res.status === 401) demoSession.end(); // sample students expire after a day
    throw new ApiError(
      res.status,
      (data.error as string) ?? "http_error",
      (data.message as string) ?? `HTTP ${res.status}`,
      data,
    );
  }
  return data as T;
}

export const api = {
  get: <T>(path: string) => request<T>("GET", path),
  post: <T>(path: string, body?: unknown) => request<T>("POST", path, body),
};

export async function uploadFile<T>(path: string, file: File): Promise<T> {
  const headers = await authHeaders();
  delete headers["Content-Type"]; // browser sets multipart boundary
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(path, { method: "POST", headers, body: form });
  const data = (await res.json().catch(() => ({}))) as Record<string, unknown>;
  if (!res.ok) {
    throw new ApiError(res.status, (data.error as string) ?? "http_error", (data.message as string) ?? "upload failed", data);
  }
  return data as T;
}
