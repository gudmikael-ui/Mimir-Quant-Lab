"use client";

import { useEffect, useState } from "react";
import { hasPrivateApiAccess, listQuoteFeeds, loadQuoteBars } from "@/lib/api";
import type { QuoteFeed } from "@/types";
import { useStore } from "@/store/useStore";
import { FileUpload } from "./FileUpload";

interface Props {
  open: boolean;
  onClose: () => void;
}

export function DatasetsModal({ open, onClose }: Props) {
  const datasets = useStore((s) => s.datasets);
  const activeDataset = useStore((s) => s.activeDataset);
  const setActiveDataset = useStore((s) => s.setActiveDataset);

  const [feeds, setFeeds] = useState<QuoteFeed[]>([]);
  const [timeframe, setTimeframe] = useState("1m");
  const [session, setSession] = useState("all");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const unlocked = hasPrivateApiAccess();

  useEffect(() => {
    if (!open || !unlocked) return;
    let cancelled = false;
    listQuoteFeeds()
      .then((result) => { if (!cancelled) { setFeeds(result); setError(""); } })
      .catch((failure: Error) => { if (!cancelled) setError(failure.message); });
    return () => { cancelled = true; };
  }, [open, unlocked]);

  async function showFeed(feed: QuoteFeed) {
    setPending(true);
    setError("");
    try {
      const result = await loadQuoteBars(feed.id, timeframe, session);
      if (!result.bars.length) {
        setError(result.warnings.join(" ") || "No quotes match those settings.");
        return;
      }
      const quoteData = { ...result.dataset, timeframe: result.timeframe, session: result.session, warnings: result.warnings };
      const id = `${feed.id}-${quoteData.dataset_sha256}-${result.timeframe}-${result.session}`;
      const state = useStore.getState();
      if (state.datasets.some((item) => item.id === id)) {
        state.setActiveDataset(id);
      } else {
        state.addDataset({
          id,
          name: `XAUUSD · ${feed.venue} (bid)`,
          metadata: {
            symbol: "XAUUSD",
            rows: result.bars.length,
            startDate: new Date(Number(result.bars[0].time) * 1000).toISOString(),
            endDate: new Date(Number(result.bars.at(-1)!.time) * 1000).toISOString(),
            nativeTimeframe: result.timeframe,
            chartTimeframe: result.timeframe,
            quoteData,
          },
        }, result.bars, result.bars);
      }
      onClose();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not open imported quotes.");
    } finally {
      setPending(false);
    }
  }

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-6"
      style={{ background: "rgba(0,0,0,0.6)", backdropFilter: "blur(4px)" }}
      onClick={onClose}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-md rounded-xl shadow-2xl flex flex-col max-h-[80vh]"
        style={{ background: "var(--surface)", border: "1px solid var(--border)" }}
      >
        {/* Header */}
        <div className="flex items-center justify-between px-4 py-3 shrink-0" style={{ borderBottom: "1px solid var(--border)" }}>
          <h2 className="text-[13px] font-bold" style={{ color: "var(--text-primary)" }}>
            Datasets
          </h2>
          <button
            onClick={onClose}
            className="rounded p-1 transition-colors hover:bg-[var(--surface-2)]"
            style={{ color: "var(--text-tertiary)" }}
          >
            <svg className="h-4 w-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
              <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-4 space-y-3">
          {/* Upload */}
          <div>
            <div className="text-[9px] font-semibold uppercase tracking-wide mb-2" style={{ color: "var(--text-muted)" }}>
              Upload CSV
            </div>
            <FileUpload />
          </div>

          <section className="space-y-2 text-xs text-[var(--text-secondary)]">
            <h3 className="font-semibold text-[var(--text-primary)]">XAUUSD quote library</h3>
            {!unlocked ? <p>Unlock API to view imported feeds.</p> : feeds.length === 0 ? (
              <p>No imported feeds. The workspace owner can import authorized quotes with the market-data CLI.</p>
            ) : (
              <>
                <div className="flex flex-wrap items-center gap-2">
                  <label>Timeframe{" "}
                    <select value={timeframe} onChange={(event) => setTimeframe(event.target.value)}
                      className="rounded border border-[var(--border)] bg-[var(--surface)] p-1 text-base sm:text-xs">
                      {["1m", "5m", "15m", "30m", "1h", "4h", "1d"].map((frame) =>
                        <option key={frame}>{frame}</option>)}
                    </select>
                  </label>
                  <label>Session{" "}
                    <select value={session} onChange={(event) => setSession(event.target.value)}
                      className="rounded border border-[var(--border)] bg-[var(--surface)] p-1 text-base sm:text-xs">
                      <option value="all">All</option>
                      <option value="london">London</option>
                      <option value="new-york">New York</option>
                    </select>
                  </label>
                </div>
                <p>Venue bid charts are separate from Trading212 execution prices.</p>
                {feeds.map((feed) => (
                  <button key={feed.id} type="button" disabled={pending} onClick={() => void showFeed(feed)}
                    className="block w-full break-words rounded border border-[var(--border)] p-2 text-left">
                    <strong>XAUUSD · {feed.source} / {feed.venue}</strong>
                    <span className="block">{feed.start.slice(0, 10)} to {feed.end.slice(0, 10)} UTC · {feed.quote_count.toLocaleString()} quotes</span>
                    {feed.synthetic && <span className="block">Synthetic fixture</span>}
                  </button>
                ))}
              </>
            )}
            {error && <p role="alert" className="break-words">{error}</p>}
          </section>

          {/* Divider */}
          <div className="h-px" style={{ background: "var(--border)" }} />

          {/* List */}
          <div>
            <div className="text-[9px] font-semibold uppercase tracking-wide mb-2" style={{ color: "var(--text-muted)" }}>
              Loaded Datasets ({datasets.length})
            </div>
            {datasets.length === 0 ? (
              <p className="text-[11px]" style={{ color: "var(--text-tertiary)" }}>
                No datasets loaded yet. Upload a CSV above to get started.
              </p>
            ) : (
              <ul className="space-y-1">
                {datasets.map((ds) => (
                  <li key={ds.id}>
                    <button
                      onClick={() => {
                        setActiveDataset(ds.id);
                        onClose();
                      }}
                      className="w-full rounded px-3 py-2 text-left transition-colors"
                      style={{
                        background: activeDataset === ds.id ? "var(--surface-2)" : "transparent",
                        border: `1px solid ${activeDataset === ds.id ? "var(--accent)" : "var(--border-subtle)"}`,
                      }}
                    >
                      <div className="flex items-center gap-2">
                        <div className="flex-1 min-w-0">
                          <div className="font-semibold text-[11px] truncate" style={{ color: "var(--text-primary)" }}>
                            {ds.name}
                          </div>
                          <div className="text-[9px]" style={{ color: "var(--text-tertiary)" }}>
                            {ds.metadata.rows.toLocaleString()} bars
                            {ds.metadata.nativeTimeframe && ` • ${ds.metadata.nativeTimeframe}`}
                          </div>
                          {ds.metadata.quoteData && (
                            <span className="block break-words text-[10px]">
                              {ds.metadata.quoteData.source} / {ds.metadata.quoteData.venue} · {ds.metadata.quoteData.session} · bid
                              {ds.metadata.quoteData.warnings.map((warning) =>
                                <span key={warning} className="block text-amber-400">{warning}</span>)}
                            </span>
                          )}
                        </div>
                        {activeDataset === ds.id && (
                          <span
                            className="rounded px-1.5 py-0.5 text-[8px] font-bold uppercase"
                            style={{ background: "var(--accent)", color: "#000" }}
                          >
                            Active
                          </span>
                        )}
                      </div>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
