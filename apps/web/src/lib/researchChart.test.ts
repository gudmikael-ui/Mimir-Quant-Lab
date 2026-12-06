import assert from "node:assert/strict";
import { test } from "node:test";
import { seriesPoints } from "./researchChart";

test("research charts preserve local extremes, time order, and final equity", () => {
  const values = [5, 9, 2, 7, 6];
  const result = seriesPoints(values.map((value, ts_us) => ({ value, ts_us })), 1);
  assert.equal(result, "8.00,78.86 154.00,8.00 300.00,132.00 592.00,61.14");
  assert.equal(seriesPoints([{ ts_us: 100, value: 10 }]), "8.00,70.00");
  assert.equal(seriesPoints([]), "");
});
