// EventSource is GET-only, so the chat stream is parsed manually from a fetch
// ReadableStream. Mirrors backend core/sse.py framing:
//   event: <type>\n
//   data: <json>\n\n
// Lines starting with ":" (e.g. ": ping") are heartbeats and are skipped.

import { sseEventSchema } from "./sseSchemas";
import type { SSEEvent } from "./types";

// Mirrors ApiError so callers can branch on `.code`; raised for both a
// pre-stream non-2xx response and an in-stream `error` frame.
export class SSEError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public body: Record<string, unknown> = {},
  ) {
    super(message);
  }
}

export function parseSSEChunk(buffer: string): { events: SSEEvent[]; rest: string } {
  const events: SSEEvent[] = [];
  const parts = buffer.split("\n\n");
  const rest = parts.pop() ?? "";
  for (const part of parts) {
    let type: string | null = null;
    let dataRaw = "";
    for (const line of part.split("\n")) {
      if (line.startsWith("event: ")) type = line.slice(7).trim();
      else if (line.startsWith("data: ")) dataRaw += line.slice(6);
      // lines starting with ":" are comments/heartbeats
    }
    if (!type) continue;
    let data: unknown = {};
    try {
      data = dataRaw ? JSON.parse(dataRaw) : {};
    } catch {
      /* falls through to schema validation below, which rejects it */
    }
    const parsed = sseEventSchema.safeParse({ type, data });
    if (!parsed.success) {
      console.error(`dropped malformed SSE frame (type="${type}")`, parsed.error.issues);
      continue;
    }
    events.push(parsed.data);
  }
  return { events, rest };
}

export async function streamSSE(
  path: string,
  body: unknown,
  headers: Record<string, string>,
  onEvent: (event: SSEEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(path, {
    method: "POST",
    headers,
    body: JSON.stringify(body),
    signal,
  });
  if (!res.ok || !res.body) {
    const data = (await res.json().catch(() => ({}))) as Record<string, unknown>;
    throw new SSEError(res.status, (data.error as string) ?? "http_error", (data.message as string) ?? `HTTP ${res.status}`, data);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const { events, rest } = parseSSEChunk(buffer);
    buffer = rest;
    for (const event of events) onEvent(event);
  }
}
