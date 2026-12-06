import type { PineDrawings } from "./pineDrawings";
import type { OHLCBar } from "@/types";

export interface PineResult {
  plots: Record<string, (number | null)[]>;
  plotNames: string[];
  drawings: PineDrawings;
  error?: string;
}

/** Compatibility response while PineTS has no isolated runner. */
export async function runPineScript(_code: string, _data: OHLCBar[], _symbol?: string, _timeframe?: string): Promise<PineResult> {
  return {
    plots: {},
    plotNames: [],
    drawings: { boxes: [], lines: [], labels: [], fills: [] },
    error: "Direct Pine execution is disabled. Convert the indicator to JavaScript to run it in the isolated chart runner.",
  };
}
