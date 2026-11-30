import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import type { PerpOrder } from "@/types";
import { processBar } from "./replayEngine";

test("legacy playground's synthetic result remains distinct from the canonical ledger", () => {
  const fixture = JSON.parse(readFileSync(
    new URL("../../../../../tests/fixtures/execution_golden.json", import.meta.url), "utf8",
  )).comparison;
  const [entry, exit] = fixture.quotes.slice(1).map(([time, bid]: [string, string, string]) => {
    const price = Number(bid);
    return { time: Date.parse(time) / 1000, open: price, high: price, low: price, close: price };
  });
  const order: PerpOrder = {
    id: "legacy", type: "market", status: "pending", side: "long", size: 103,
    leverage: 10, takeProfit: 110, reduceOnly: false, createdAtBarIdx: 0,
  };
  const opened = processBar({ balance: fixture.initial, positions: [], orders: [order] }, entry, 1);
  const closed = processBar(opened, exit, 2);
  assert.equal(closed.closedTrades[0].entryPrice, 103);
  assert.equal(closed.closedTrades[0].exitPrice, 110);
  assert.equal(closed.closedTrades[0].pnl, 7);
  assert.ok(Math.abs(closed.balance - fixture.legacy_typescript_balance) < 1e-9);
  assert.notEqual(closed.balance.toFixed(2), fixture.canonical_balance);
});
