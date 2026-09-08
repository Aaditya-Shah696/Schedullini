// Recent-threads drawer: resume a past conversation or start a new one
// (backed by GET /api/chat/threads).

import { useEffect, useRef, useState } from "react";
import styled from "styled-components";

import { api } from "../../api/client";
import type { ThreadSummary } from "../../api/types";
import { useModalBehavior } from "../../hooks/useModalBehavior";
import { useChatStore } from "../../state/chatStore";

export default function ThreadList({ onClose }: { onClose: () => void }) {
  const [threads, setThreads] = useState<ThreadSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const currentThreadId = useChatStore((s) => s.threadId);
  const switchThread = useChatStore((s) => s.switchThread);
  const reset = useChatStore((s) => s.reset);
  const drawerRef = useRef<HTMLDivElement>(null);
  useModalBehavior(drawerRef, onClose);

  useEffect(() => {
    let cancelled = false;
    api
      .get<{ threads: ThreadSummary[] }>("/api/chat/threads")
      .then((data) => {
        if (!cancelled) setThreads(data.threads);
      })
      .catch(() => {
        if (!cancelled) setError("Couldn't load your conversations.");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <Overlay onClick={onClose}>
      <Drawer
        ref={drawerRef}
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-label="Conversation history"
        tabIndex={-1}
      >
        <Header>
          <h3>Conversations</h3>
          <CloseBtn onClick={onClose} aria-label="Close">
            ×
          </CloseBtn>
        </Header>
        <NewBtn
          onClick={() => {
            reset();
            onClose();
          }}
          data-cy="new-conversation"
        >
          + New conversation
        </NewBtn>
        {error && <Notice>{error}</Notice>}
        {threads === null && !error && <Notice>Loading…</Notice>}
        {threads?.length === 0 && <Notice>No conversations yet.</Notice>}
        <List>
          {threads?.map((t) => (
            <Item key={t.id}>
              <ItemBtn
                $active={t.id === currentThreadId}
                onClick={() => {
                  void switchThread(t.id);
                  onClose();
                }}
                data-cy="thread-item"
              >
                <ItemTitle>{t.title || "New conversation"}</ItemTitle>
                <ItemDate>{new Date(t.updated_at).toLocaleString()}</ItemDate>
              </ItemBtn>
            </Item>
          ))}
        </List>
      </Drawer>
    </Overlay>
  );
}

const Overlay = styled.div`
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.25);
  z-index: 50;
  display: flex;
  justify-content: flex-start;
`;

const Drawer = styled.div`
  width: 300px;
  max-width: 85vw;
  height: 100%;
  background: #fff;
  box-shadow: 4px 0 20px rgba(0, 0, 0, 0.15);
  display: flex;
  flex-direction: column;
  padding: 16px;
  gap: 10px;
  overflow-y: auto;
`;

const Header = styled.div`
  display: flex;
  align-items: center;
  justify-content: space-between;

  h3 {
    font-size: 15px;
    margin: 0;
  }
`;

const CloseBtn = styled.button`
  border: none;
  background: transparent;
  font-size: 20px;
  line-height: 1;
  cursor: pointer;
  color: #666;
  padding: 2px 6px;
`;

const NewBtn = styled.button`
  border: 1px solid #ff5f05;
  color: #cc4c04;
  background: #fff;
  border-radius: 6px;
  padding: 8px 12px;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  font-family: inherit;
  text-align: left;

  &:hover {
    background: #fff5ee;
  }
`;

const Notice = styled.div.attrs({ role: "status" })`
  color: #727272;
  font-size: 13px;
  padding: 8px 0;
`;

const List = styled.ul`
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
`;

const Item = styled.li``;

const ItemBtn = styled.button<{ $active: boolean }>`
  width: 100%;
  text-align: left;
  border: none;
  background: ${(p) => (p.$active ? "#fff0e6" : "transparent")};
  border-radius: 6px;
  padding: 8px 10px;
  cursor: pointer;
  font-family: inherit;
  display: flex;
  flex-direction: column;
  gap: 2px;

  &:hover {
    background: #f5f5f5;
  }
`;

const ItemTitle = styled.span`
  font-size: 13px;
  color: #222;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
`;

const ItemDate = styled.span`
  font-size: 11px;
  color: #727272;
`;
