// The chat pane: streaming transcript, tool chips, diff cards (1 card = 1
// undo), confirm cards, quick replies, PDF transcript drop.

import { useEffect, useRef, useState, type DragEvent } from "react";
import { GoHistory, GoPaperclip } from "react-icons/go";
import styled, { css } from "styled-components";

import { ApiError, api, uploadFile } from "../../api/client";
import type { CourseDetail } from "../../api/types";
import { usePlanStore } from "../../state/planStore";
import { useChatStore, type ChatEntry } from "../../state/chatStore";
import { formatCost } from "../../utils/formatCost";
import { summarizeOp } from "../../utils/opSummary";
import CourseDetailModal from "../board/CourseDetailModal";
import AssistantMarkdown from "./AssistantMarkdown";
import StagedDiff from "./StagedDiff";
import ThreadList from "./ThreadList";

interface TranscriptDraft {
  id: string;
  status: string;
  draft: {
    terms: Record<string, string[]>;
    unknown_codes: string[];
    warnings: string[];
  };
}

export default function ChatPane() {
  const { entries, quickReplies, streaming, send, stop, resolveConfirm, threadTitle, resuming, usage } =
    useChatStore();
  const { undo, plan } = usePlanStore();
  const markDiffUndone = useChatStore((s) => s.markDiffUndone);
  const pushError = useChatStore((s) => s.pushError);
  const [draft, setDraft] = useState("");
  const [historyOpen, setHistoryOpen] = useState(false);
  const [transcriptDraft, setTranscriptDraft] = useState<TranscriptDraft | null>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const [courseDetail, setCourseDetail] = useState<CourseDetail | null>(null);
  const dragDepth = useRef(0);
  const scrollRef = useRef<HTMLDivElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: "smooth" });
  }, [entries]);

  // opens the same detail modal as the board's own "view" action
  const handleCourseClick = async (code: string) => {
    try {
      const data = await api.get<CourseDetail>(`/api/catalog/courses/${encodeURIComponent(code)}`);
      setCourseDetail(data);
    } catch (e) {
      pushError(e instanceof ApiError ? e.message : `Couldn't load ${code}.`);
    }
  };

  const submit = (text: string) => {
    const trimmed = text.trim();
    if (!trimmed || streaming) return;
    setDraft("");
    void send(trimmed);
  };

  const onFile = async (file: File) => {
    setUploadError(null);
    if (file.type !== "application/pdf" && !file.name.toLowerCase().endsWith(".pdf")) {
      setUploadError("Only PDF transcripts are supported.");
      return;
    }
    setUploading(true);
    try {
      const result = await uploadFile<TranscriptDraft>("/api/transcripts", file);
      setTranscriptDraft(result);
      void send(
        `Here's my transcript (id ${result.id}). Walk me through confirming it.`,
        undefined,
        { name: file.name, kind: "pdf" },
      );
    } catch (e) {
      setUploadError(e instanceof ApiError ? e.message : "Couldn't upload that transcript — try again.");
    } finally {
      setUploading(false);
    }
  };

  // drop zone on the chat pane, not just the paperclip picker
  const onDragOver = (e: DragEvent) => {
    if (!e.dataTransfer.types.includes("Files")) return;
    e.preventDefault();
  };
  const onDragEnter = (e: DragEvent) => {
    if (!e.dataTransfer.types.includes("Files")) return;
    e.preventDefault();
    dragDepth.current += 1;
    setDragging(true);
  };
  const onDragLeave = (e: DragEvent) => {
    if (!e.dataTransfer.types.includes("Files")) return;
    e.preventDefault();
    dragDepth.current = Math.max(0, dragDepth.current - 1);
    if (dragDepth.current === 0) setDragging(false);
  };
  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    dragDepth.current = 0;
    setDragging(false);
    const file = e.dataTransfer.files?.[0];
    if (file) void onFile(file);
  };

  return (
    <Pane
      data-cy="chat-pane"
      onDragEnter={onDragEnter}
      onDragOver={onDragOver}
      onDragLeave={onDragLeave}
      onDrop={onDrop}
    >
      {dragging && (
        <DropOverlay>
          <span>Drop your transcript PDF to upload</span>
        </DropOverlay>
      )}
      <PaneHeader>
        <ThreadTitle>{threadTitle || "New conversation"}</ThreadTitle>
        <HistoryBtn
          onClick={() => setHistoryOpen(true)}
          title="Conversation history"
          aria-label="Conversation history"
          data-cy="thread-history"
        >
          <GoHistory />
        </HistoryBtn>
      </PaneHeader>
      {historyOpen && <ThreadList onClose={() => setHistoryOpen(false)} />}
      <Transcript ref={scrollRef} aria-live="polite" aria-relevant="additions" tabIndex={0}>
        {resuming && <Notice>Loading your conversation…</Notice>}
        {entries.length === 0 && !resuming && (
          <Welcome>
            <h3>Hi, I'm your planning advisor.</h3>
            <p>
              Tell me your major and when you want to graduate, drop in your
              transcript, or just ask "am I on track?" — I'll keep the board on
              the right in sync with everything we decide.
            </p>
          </Welcome>
        )}
        {entries.map((entry) => (
          <Entry
            key={entry.id}
            entry={entry}
            latestUndoableEventId={plan?.latest_undoable_event_id ?? null}
            onConfirm={resolveConfirm}
            onUndoDiff={(eventId) => {
              undo(eventId)
                .then(() => markDiffUndone(eventId))
                .catch((e: unknown) => {
                  const message =
                    e instanceof ApiError && e.code === "not_latest"
                      ? "Only the most recent change can be undone — undo that one first."
                      : e instanceof ApiError
                        ? e.message
                        : "Couldn't undo that change.";
                  pushError(message);
                });
            }}
            onRetry={(text) => void send(text)}
            onCourseClick={(code) => void handleCourseClick(code)}
            transcriptDraft={transcriptDraft}
          />
        ))}
      </Transcript>
      {courseDetail && <CourseDetailModal course={courseDetail} onClose={() => setCourseDetail(null)} />}
      {quickReplies.length > 0 && !streaming && (
        <QuickReplies>
          {quickReplies.map((reply) => (
            <QuickReply key={reply} onClick={() => submit(reply)}>
              {reply}
            </QuickReply>
          ))}
        </QuickReplies>
      )}
      {uploading && <TranscriptNote>Uploading and parsing your transcript…</TranscriptNote>}
      {uploadError && (
        <TranscriptError role="alert">
          {uploadError}
          <DismissBtn onClick={() => setUploadError(null)} aria-label="Dismiss">
            ×
          </DismissBtn>
        </TranscriptError>
      )}
      {transcriptDraft && (
        <TranscriptNote>
          Transcript parsed ({transcriptDraft.draft.warnings.length > 0 ? "with warnings" : "clean"}).
          Confirm the courses in chat before they're saved.
        </TranscriptNote>
      )}
      <Composer
        onSubmit={(e) => {
          e.preventDefault();
          submit(draft);
        }}
      >
        <AttachBtn
          type="button"
          onClick={() => fileRef.current?.click()}
          title="Upload transcript PDF"
          aria-label="Upload transcript PDF"
        >
          <GoPaperclip />
        </AttachBtn>
        <input
          ref={fileRef}
          type="file"
          accept="application/pdf"
          hidden
          data-cy="transcript-file-input"
          onChange={(e) => {
            const file = e.target.files?.[0];
            if (file) void onFile(file);
            e.target.value = "";
          }}
        />
        <Input
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          placeholder={streaming ? "Thinking…" : "Ask about your plan…"}
          disabled={streaming}
          data-cy="chat-input"
          aria-label="Message the advisor"
        />
        {streaming ? (
          <SendBtn type="button" onClick={stop}>
            Stop
          </SendBtn>
        ) : (
          <SendBtn type="submit" data-cy="chat-send">
            Send
          </SendBtn>
        )}
      </Composer>
      {/* running cost from message_end's usage — hidden on a fresh thread to avoid a meaningless $0.0000 */}
      {(usage.tokensIn > 0 || usage.tokensOut > 0) && (
        <UsageFooter data-cy="usage-footer">
          {usage.tokensIn.toLocaleString()} in / {usage.tokensOut.toLocaleString()} out tokens ·{" "}
          {formatCost(usage.costMillicents)}
        </UsageFooter>
      )}
    </Pane>
  );
}

function Entry({
  entry,
  latestUndoableEventId,
  onConfirm,
  onUndoDiff,
  onRetry,
  onCourseClick,
  transcriptDraft,
}: {
  entry: ChatEntry;
  latestUndoableEventId: number | null;
  onConfirm: (id: string, accept: boolean) => void;
  onUndoDiff: (eventId: number) => void;
  onRetry: (text: string) => void;
  onCourseClick: (code: string) => void;
  transcriptDraft: TranscriptDraft | null;
}) {
  switch (entry.kind) {
    case "user":
      // With an attachment, the card carries the "I uploaded X" meaning —
      // the auto-generated instruction text stays out of the transcript
      // (the agent still receives it; nothing to re-read here).
      return entry.attachment ? (
        <AttachmentChip data-cy="chat-attachment">
          <AttachmentIcon>📄</AttachmentIcon>
          <AttachmentName>{entry.attachment.name}</AttachmentName>
        </AttachmentChip>
      ) : (
        <UserBubble>{entry.text}</UserBubble>
      );
    case "assistant":
      return entry.text || entry.streaming ? (
        <AssistantBubble data-cy="assistant-message" $streaming={entry.streaming}>
          <AssistantMarkdown text={entry.text} onCourseClick={onCourseClick} />
        </AssistantBubble>
      ) : null;
    case "tool":
      return (
        <ToolChip $done={entry.done} $error={entry.isError} data-cy="tool-chip">
          {entry.done ? (entry.isError ? "✗" : "✓") : "⋯"} {entry.tool.replaceAll("_", " ")}
        </ToolChip>
      );
    case "diff": {
      const summary = entry.patch.ops.map(summarizeOp).slice(0, 6);
      return (
        <DiffCard data-cy="diff-card">
          <DiffTitle>Plan updated → v{entry.patch.plan_version}</DiffTitle>
          <ul>
            {summary.map((line, i) => (
              <li key={i}>{line}</li>
            ))}
            {entry.patch.ops.length > 6 && <li>… {entry.patch.ops.length - 6} more</li>}
          </ul>
          {entry.patch.violations.length > 0 && (
            <DiffWarnings>
              {entry.patch.violations.slice(0, 4).map((v, i) => (
                <li key={i}>{v.detail}</li>
              ))}
            </DiffWarnings>
          )}
          {entry.undone ? (
            <Undone>undone</Undone>
          ) : (
            <UndoBtn
              onClick={() => onUndoDiff(entry.patch.event_id)}
              disabled={entry.patch.event_id !== latestUndoableEventId}
              title={
                entry.patch.event_id !== latestUndoableEventId
                  ? "Only the most recent change can be undone"
                  : undefined
              }
              data-cy="diff-undo"
            >
              Undo
            </UndoBtn>
          )}
        </DiffCard>
      );
    }
    case "confirm": {
      // staged_diff carries no known/unknown flag itself — cross-reference
      // the fetched transcript draft (same transcript_id) to flag codes the
      // catalog doesn't recognize
      const stagedTranscriptId = entry.request.staged_diff.transcript_id;
      const unknownCodes =
        transcriptDraft && stagedTranscriptId === transcriptDraft.id
          ? new Set(transcriptDraft.draft.unknown_codes)
          : undefined;
      return (
        <ConfirmCard data-cy="confirm-card">
          <strong>Confirm this change?</strong>
          <p>{entry.request.impact_summary}</p>
          <StagedDiff stagedDiff={entry.request.staged_diff} unknownCodes={unknownCodes} />
          {entry.resolved ? (
            <Resolved>{entry.resolved}</Resolved>
          ) : (
            <ConfirmActions>
              <AcceptBtn onClick={() => onConfirm(entry.id, true)} data-cy="confirm-accept">
                Accept
              </AcceptBtn>
              <RejectBtn onClick={() => onConfirm(entry.id, false)} data-cy="confirm-reject">
                Reject
              </RejectBtn>
            </ConfirmActions>
          )}
        </ConfirmCard>
      );
    }
    case "error":
      return (
        <ErrorBubble role="alert">
          {entry.text}
          {entry.retry && (
            <RetryBtn onClick={() => onRetry(entry.retry!)} data-cy="error-retry">
              Try again
            </RetryBtn>
          )}
        </ErrorBubble>
      );
  }
}

const Pane = styled.div`
  position: relative;
  display: flex;
  flex-direction: column;
  height: 100%;
  border-right: 1px solid #e3e3e3;
  background: #fff;
`;

const PaneHeader = styled.div`
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 14px;
  border-bottom: 1px solid #eee;
`;

const ThreadTitle = styled.div`
  font-size: 13px;
  font-weight: 600;
  color: #333;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
`;

const HistoryBtn = styled.button`
  flex-shrink: 0;
  border: none;
  background: transparent;
  font-size: 16px;
  color: #777;
  cursor: pointer;
  display: grid;
  place-items: center;
  padding: 4px;
  border-radius: 4px;

  &:hover {
    background: #f2f2f2;
    color: #ff5f05;
  }
`;

const Notice = styled.div`
  color: #727272;
  font-size: 13px;
  text-align: center;
  padding: 8px 0;
`;

const DropOverlay = styled.div`
  position: absolute;
  inset: 0;
  z-index: 5;
  display: grid;
  place-items: center;
  background: rgba(255, 95, 5, 0.08);
  border: 2px dashed #ff5f05;
  border-radius: 6px;
  margin: 6px;
  pointer-events: none;

  span {
    background: #fff;
    color: #cc4c04;
    font-weight: 600;
    font-size: 14px;
    padding: 8px 16px;
    border-radius: 20px;
    box-shadow: 0 4px 14px rgba(0, 0, 0, 0.12);
  }
`;

const TranscriptError = styled.div`
  margin: 0 16px 8px;
  font-size: 12px;
  color: #b32222;
  background: #fdeaea;
  border-radius: 6px;
  padding: 6px 10px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
`;

const DismissBtn = styled.button`
  border: none;
  background: transparent;
  color: inherit;
  font-size: 16px;
  line-height: 1;
  cursor: pointer;
  padding: 0 2px;
`;

const Transcript = styled.div`
  flex: 1;
  overflow-y: auto;
  padding: 18px 16px;
  display: flex;
  flex-direction: column;
  gap: 10px;
`;

const Welcome = styled.div`
  color: #555;
  font-size: 14px;
  background: #f8f9fa;
  border-radius: 8px;
  padding: 16px;

  h3 {
    margin-bottom: 6px;
  }
  p {
    line-height: 1.5;
  }
`;

const UserBubble = styled.div`
  align-self: flex-end;
  background: #cc4c04;
  color: #fff;
  border-radius: 12px 12px 2px 12px;
  padding: 9px 13px;
  max-width: 85%;
  font-size: 14px;
  white-space: pre-wrap;
`;

const AttachmentChip = styled.div`
  align-self: flex-end;
  display: flex;
  align-items: center;
  gap: 8px;
  background: #fff;
  border: 1px solid #e3c8b5;
  border-radius: 10px;
  padding: 8px 12px;
  max-width: 85%;
`;

const AttachmentIcon = styled.span`
  font-size: 20px;
  line-height: 1;
`;

const AttachmentName = styled.span`
  font-size: 13px;
  font-weight: 600;
  color: #333;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
`;

const AssistantBubble = styled.div<{ $streaming?: boolean }>`
  align-self: flex-start;
  background: #f2f4f7;
  border-radius: 12px 12px 12px 2px;
  padding: 9px 13px;
  max-width: 92%;
  font-size: 14px;
  line-height: 1.5;

  /* collapse block-level margins from react-markdown so a one-line reply
     doesn't get extra padding; bubble padding handles first/last-child spacing */
  > *:first-child {
    margin-top: 0;
  }
  > *:last-child {
    margin-bottom: 0;
  }

  /* Cursor as a pseudo-element on the last block's own content, not a
     sibling after it — stays inline with the last line instead of
     dropping to a new line below the message. A thin bar (not a block
     glyph) drawn with CSS rather than a Unicode character, so it's a
     consistent shape across fonts. */
  ${(p) =>
    p.$streaming &&
    css`
      > *:last-child::after,
      &:empty::after {
        content: "";
        display: inline-block;
        width: 2px;
        height: 1em;
        margin-left: 3px;
        vertical-align: text-bottom;
        background: currentColor;
        animation: blink 1s step-start infinite;
      }
      @keyframes blink {
        50% {
          opacity: 0;
        }
      }
    `}
  p,
  ul,
  ol,
  blockquote,
  table {
    margin: 0.5em 0;
  }
  ul,
  ol {
    padding-left: 1.3em;
  }
  code {
    background: rgba(0, 0, 0, 0.06);
    border-radius: 3px;
    padding: 1px 4px;
    font-size: 0.9em;
  }
  pre {
    background: rgba(0, 0, 0, 0.06);
    border-radius: 6px;
    padding: 8px 10px;
    overflow-x: auto;

    code {
      background: none;
      padding: 0;
    }
  }
  table {
    border-collapse: collapse;
    font-size: 0.95em;
  }
  th,
  td {
    border: 1px solid #d7dbe0;
    padding: 3px 8px;
  }
  a {
    color: #1b6bd8;
  }
`;

const ToolChip = styled.div<{ $done: boolean; $error: boolean }>`
  align-self: flex-start;
  font-size: 12px;
  color: ${(p) => (p.$error ? "#b32222" : "#556")};
  background: ${(p) => (p.$error ? "#fdeaea" : "#eef1f6")};
  border-radius: 10px;
  padding: 3px 10px;
  opacity: ${(p) => (p.$done ? 0.75 : 1)};
`;

const DiffCard = styled.div`
  align-self: stretch;
  border: 1px solid #cfe0f5;
  background: #f4f8fe;
  border-radius: 8px;
  padding: 10px 12px;
  font-size: 13px;

  ul {
    margin: 6px 0 0 16px;
    padding: 0;
  }
`;

const DiffTitle = styled.div`
  font-weight: 600;
  color: #1b6bd8;
`;

const DiffWarnings = styled.ul`
  color: #9a5b00;
`;

const UndoBtn = styled.button`
  margin-top: 8px;
  border: 1px solid #1b6bd8;
  color: #1b6bd8;
  background: #fff;
  border-radius: 5px;
  padding: 4px 12px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  font-family: inherit;

  &:disabled {
    border-color: #ccc;
    color: #727272;
    cursor: not-allowed;
  }
`;

const Undone = styled.div`
  margin-top: 8px;
  color: #727272;
  font-size: 12px;
`;

const ConfirmCard = styled.div`
  align-self: stretch;
  border: 1px solid #f2d9b0;
  background: #fdf7ec;
  border-radius: 8px;
  padding: 12px;
  font-size: 13px;

  p {
    margin-top: 4px;
  }
`;

const ConfirmActions = styled.div`
  display: flex;
  gap: 10px;
  margin-top: 10px;
`;

const AcceptBtn = styled.button`
  background: #cc4c04;
  color: #fff;
  border: none;
  border-radius: 5px;
  padding: 6px 16px;
  font-weight: 600;
  font-size: 13px;
  cursor: pointer;
  font-family: inherit;
`;

const RejectBtn = styled(AcceptBtn)`
  background: #fff;
  color: #555;
  border: 1px solid #ccc;
`;

const Resolved = styled.div`
  margin-top: 8px;
  color: #727272;
  font-size: 12px;
  font-style: italic;
`;

const ErrorBubble = styled.div`
  align-self: stretch;
  background: #fdeaea;
  color: #b32222;
  border-radius: 8px;
  padding: 9px 13px;
  font-size: 13px;
`;

const RetryBtn = styled.button`
  display: block;
  margin-top: 6px;
  border: 1px solid #b32222;
  color: #b32222;
  background: #fff;
  border-radius: 5px;
  padding: 4px 12px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  font-family: inherit;
`;

const QuickReplies = styled.div`
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  padding: 0 16px 8px;
`;

const QuickReply = styled.button`
  border: 1px solid #1b6bd8;
  color: #1b6bd8;
  background: #fff;
  border-radius: 14px;
  padding: 5px 12px;
  font-size: 12px;
  cursor: pointer;
  font-family: inherit;

  &:hover {
    background: #f0f6ff;
  }
`;

const TranscriptNote = styled.div`
  margin: 0 16px 8px;
  font-size: 12px;
  color: #1b6bd8;
  background: #eef5ff;
  border-radius: 6px;
  padding: 6px 10px;
`;

const Composer = styled.form`
  display: flex;
  gap: 8px;
  padding: 12px 16px;
  border-top: 1px solid #e8e8e8;
`;

const AttachBtn = styled.button`
  border: none;
  background: transparent;
  font-size: 18px;
  color: #777;
  cursor: pointer;
  display: grid;
  place-items: center;
`;

const Input = styled.input`
  flex: 1;
  border: 1px solid #ccc;
  border-radius: 18px;
  padding: 9px 14px;
  font-size: 14px;
  font-family: inherit;
  outline: none;

  &:focus {
    border-color: #ff5f05;
    /* border-color alone is a weak focus indicator — pair with a visible ring */
    box-shadow: 0 0 0 2px rgba(255, 95, 5, 0.25);
  }
`;

const SendBtn = styled.button`
  background: #cc4c04;
  color: #fff;
  border: none;
  border-radius: 18px;
  padding: 9px 18px;
  font-weight: 600;
  font-size: 14px;
  cursor: pointer;
  font-family: inherit;
`;

const UsageFooter = styled.div`
  padding: 4px 16px 8px;
  font-size: 11px;
  color: #727272;
  text-align: right;
`;
