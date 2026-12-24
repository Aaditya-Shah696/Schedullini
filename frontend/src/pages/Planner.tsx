// The split-pane planner: chat left (~420px, collapsible), board + live
// requirements sidebar right. Mobile: tab switcher.

import { useEffect, useRef, useState } from "react";
import { GoSidebarCollapse, GoSidebarExpand } from "react-icons/go";
import { Link, useNavigate } from "react-router-dom";
import generatePDF from "react-to-pdf";
import styled from "styled-components";

import ToggleSwitch from "../components/ToggleSwitch";
import DemoPanel from "../components/DemoPanel";
import DevUserSwitcher from "../components/DevUserSwitcher";
import Board from "../components/board/Board";
import ChatPane from "../components/chat/ChatPane";
import RequirementsSidebar from "../components/sidebar/RequirementsSidebar";
import { useAuth } from "../auth/AuthContext";
import { api } from "../api/client";
import { usePlanStore } from "../state/planStore";
import { useChatStore } from "../state/chatStore";

export default function Planner() {
  const { email, signOut, isDemo } = useAuth();
  const navigate = useNavigate();
  const leave = () => {
    // home, not the sign-in page the route guard falls back to
    void signOut().then(() => isDemo && navigate("/", { replace: true }));
  };
  const { fetchPlan, fetchProgress } = usePlanStore();
  const resumeThread = useChatStore((s) => s.resumeThread);
  const [chatOpen, setChatOpen] = useState(true);
  const [showReqs, setShowReqs] = useState(false);
  const [mobileTab, setMobileTab] = useState<"chat" | "board">("board");
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);
  // exported region: sidebar summary + board together
  const exportRef = useRef<HTMLDivElement>(null);

  const handleExport = async () => {
    setExporting(true);
    setExportError(null);
    try {
      await generatePDF(exportRef, { filename: "schedullini-plan.pdf" });
    } catch {
      setExportError("Couldn't generate the PDF — try again.");
    } finally {
      setExporting(false);
    }
  };

  useEffect(() => {
    void fetchPlan();
    void fetchProgress();
    // resumes the last conversation for this user, keyed by backend user_id
    // (not email — stable, and what threads are scoped to). Zustand actions
    // are referentially stable, so this only runs once per mount.
    if (isDemo) return; // no chat in the demo
    void api.get<{ user_id: string }>("/api/me").then((me) => resumeThread(me.user_id));
  }, [fetchPlan, fetchProgress, resumeThread, isDemo]);

  return (
    <Shell>
      <TopBar>
        <Brand to="/">Schedullini</Brand>
        <CollapseBtn
          onClick={() => setChatOpen((v) => !v)}
          title="Toggle chat"
          aria-label={chatOpen ? "Collapse chat" : "Expand chat"}
        >
          {chatOpen ? <GoSidebarCollapse /> : <GoSidebarExpand />}
        </CollapseBtn>
        <MobileTabs>
          <MobileTab
            $active={mobileTab === "chat"}
            onClick={() => setMobileTab("chat")}
            data-cy="mobile-tab-chat"
            aria-pressed={mobileTab === "chat"}
          >
            {isDemo ? "About" : "Chat"}
          </MobileTab>
          <MobileTab
            $active={mobileTab === "board"}
            onClick={() => setMobileTab("board")}
            data-cy="mobile-tab-board"
            aria-pressed={mobileTab === "board"}
          >
            Board
          </MobileTab>
        </MobileTabs>
        <Account>
          {!isDemo && <DevUserSwitcher />}
          <span>{email}</span>
          <SignOut onClick={leave}>{isDemo ? "Exit demo" : "Sign out"}</SignOut>
        </Account>
      </TopBar>
      <Body>
        <ChatColumn $open={chatOpen} $mobileActive={mobileTab === "chat"}>
          {isDemo ? <DemoPanel /> : <ChatPane />}
        </ChatColumn>
        <BoardColumn $mobileActive={mobileTab === "board"}>
          <ExportRegion ref={exportRef}>
            <SideStack>
              <ToggleSwitch show={showReqs} message="Requirements" setShow={setShowReqs} />
              <RequirementsSidebar />
            </SideStack>
            <BoardScroll tabIndex={0}>
              <Board
                showReqs={showReqs}
                onExport={() => void handleExport()}
                exporting={exporting}
              />
            </BoardScroll>
          </ExportRegion>
        </BoardColumn>
        {exportError && (
          <ExportErrorToast role="alert" data-cy="export-error">
            {exportError}
          </ExportErrorToast>
        )}
      </Body>
    </Shell>
  );
}

const Shell = styled.div`
  display: flex;
  flex-direction: column;
  height: 100vh;
`;

const TopBar = styled.header`
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 10px 18px;
  border-bottom: 1px solid #e3e3e3;
`;

const Brand = styled(Link)`
  font-weight: 700;
  font-size: 18px;
  color: #cc4c04;
  text-decoration: none;
`;

const CollapseBtn = styled.button`
  border: none;
  background: transparent;
  font-size: 18px;
  cursor: pointer;
  color: #555;
  display: grid;
  place-items: center;

  @media (max-width: 900px) {
    display: none;
  }
`;

const MobileTabs = styled.div`
  display: none;
  gap: 6px;

  @media (max-width: 900px) {
    display: flex;
  }
`;

const MobileTab = styled.button<{ $active: boolean }>`
  border: 1px solid ${(p) => (p.$active ? "#cc4c04" : "#ccc")};
  color: ${(p) => (p.$active ? "#fff" : "#555")};
  background: ${(p) => (p.$active ? "#cc4c04" : "#fff")};
  border-radius: 5px;
  padding: 5px 14px;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  font-family: inherit;
`;

const Account = styled.div`
  margin-left: auto;
  display: flex;
  gap: 12px;
  align-items: center;
  font-size: 13px;
  color: #666;

  @media (max-width: 900px) {
    > span {
      display: none;
    }
    button {
      white-space: nowrap;
    }
  }
`;

const SignOut = styled.button`
  border: none;
  background: transparent;
  color: #cc4c04;
  font-size: 13px;
  cursor: pointer;
  font-family: inherit;
`;

const Body = styled.div`
  display: flex;
  flex: 1;
  min-height: 0;
`;

const ChatColumn = styled.div<{ $open: boolean; $mobileActive: boolean }>`
  width: ${(p) => (p.$open ? "420px" : "0")};
  min-width: ${(p) => (p.$open ? "420px" : "0")};
  overflow: hidden;
  transition: width 200ms ease, min-width 200ms ease;

  @media (max-width: 900px) {
    display: ${(p) => (p.$mobileActive ? "block" : "none")};
    width: 100%;
    min-width: 0;
  }
`;

const BoardColumn = styled.div<{ $mobileActive: boolean }>`
  flex: 1;
  min-width: 0;
  display: flex;
  overflow: hidden;

  @media (max-width: 900px) {
    display: ${(p) => (p.$mobileActive ? "flex" : "none")};
  }
`;

// PDF export region (sidebar + board) is a plain wrapper, not BoardColumn
// itself — BoardColumn's mobile display:none would make html2canvas capture nothing
const ExportRegion = styled.div`
  flex: 1;
  min-width: 0;
  display: flex;
  gap: 18px;
  padding: 18px;
  overflow: hidden;

  @media (max-width: 900px) {
    flex-direction: column;
    overflow: auto;
  }
`;

const ExportErrorToast = styled.div`
  position: fixed;
  bottom: 20px;
  right: 20px;
  background: #fdeaea;
  color: #b32222;
  border: 1px solid #f2c4c4;
  border-radius: 5px;
  padding: 10px 14px;
  font-size: 13px;
  box-shadow: 0 4px 14px rgba(0, 0, 0, 0.12);
`;

const SideStack = styled.div`
  width: 250px;
  min-width: 250px;
  display: flex;
  flex-direction: column;
  gap: 12px;

  @media (max-width: 900px) {
    width: 100%;
  }
`;

const BoardScroll = styled.div`
  flex: 1;
  overflow-y: auto;
  min-width: 0;
`;
