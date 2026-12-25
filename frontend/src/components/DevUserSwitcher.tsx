// Dev-bypass only: lets you switch which backend profile you're testing as
// without a rebuild. Switching reloads the page — plan/chat state is keyed
// globally in local storage and the store, not per-user.
import { useEffect, useRef, useState, type RefObject } from "react";
import styled from "styled-components";

import { useAuth } from "../auth/AuthContext";
import { devUserId, isLocalApp } from "../auth/supabase";
import { useModalBehavior } from "../hooks/useModalBehavior";

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export default function DevUserSwitcher() {
  const { devBypassEnabled, activeDevUserId } = useAuth();
  const [open, setOpen] = useState(false);
  const wrapRef = useRef<HTMLDivElement>(null);

  if (!devBypassEnabled || isLocalApp) return null;

  return (
    <Wrap ref={wrapRef}>
      <Toggle onClick={() => setOpen((v) => !v)} data-cy="dev-user-switcher-toggle" title="Switch test user (dev only)">
        👤 {activeDevUserId?.slice(0, 8) ?? "dev"}
      </Toggle>
      {open && (
        <SwitcherPanel activeDevUserId={activeDevUserId} wrapRef={wrapRef} onClose={() => setOpen(false)} />
      )}
    </Wrap>
  );
}

function SwitcherPanel({
  activeDevUserId,
  wrapRef,
  onClose,
}: {
  activeDevUserId: string | null;
  wrapRef: RefObject<HTMLDivElement | null>;
  onClose: () => void;
}) {
  const panelRef = useRef<HTMLDivElement>(null);
  const [pasted, setPasted] = useState("");
  const [error, setError] = useState<string | null>(null);
  useModalBehavior(panelRef, onClose);

  // Outside click closes too — this is a popover, not a blocking dialog.
  useEffect(() => {
    function handlePointerDown(e: MouseEvent) {
      if (!wrapRef.current?.contains(e.target as Node)) onClose();
    }
    document.addEventListener("mousedown", handlePointerDown);
    return () => document.removeEventListener("mousedown", handlePointerDown);
  }, [wrapRef, onClose]);

  const switchTo = (id: string) => {
    const trimmed = id.trim();
    if (!UUID_RE.test(trimmed)) {
      setError("Not a valid UUID.");
      return;
    }
    devUserId.set(trimmed);
    window.location.reload();
  };

  const history = devUserId.history().filter((id) => id !== activeDevUserId);

  return (
    <Panel ref={panelRef} data-cy="dev-user-switcher-panel">
      <PanelTitle>Test as a different user</PanelTitle>
      <Row>
        <Input
          placeholder="Paste a user UUID…"
          value={pasted}
          onChange={(e) => {
            setPasted(e.target.value);
            setError(null);
          }}
          onKeyDown={(e) => e.key === "Enter" && switchTo(pasted)}
        />
        <SmallBtn onClick={() => switchTo(pasted)}>Switch</SmallBtn>
      </Row>
      {error && <ErrorText>{error}</ErrorText>}
      <NewUserBtn onClick={() => switchTo(crypto.randomUUID())}>+ New test user</NewUserBtn>
      {history.length > 0 && (
        <>
          <PanelTitle>Recent</PanelTitle>
          <HistoryList>
            {history.map((id) => (
              <HistoryItem key={id} onClick={() => switchTo(id)}>
                {id}
              </HistoryItem>
            ))}
          </HistoryList>
        </>
      )}
    </Panel>
  );
}

const Wrap = styled.div`
  position: relative;
`;

const Toggle = styled.button`
  border: 1px solid #ddd;
  background: #fff;
  border-radius: 5px;
  padding: 3px 9px;
  font-size: 12px;
  font-family: inherit;
  color: #666;
  cursor: pointer;

  &:hover {
    border-color: #cc4c04;
    color: #cc4c04;
  }
`;

const Panel = styled.div`
  position: absolute;
  top: calc(100% + 6px);
  right: 0;
  width: 280px;
  background: #fff;
  border: 1px solid #ddd;
  border-radius: 8px;
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.12);
  padding: 12px;
  z-index: 20;
  display: flex;
  flex-direction: column;
  gap: 8px;
`;

const PanelTitle = styled.div`
  font-size: 11px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.02em;
  color: #999;
  margin-top: 4px;

  &:first-child {
    margin-top: 0;
  }
`;

const Row = styled.div`
  display: flex;
  gap: 6px;
`;

const Input = styled.input`
  flex: 1;
  min-width: 0;
  border: 1px solid #ddd;
  border-radius: 5px;
  padding: 5px 8px;
  font-size: 12px;
  font-family: inherit;
`;

const SmallBtn = styled.button`
  border: none;
  background: #cc4c04;
  color: #fff;
  border-radius: 5px;
  padding: 5px 10px;
  font-size: 12px;
  font-family: inherit;
  cursor: pointer;
  white-space: nowrap;

  &:hover {
    background: #b34400;
  }
`;

const NewUserBtn = styled.button`
  border: 1px dashed #ccc;
  background: none;
  border-radius: 5px;
  padding: 6px 10px;
  font-size: 12px;
  font-family: inherit;
  color: #555;
  cursor: pointer;
  text-align: left;

  &:hover {
    border-color: #cc4c04;
    color: #cc4c04;
  }
`;

const HistoryList = styled.div`
  display: flex;
  flex-direction: column;
  gap: 2px;
  max-height: 140px;
  overflow-y: auto;
`;

const HistoryItem = styled.button`
  border: none;
  background: none;
  font-family: monospace;
  font-size: 11px;
  color: #555;
  padding: 4px 6px;
  border-radius: 4px;
  cursor: pointer;
  text-align: left;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;

  &:hover {
    background: #f2f4f7;
    color: #cc4c04;
  }
`;

const ErrorText = styled.div`
  font-size: 11px;
  color: #b32222;
`;
