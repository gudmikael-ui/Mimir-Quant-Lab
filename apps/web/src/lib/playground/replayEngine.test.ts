import assert from "node:assert/strict";
import { test } from "node:test";
import type { OHLCBar, PerpOrder } from "@/types";
import { useStore } from "@/store/useStore";
import { canQueueOrder, closePositionManual, freeMargin, processBar } from "./replayEngine";

const bar: OHLCBar = { time: 1, open: 100, high: 100, low: 100, close: 100, volume: 0 };

function order(id: string, overrides: Partial<PerpOrder> = {}): PerpOrder {
  return {
    id,
    type: "market",
    status: "pending",
    side: "long",
    size: 1000,
    leverage: 2,
    reduceOnly: false,
    createdAtBarIdx: 0,
    ...overrides,
  };
}

test("take profit reconciles a $1,000 wallet without crediting collateral", () => {
  const result = processBar(
    { balance: 1000, positions: [], orders: [order("long", { takeProfit: 110 })] },
    { ...bar, high: 110, close: 110 },
    1,
  );
  assert.equal(result.closedTrades[0].pnl, 100);
  assert.equal(result.balance.toFixed(2), "1099.10");
});

test("pending market and limit fills cannot reuse open collateral", () => {
  const result = processBar(
    { balance: 1000, positions: [], orders: [
      order("market"),
      order("limit", { type: "limit", limitPrice: 100 }),
    ] },
    bar,
    1,
  );
  assert.deepEqual(result.orders.map((item) => item.status), ["filled", "cancelled"]);
  assert.equal(result.positions.length, 1);
  assert.equal(result.positions[0].margin, 500);
  assert.equal(result.balance.toFixed(2), "999.55");
});

test("pending entries reserve margin and entry fees until fill or cancellation", () => {
  const pending = order("pending", { type: "limit", limitPrice: 90 });
  const state = { balance: 1000, positions: [], orders: [pending] };
  assert.equal(freeMargin(state).toFixed(2), "499.55");
  assert.equal(canQueueOrder(state, order("oversubscribed")), false);
  assert.equal(canQueueOrder(state, order("fits", { size: 900 })), true);
  const waiting = processBar(state, bar, 1);
  assert.equal(waiting.orders[0].status, "pending");
  assert.equal(waiting.balance, 1000);
  assert.equal(freeMargin({ ...state, orders: [{ ...pending, status: "cancelled" }] }), 1000);

  const filled = processBar(waiting, { ...bar, low: 90 }, 2);
  assert.equal(filled.balance.toFixed(2), "999.55");
  assert.equal(freeMargin(filled).toFixed(2), "499.55");
});

test("two affordable pending orders can fill and reserve collateral across bars", () => {
  const both = processBar({
    balance: 1000,
    positions: [],
    orders: [order("market", { size: 600 }), order("limit", { type: "limit", size: 600, limitPrice: 100 })],
  }, bar, 1);
  assert.deepEqual(both.orders.map(({ status }) => status), ["filled", "filled"]);
  assert.equal(freeMargin(both).toFixed(2), "399.46");
  const next = processBar({ ...both, orders: [order("third", { size: 800 })] }, bar, 2);
  assert.equal(next.orders[0].status, "cancelled");
  assert.equal(next.balance, both.balance);
});

test("reduce-only partial close books proportional P&L, fees and released collateral", () => {
  const opened = processBar({ balance: 1000, positions: [], orders: [order("entry")] }, bar, 1);
  const reduce = order("reduce", { side: "short", size: 400, reduceOnly: true });
  assert.equal(canQueueOrder(opened, reduce), true);
  assert.equal(freeMargin({ ...opened, orders: [reduce] }), freeMargin(opened));
  const up = { ...bar, time: 2, open: 110, high: 110, low: 110, close: 110 };
  const partial = processBar({ ...opened, orders: [reduce] }, up, 2);
  assert.equal(partial.closedTrades[0].pnl, 40);
  assert.equal(partial.closedTrades[0].fees.toFixed(2), "0.36");
  assert.equal(partial.positions[0].size, 600);
  assert.equal(partial.positions[0].margin, 300);
  assert.equal(partial.positions[0].unrealizedPnl, 60);
  assert.equal(partial.balance.toFixed(2), "1039.37");
  assert.equal(freeMargin(partial).toFixed(2), "739.37");

  const manual = closePositionManual(partial.positions[0], 110, 2);
  assert.ok(manual);
  assert.equal(manual.trade.pnl, 60);
  assert.equal(manual.trade.fees.toFixed(2), "0.54");
  assert.equal(manual.remaining, null);
  assert.equal((partial.balance + manual.balanceDelta).toFixed(2), "1099.10");
});

test("oversized or stale reduce-only orders cannot open exposure", () => {
  const entry = processBar({ balance: 1000, positions: [], orders: [order("entry", { side: "short" })] }, bar, 1);
  const result = processBar({
    ...entry,
    orders: [
      order("oversized", { reduceOnly: true, size: 2000 }),
      order("stale", { reduceOnly: true }),
    ],
  }, bar, 2);
  assert.deepEqual(result.orders.map(({ status }) => status), ["filled", "cancelled"]);
  assert.equal(result.positions.length, 0);
  assert.equal(result.closedTrades.length, 1);
  assert.equal(result.closedTrades[0].size, 1000);
  assert.equal(result.balance.toFixed(2), "999.10");
});

test("stop loss books the realized loss and both fees", () => {
  const result = processBar({
    balance: 1000, positions: [], orders: [order("entry", { stopLoss: 95, takeProfit: 105 })],
  }, { ...bar, high: 106, low: 94 }, 1);
  assert.equal(result.closedTrades[0].exitReason, "sl");
  assert.equal(result.closedTrades[0].pnl, -50);
  assert.equal(result.closedTrades[0].fees.toFixed(2), "0.90");
  assert.equal(result.balance.toFixed(2), "949.10");
});

test("liquidation consumes reserved margin once", () => {
  const result = processBar({
    balance: 1000, positions: [], orders: [order("entry", { stopLoss: 95 })],
  }, { ...bar, low: 50 }, 1);
  assert.equal(result.closedTrades[0].exitReason, "liquidation");
  assert.equal(result.closedTrades[0].pnl, -500);
  assert.equal(result.closedTrades[0].pnlPct, -50);
  assert.equal(result.balance.toFixed(2), "499.10");
});

test("rejects non-finite order size and unusable limit prices", () => {
  const state = { balance: 1000, positions: [], orders: [] };
  assert.equal(canQueueOrder(state, order("invalid", { size: Infinity })), false);
  assert.equal(canQueueOrder(state, order("empty-limit", { type: "limit" })), false);
});

test("store queues and settles a manual close once and updates the current equity mark", () => {
  const store = useStore.getState();
  store.resetWallet(1000);
  store.setReplayBarIndex(0);
  store.addPerpOrder(order("entry"));
  store.addPerpOrder(order("overcommitted"));
  assert.equal(useStore.getState().perpOrders.length, 1);

  store.advanceReplayBar({ ...bar, high: 110, close: 110 }, 1);
  store.advanceReplayBar(bar, 1);
  const open = useStore.getState();
  assert.equal(open.walletEquityHistory.length, 1);
  assert.equal(open.walletEquityHistory[0].equity.toFixed(2), "1099.55");
  const id = open.positions[0].id;
  store.closePlaygroundPosition(id, 110, 1);
  store.closePlaygroundPosition(id, 110, 1);
  const settled = useStore.getState();
  assert.equal(settled.positions.length, 0);
  assert.equal(settled.closedTrades.length, 1);
  assert.equal(settled.demoWallet.balance.toFixed(2), "1099.10");
  assert.equal(settled.walletEquityHistory.length, 1);
  assert.equal(settled.walletEquityHistory[0].equity.toFixed(2), "1099.10");
});
