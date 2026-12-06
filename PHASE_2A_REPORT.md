# Phase 2A · XAUUSD market data foundation

30 November 2026. This branch starts at Phase 1C commit `dc9e6f57bac5d7320ae89e75002138f18e8edb09`. Phase 2A provides an offline import, storage, query and research path. Source qualification remains a separate acceptance gate. [Phase 1 report](PHASE_1_FINAL_REPORT.md) · [Source evidence and import instructions](DATA_SOURCES.md)

## Delivered and verified

| Area | Result |
|---|---|
| Identity | Chat, API and CLI share symbol resolution. XAUUSD, XAU/USD, XAU-USD and gold spot resolve to the offline quote library. `GC=F` and explicit gold futures remain futures requests. There is no provider fallback for an unavailable spot feed. Automatic XAUUSD fetch ignores synthetic fixtures and requires one unambiguous real-feed declaration. |
| Import | Canonical and Dukascopy-style paired quote CSVs use UTC microseconds and scaled integer bid/ask. Validation rejects invalid timestamps, unsuitable precision, crossed quotes and conflicting duplicate keys. Overlapping and concurrent increments preserve all distinct records. |
| Provenance and storage | Zstandard Parquet stores immutable sorted quotes. SQLite records feed identity, exact input SHA-256, operator source reference and resulting snapshot. Updates atomically switch the catalog pointer after publishing Parquet. Query by current feed or an explicit prior snapshot hash. |
| Aggregation | DuckDB produces 1m, 5m, 15m, 30m, 1H, 4H and 1D bid/ask OHLC. UTC buckets are half-open. London and New York filter weekdays between 08:00 and 17:00 local time with locked timezone data. Session filters do not redefine the UTC bucket origin. |
| Data quality | Responses report quote counts, missing constituent minutes, interbar gaps and clipped coverage. Empty periods are omitted. A candle is marked complete only when the selected coverage spans the entire eligible bucket and every eligible minute has a quote. Without an explicit cutoff, the last observed quote bounds coverage. With an explicit cutoff, quotes at or after it never enter results. Quality flags do not certify a venue outage or full tick capture. |
| Research UI | The existing Datasets picker lists private XAUUSD feeds, supports timeframe/session selection and shows coverage, source, venue and warnings. Loaded charts render bid prices and keep the authoritative server timeframe. Exact scaled bid and ask OHLC and per-bar quality are available in the private API and CLI. |
| Source authorization | **Open.** The environment denied official Dukascopy and alternative pages. Secondary metadata identifies the candidate. Availability, complete coverage, precision and terms still need an authorized firsthand sample and source review. No genuine data file or paid API was used. |

## Validation

- **76 pytest cases passed** on the Python 3.12 locked environment. Coverage includes offset equivalence, invalid offsets, exact fields and scales, both file formats, duplicates and conflicting updates, concurrent increments, immutable snapshot retrieval, all timeframes, DST transitions, session filtering, causality, private API access, chat and CLI identity.
- **14 TypeScript cases passed**, including preservation of imported bars when existing chart controls try to resample them.
- Both frontend builds, the Chromium sandbox check, the 60,000-bar replay profile and local HTTPS staging passed. The staging test selected a synthetic XAUUSD feed at 5m/London, verified the venue/bid label and quality warnings on the iPhone SE viewport, and tested existing CSV import and replay. The test also checks the iPhone 13 login viewport.
- Hosted Python and Linux WebKit passed for implementation commit `ea733575a8a17832768a0bcf4c84e17807f2913b`, including XAUUSD staging. The separate web job failed at static export with exit code 1. Public annotations did not expose its cause, and static export passed both locally and in the hosted WebKit job. The repeat workflow passed all Python, web and Linux WebKit jobs on `888e8a0bdea64990bfc76112eb6b2e06cfbe79e5`, including both builds, the replay profile and the XAUUSD mobile staging flow. The subsequent commit records this outcome and changes only this report. Physical iPhone Safari remains unverified. [First hosted run](https://github.com/gudmikael-ui/Mimir-Quant-Lab/actions/runs/46481275103) · [Successful repeat](https://github.com/gudmikael-ui/Mimir-Quant-Lab/actions/runs/46481864352)

### Reproduce

```sh
uv sync --locked --extra dev --python 3.12
uv run --locked --extra dev python -m pytest -q
uv run --locked --extra dev python scripts/benchmark_xauusd.py --rows 500000
cd apps/web
npm ci
npm test
npm run test:browser
node --expose-gc --import tsx tests/replayProfile.ts
NEXT_TELEMETRY_DISABLED=1 npm run build
NEXT_TELEMETRY_DISABLED=1 EXPORT=1 ./node_modules/.bin/next build
```

The mobile staging test in `apps/web/tests/staging.browser.mjs` uses a disposable login token and a fixture imported with `--synthetic`. [Hosted staging recipe](.github/workflows/ci.yml)

## Benchmark and storage

Measured on the cloud dev machine with DuckDB 1.5.6 and Python 3.12, using reproducible synthetic quotes spaced one second apart. Timings are one run and exclude input-file generation. Synthetic prices compress well and are unsuitable for predicting real tick archive size.

| Operation | Result |
|---|---:|
| Import 500,000 quotes from 22,500,019 bytes of CSV | 3.591 s |
| Increment by 50,000 unique quotes with 1,000 overlaps | 0.772 s |
| 1m / all query, 9,167 bars | 0.138 s |
| 1H / London query, 37 bars | 0.113 s |
| 1D / all query, 7 bars | 0.089 s |
| First Parquet snapshot | 1,474,781 bytes |
| Latest Parquet snapshot (550,000 quotes) | 1,623,991 bytes |
| SQLite catalog after both imports | 28,672 bytes |

The canonical row consists of four 64-bit integers, or 32 bytes before compression and format overhead. Allocate space for the original authorized inputs, retained snapshots, a staged byte-for-byte copy and normalized CSV, the next Parquet snapshot, and DuckDB spill files. Incremental ingestion currently rewrites a full deduplicated snapshot. Old versions remain queryable and each version consumes disk. Benchmark retained versions and peak temporary storage against a permitted representative file before setting a retention and backup policy.

## Limits and open gates

- London and New York are local weekday research windows. The library has no provider holiday or exchange-hours calendar. All-session gaps can include ordinary closures. Named sessions exclude their configured off-hours, and holidays may still look like missing coverage.
- One paired quote per observed minute meets the minute-quality rule. It gives no assurance of continuous coverage or executable broker prices. Bid chart values are approximate display numbers derived from exact scaled integers. Volume, liquidity, spread costs and fills require separate treatment.
- No live feed acquisition, raw Dukascopy BI5 parser, Trading212 mapping, trading strategies, Monte Carlo, brokerage integration or new AI agents were added. Existing app research can inspect venue-specific data offline.
- Preserve the authorized originals and usage evidence outside the repository. The unresolved repository license remains a redistribution gate. Validate native Safari on a physical iPhone separately from browser emulation.

**Next:** Confirm official Dukascopy usage rights and validate a small permissioned bid/ask export against the adapter. Audit the genuine snapshot's continuity, precision and session coverage, then run the offline reference ledger and future-data mutation checks on the pinned snapshot before using it for research decisions.
