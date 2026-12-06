"use client";

import { useEffect, useRef, useState, useCallback } from "react";
import { TopBar } from "@/components/TopBar";
import { LeftSidebar } from "@/components/LeftSidebar";
import { RightSidebar } from "@/components/RightSidebar";
import { BottomPanel } from "@/components/BottomPanel";
import { Canvas } from "@/components/canvas/Canvas";
import { DrawingToolbar } from "@/components/DrawingToolbar";
import { TimeframeSelector } from "@/components/TimeframeSelector";
import { PlaygroundControls } from "@/components/playground/PlaygroundControls";
// DAGCanvas is now rendered by the Swarm Intelligence skill's DAGGraphTab
// bottom-panel component instead of directly in page.tsx.
import { useStore } from "@/store/useStore";
import { usePlaygroundReplay } from "@/hooks/usePlaygroundReplay";

export default function Home() {
  const appMode = useStore((s) => s.appMode);
  const hydrateConversations = useStore((s) => s.hydrateConversations);

  // Drive the replay loop
  usePlaygroundReplay();

  // Hydrate conversations from localStorage on mount (creates a fresh one
  // on first visit). This restores chat history + per-conversation state
  // like script, pattern matches, backtest results.
  useEffect(() => {
    hydrateConversations();
  }, [hydrateConversations]);

  const rootRef = useRef<HTMLDivElement>(null);
  const [sidebarWidth, setSidebarWidth] = useState(320);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [leftSidebarWidth, setLeftSidebarWidth] = useState(240);
  const [leftSidebarCollapsed, setLeftSidebarCollapsed] = useState(false);
  const [isNarrow, setIsNarrow] = useState(false);
  // showDAG removed — DAG now lives in the Swarm Intelligence skill's bottom-panel tab
  const sidebarDrag = useRef({ active: false, startX: 0, startW: 0 });
  const leftSidebarDrag = useRef({ active: false, startX: 0, startW: 0 });

  useEffect(() => {
    const query = window.matchMedia("(max-width: 899px)");
    const checkWidth = () => {
      setIsNarrow(query.matches);
      if (query.matches) {
        setSidebarCollapsed(true);
        setLeftSidebarCollapsed(true);
      }
    };
    checkWidth();
    query.addEventListener("change", checkWidth);
    return () => query.removeEventListener("change", checkWidth);
  }, []);

  const onSidebarResizeStart = useCallback((e: React.MouseEvent) => {
    e.preventDefault();
    sidebarDrag.current = { active: true, startX: e.clientX, startW: sidebarWidth };

    const onMove = (ev: MouseEvent) => {
      if (!sidebarDrag.current.active) return;
      const dx = sidebarDrag.current.startX - ev.clientX;
      const newW = Math.max(240, Math.min(600, sidebarDrag.current.startW + dx));
      setSidebarWidth(newW);
      window.dispatchEvent(new Event("resize"));
    };
    const onUp = () => {
      sidebarDrag.current.active = false;
      document.removeEventListener("mousemove", onMove);
      document.removeEventListener("mouseup", onUp);
    };
    document.addEventListener("mousemove", onMove);
    document.addEventListener("mouseup", onUp);
  }, [sidebarWidth]);

  const onLeftSidebarResizeStart = useCallback((e: React.MouseEvent) => {
    e.preventDefault();
    leftSidebarDrag.current = { active: true, startX: e.clientX, startW: leftSidebarWidth };

    const onMove = (ev: MouseEvent) => {
      if (!leftSidebarDrag.current.active) return;
      const dx = ev.clientX - leftSidebarDrag.current.startX;
      const newW = Math.max(180, Math.min(420, leftSidebarDrag.current.startW + dx));
      setLeftSidebarWidth(newW);
      window.dispatchEvent(new Event("resize"));
    };
    const onUp = () => {
      leftSidebarDrag.current.active = false;
      document.removeEventListener("mousemove", onMove);
      document.removeEventListener("mouseup", onUp);
    };
    document.addEventListener("mousemove", onMove);
    document.addEventListener("mouseup", onUp);
  }, [leftSidebarWidth]);

  // Prevent browser from scrolling the overflow-hidden container
  useEffect(() => {
    const el = rootRef.current;
    if (!el) return;
    el.scrollTop = 0;
    el.scrollLeft = 0;
    const handler = () => { el.scrollTop = 0; el.scrollLeft = 0; };
    el.addEventListener("scroll", handler);
    return () => el.removeEventListener("scroll", handler);
  }, []);

  const toggleSidebar = () => {
    setSidebarCollapsed((v) => !v);
    requestAnimationFrame(() => window.dispatchEvent(new Event("resize")));
  };

  const effectiveSidebarWidth = sidebarCollapsed ? 0 : sidebarWidth;

  return (
    <div ref={rootRef} className="flex h-screen overflow-hidden relative" style={{ background: "var(--bg)", height: "100dvh" }}>
      {/* Left sidebar becomes a drawer on narrow screens. */}
      {isNarrow && !leftSidebarCollapsed && (
        <div className="absolute inset-0 z-30 bg-black/50" onClick={() => setLeftSidebarCollapsed(true)} />
      )}
      <div className="shrink-0" style={{ width: isNarrow ? 44 : leftSidebarCollapsed ? 44 : leftSidebarWidth }}>
        <div
          className={`flex h-full transition-[width] duration-200 ease-out ${
            isNarrow && !leftSidebarCollapsed ? "absolute left-0 top-0 z-40 shadow-2xl" : ""
          }`}
          style={{ width: leftSidebarCollapsed ? 44 : `min(${leftSidebarWidth}px, 100vw)` }}
        >
          <div className="flex-1 min-w-0 overflow-hidden">
            <LeftSidebar collapsed={leftSidebarCollapsed} onToggle={() => {
              if (isNarrow) setSidebarCollapsed(true);
              setLeftSidebarCollapsed(!leftSidebarCollapsed);
            }} />
          </div>
          {!leftSidebarCollapsed && !isNarrow && (
            <div
              onMouseDown={onLeftSidebarResizeStart}
              className="w-1 cursor-ew-resize hover:bg-[var(--accent)] transition-colors shrink-0"
              style={{ borderRight: "1px solid var(--border)" }}
            />
          )}
        </div>
      </div>

      {/* Center Content */}
      <div className="flex flex-1 flex-col min-w-0">
        {/* Top Bar */}
        <TopBar onToggleSidebar={() => {
          if (isNarrow) setLeftSidebarCollapsed(true);
          toggleSidebar();
        }} sidebarCollapsed={sidebarCollapsed} />

        {/* Timeframe selector */}
        <TimeframeSelector />

        {/* Playground replay controls (playground mode only) */}
        {appMode === "playground" && <PlaygroundControls />}

        {/* Main content area: DrawingToolbar + Canvas (freeform workspace).
            The Canvas hosts N floating ChartWindows — each with its own
            dataset, draggable title bar, resizable corners, and an X button
            to close. This replaces the single-slot <Chart /> from earlier
            versions so the main area is a true workspace, not one fixed
            chart. */}
        <div className="flex flex-1 min-h-0">
          <DrawingToolbar />
          <div className="flex-1 min-h-0">
            <Canvas />
          </div>
        </div>

        {/* Bottom Panel - collapsible, contextual by mode */}
        <BottomPanel />
      </div>

      {/* Backdrop for sidebar overlay on narrow screens */}
      {isNarrow && !sidebarCollapsed && (
        <div
          onClick={toggleSidebar}
          className="absolute inset-0 z-30 transition-opacity"
          style={{ background: "rgba(0,0,0,0.5)" }}
        />
      )}

      {/* Right Sidebar with resize handle */}
      <div
        className={`flex shrink-0 transition-[width] duration-200 ease-out ${
          isNarrow ? "absolute right-0 top-0 h-full z-40 shadow-2xl" : ""
        }`}
        style={{
          width: `min(${effectiveSidebarWidth}px, 100vw)`,
          background: "var(--surface)",
        }}
      >
        {!sidebarCollapsed && !isNarrow && (
          <div
            onMouseDown={onSidebarResizeStart}
            className="w-1 cursor-ew-resize hover:bg-[var(--accent)] transition-colors shrink-0"
          />
        )}
        {!sidebarCollapsed && (
          <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
            {isNarrow && (
              <button
                type="button"
                onClick={toggleSidebar}
                className="shrink-0 self-end px-3 py-2 text-xs text-[var(--text-secondary)]"
              >
                Close sidebar
              </button>
            )}
            <div className="min-h-0 flex-1 overflow-hidden">
              <RightSidebar />
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
