import assert from "node:assert/strict";
import { performance } from "node:perf_hooks";
import { useStore } from "../src/store/useStore";
import type { OHLCBar, PerpOrder } from "../src/types";

function order(id: string, changes: Partial<PerpOrder> = {}): PerpOrder {
  return { id, type: "market", status: "pending", side: "long", size: 1000, leverage: 2,
    reduceOnly: false, createdAtBarIdx: 0, ...changes };
}

const count = 60_000;
const bars: OHLCBar[] = Array.from({ length: count }, (_, index) => {
  const price = index === 15_000 ? 110 : index === 55_000 ? 115 : 100 + (index % 401) / 100;
  return { time: 1_700_000_000 + 60 * index, open: price, high: price, low: price, close: price, volume: 1 };
});
// Keep the entry price at exactly 100.
bars[1] = { ...bars[1], open: 100, high: 100, low: 100, close: 100 };

const store = useStore.getState();
useStore.setState({ activeDataset: "profile", datasetChartData: { profile: bars } });
store.resetReplay();
for (let i = 0; i < 400; i++) {
  store.addPerpOrder(order(`archived-${i}`, { size: 1 }));
  store.cancelPerpOrder(`archived-${i}`);
}
store.addPerpOrder(order("entry"));
store.advanceReplayBar();
store.setReplayBarIndex(14_999);
store.addPerpOrder(order("partial", { side: "short", reduceOnly: true, size: 400 }));
store.advanceReplayBar();
store.addPerpOrder(order("finish", { side: "short", reduceOnly: true, size: 600, type: "limit", limitPrice: 115 }));

function heapMiB() {
  globalThis.gc?.();
  return process.memoryUsage().heapUsed / 2 ** 20;
}

function measured<T>(fn: () => T): number {
  const start = performance.now();
  fn();
  return Math.round((performance.now() - start) * 10) / 10;
}

const heapBefore = heapMiB();
const forwardMs = measured(() => store.setReplayBarIndex(count - 1));
const original = useStore.getState();
assert.equal(original.demoWallet.balance.toFixed(2), "10129.10");
assert.deepEqual(original.closedTrades.map((t) => t.pnl), [40, 90]);
assert.deepEqual(original.closedTrades.map((t) => t.fees.toFixed(2)), ["0.36", "0.54"]);
assert.equal(original.walletEquityHistory.length, count);
const heapForward = heapMiB();
const rewindMs = measured(() => store.setReplayBarIndex(30_000));
const rewound = useStore.getState();
assert.equal(rewound.positions[0].size, 600);
assert.equal(rewound.perpOrders.at(-1)?.status, "pending");
assert.equal(rewound.demoWallet.balance.toFixed(2), "10039.37");
const restoreMs = measured(() => store.setReplayBarIndex(count - 1));
assert.deepEqual(useStore.getState().walletEquityHistory, original.walletEquityHistory);
assert.deepEqual(useStore.getState().closedTrades, original.closedTrades);
store.setReplayBarIndex(30_000);
store.cancelPerpOrder("finish");
const branchMs = measured(() => store.setReplayBarIndex(count - 1));
assert.equal(useStore.getState().closedTrades.length, 1);
assert.equal(useStore.getState().perpOrders.at(-1)?.status, "cancelled");
assert.equal(useStore.getState().positions[0].size, 600);
assert.equal(useStore.getState().walletEquityHistory.at(-1)?.equity.toFixed(2),
  (10039.37 + 600 * (bars.at(-1)!.close - 100) / 100).toFixed(2));
const heapBranch = heapMiB();
assert.ok(heapBranch < Number(process.env.REPLAY_MAX_HEAP_MIB ?? 150),
  `Replay retained too much heap after branching: ${heapBranch.toFixed(1)} MiB`);
console.log(JSON.stringify({ bars: count, archivedOrders: 400, forwardMs, rewindMs, restoreMs, branchMs,
  heapBeforeMiB: +heapBefore.toFixed(1), heapForwardMiB: +heapForward.toFixed(1),
  heapBranchMiB: +heapBranch.toFixed(1) }));
