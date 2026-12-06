"use client";

import { useEffect, useRef } from "react";
import { useStore } from "@/store/useStore";

/**
 * Drives the bar-by-bar replay loop. Runs only when appMode === 'playground'
 * and playgroundReplay.isPlaying === true.
 */
export function usePlaygroundReplay() {
  const appMode = useStore((s) => s.appMode);
  const isPlaying = useStore((s) => s.playgroundReplay.isPlaying);
  const speed = useStore((s) => s.playgroundReplay.speed);
  const dataset = useStore((s) => s.activeDataset);
  const data = useStore((s) => dataset && s.datasetChartData[dataset]);
  const tickRef = useRef<number | null>(null);

  useEffect(() => {
    if (appMode === "playground") useStore.getState().syncReplayData();
  }, [appMode, dataset, data]);

  useEffect(() => {
    if (appMode !== "playground" || !isPlaying) {
      if (tickRef.current != null) {
        clearInterval(tickRef.current);
        tickRef.current = null;
      }
      return;
    }
    // Interval based on speed (base = 800ms per bar at 1x)
    const baseInterval = 800;
    const interval = speed >= 100 ? 0 : Math.max(10, baseInterval / speed);

    const tick = () => {
      const state = useStore.getState();
      const idx = state.playgroundReplay.currentBarIndex;
      const total = state.playgroundReplay.totalBars;
      if (idx >= total - 1) {
        state.setReplayPlaying(false);
        return;
      }
      state.advanceReplayBar();
    };

    if (interval === 0) {
      // Max speed: run via rAF
      let raf = 0;
      let running = true;
      const loop = () => {
        if (!running) return;
        tick();
        const st = useStore.getState();
        if (!st.playgroundReplay.isPlaying) return;
        raf = requestAnimationFrame(loop);
      };
      raf = requestAnimationFrame(loop);
      return () => {
        running = false;
        cancelAnimationFrame(raf);
      };
    }

    tickRef.current = window.setInterval(tick, interval);
    return () => {
      if (tickRef.current != null) {
        clearInterval(tickRef.current);
        tickRef.current = null;
      }
    };
  }, [appMode, isPlaying, speed]);

}
