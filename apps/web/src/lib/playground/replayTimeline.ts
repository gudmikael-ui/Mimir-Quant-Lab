import type { OHLCBar, PlaygroundTrade } from "@/types";
import { processBar, type EngineState } from "./replayEngine";

export interface ReplayCheckpoint extends EngineState {
  closedTrades: PlaygroundTrade[];
}

export class ReplayTimeline {
  private checkpoints: ReplayCheckpoint[] = [];
  private origin = 0;

  constructor(readonly data: OHLCBar[], private readonly initialBalance: number, start: number) {
    this.origin = start;
    this.checkpoints.push({ balance: initialBalance, positions: [], orders: [], closedTrades: [] });
  }

  seek(index: number): ReplayCheckpoint {
    // Before the first replay bar there was no activity. Preserve the recorded branch
    // for read-only seeking, even when inspecting the chart before that bar.
    if (index < this.origin) {
      return { balance: this.initialBalance, positions: [], orders: [], closedTrades: [] };
    }
    const target = index - this.origin;
    while (this.checkpoints.length <= target) {
      const next = this.origin + this.checkpoints.length;
      const previous = this.checkpoints.at(-1)!;
      if (previous.positions.length === 0 && !previous.orders.some((order) => order.status === "pending")) {
        this.checkpoints.push(previous);
        continue;
      }
      const update = processBar(previous, this.data[next], next);
      this.checkpoints.push({
        balance: update.balance,
        positions: update.positions,
        orders: update.orders,
        closedTrades: update.closedTrades.length
          ? [...previous.closedTrades, ...update.closedTrades]
          : previous.closedTrades,
      });
    }
    return this.checkpoints[target];
  }

  edit(index: number, checkpoint: ReplayCheckpoint) {
    if (index < this.origin) {
      this.origin = index;
      this.checkpoints = [];
    }
    const offset = index - this.origin;
    this.checkpoints.length = offset + 1;
    this.checkpoints[offset] = checkpoint;
  }

  equityThrough(index: number) {
    return this.checkpoints.slice(0, Math.max(0, index - this.origin + 1)).map((state, offset) => ({
      barIdx: this.origin + offset,
      equity: state.balance + state.positions.reduce((sum, position) => sum + position.unrealizedPnl, 0),
    }));
  }
}
