"""SSE event contract shared by the chat stream and the frontend client.

Wire format is standard text/event-stream:

    event: <type>\n
    data: <json>\n\n

Types: message_start | text_delta | tool_start | tool_result | plan_patch |
confirm_request | suggestions | message_end | error
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

EVENT_TYPES = {
    "message_start",
    "text_delta",
    "tool_start",
    "tool_result",
    "plan_patch",
    "confirm_request",
    "suggestions",
    "highlight",
    "message_end",
    "error",
}


@dataclass
class SSEEvent:
    type: str
    data: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.type not in EVENT_TYPES:
            raise ValueError(f"unknown SSE event type {self.type!r}")

    def encode(self) -> str:
        return f"event: {self.type}\ndata: {json.dumps(self.data, ensure_ascii=False)}\n\n"


def decode_stream(payload: str) -> list[SSEEvent]:
    """Parse a text/event-stream payload back into events (used by tests)."""
    events: list[SSEEvent] = []
    for chunk in payload.split("\n\n"):
        chunk = chunk.strip()
        if not chunk:
            continue
        etype, data = None, None
        for line in chunk.split("\n"):
            if line.startswith("event: "):
                etype = line[len("event: "):]
            elif line.startswith("data: "):
                data = json.loads(line[len("data: "):])
        if etype is not None:
            events.append(SSEEvent(type=etype, data=data or {}))
    return events
