import assert from "node:assert/strict";
import { test } from "node:test";
import type { Dataset } from "@/types";
import { useStore } from "@/store/useStore";

test("charts keep authoritative imported bars when legacy tools change the timeframe", () => {
  const dataset: Dataset = {
    id: "xau-test",
    name: "XAUUSD fixture",
    metadata: {
      rows: 1, startDate: "2024-03-25", endDate: "2024-03-25", chartTimeframe: "5m",
      quoteData: {
        id: "catalog-entry", instrument: "XAUUSD", source: "Fixture", venue: "Synthetic lab",
        precision: 3, synthetic: true, dataset_sha256: "fixture", quote_count: 1,
        start: "2024-03-25T08:00:00Z", end: "2024-03-25T08:00:00Z",
        timeframe: "5m", session: "london", warnings: ["Synthetic fixture"],
      },
    },
  };
  const bars = [{ time: 1711353600, open: 2310, high: 2310, low: 2310, close: 2310 }];
  useStore.getState().addDataset(dataset, bars, bars);
  useStore.getState().setSelectedTimeframe("1h");
  assert.equal(useStore.getState().datasetChartData[dataset.id], bars);
  assert.equal(useStore.getState().datasets.at(-1)?.metadata.quoteData?.venue, "Synthetic lab");
});
