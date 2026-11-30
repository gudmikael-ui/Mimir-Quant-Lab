# XAUUSD data sources

Investigated 30 November 2026. The quote library accepts files supplied by an operator with permission to use them. It performs no market-data download. The repository fixtures and benchmark are synthetic and are excluded from automatic XAUUSD fetches.

## Dukascopy

Dukascopy remains the first candidate for historical XAU/USD bid/ask data. The official historical-data, instrument, legal, and datafeed URLs could not be reached from this cloud environment. The managed proxy returned HTTP 403 to the CONNECT requests. This is an access result for this environment. No data object was downloaded and firsthand availability, file completeness, archive continuity, current price specification and data-use terms remain unverified. [Historical data](https://www.dukascopy.com/swiss/english/marketwatch/historical/) · [Instrument reference](https://www.dukascopy.com/client/javadoc/com/dukascopy/api/Instrument.html) · [Legal](https://www.dukascopy.com/swiss/english/legal/) · [Datafeed site](https://datafeed.dukascopy.com/)

A public third-party downloader's metadata was accessible and inspected at commit `068bf57b67e3cae3f5c952653ef20157d3852699`:

| Field | Secondary metadata, not a direct provider verification |
|---|---|
| Instrument | XAU/USD, code XAU-USD, Gold vs US Dollar |
| First tick | 2003-05-05 00:01:03.421 UTC |
| Minute and hourly start | 2003-05-05 00:01 and 00:00 UTC respectively |
| Daily start | 1999-06-03 UTC |
| Precision | `priceScale: 3`, `pipValue: 0.01` in the July 2026 metadata file |

The dates are reported starting points for separate products. They do not show continuous or equivalent bid/ask coverage. The software license on the third-party downloader does not grant rights to Dukascopy's data. No third-party program was run to retrieve market data. [Reported historical start dates](https://github.com/Leo4815162342/dukascopy-node/blob/068bf57b67e3cae3f5c952653ef20157d3852699/src/utils/instrument-meta-data/generated/instrument-meta-data.json) · [Reported precision](https://github.com/Leo4815162342/dukascopy-node/blob/068bf57b67e3cae3f5c952653ef20157d3852699/src/utils/instrument-meta-data/generated/raw-meta-data-2026-07-13.json) · [Downloader license](https://github.com/Leo4815162342/dukascopy-node/blob/068bf57b67e3cae3f5c952653ef20157d3852699/LICENSE)

Before taking a real snapshot, obtain current terms for the **specific dataset and acquisition route**, including rights to automate retrieval, store or cache locally, use for research, share with collaborators, and redistribute raw or derived data. Verify an authorized sample before bulk ingestion. Check header and clock semantics, decimal precision, actual bid and ask values, multiple quotes per timestamp, observed session gaps and available dates. Retain the permission reference separately from the market file and record its public identifier or an internal reference with the import. The source and venue labels in the library are operator declarations.

## Alternatives and price identity

| Candidate | Decision |
|---|---|
| Authorized user-exported spot/CFD bid/ask history | Practical offline alternative once the operator confirms rights, actual quote venue, contract, timestamp and precision. Import as a separate feed. No brokerage connection or credentials are required by Mimir. |
| HistData | Candidate free archive. Its official download and FAQ URLs were proxy-blocked. Confirm XAUUSD availability, tick sides, timezone, provenance and terms before any import. [Downloads](https://www.histdata.com/download-free-forex-data/) · [FAQ](https://www.histdata.com/frequently-asked-questions/) |
| LBMA/FRED gold benchmarks | Potential macro context. A dated benchmark does not provide historical executable bid/ask ticks or intraday candles. Availability and terms were not independently verified. [LBMA prices](https://www.lbma.org.uk/prices-and-data/precious-metal-prices) · [FRED gold series](https://fred.stlouisfed.org/series/GOLDAMGBD228NLBM) |
| Yahoo Finance `GC=F` | Existing explicitly requested gold futures feed. The contract and price series are separate from XAUUSD spot/CFD. Phase 2A never uses it as a fallback. |

Dukascopy and other imported quotes are venue-specific. They do not establish Trading212 execution prices, spreads, fills, or trading conditions. Trading212's public legal documentation was proxy-blocked, and no account or quotes from that broker were accessed. [Trading212 documentation](https://www.trading212.com/legal-documentation)

## Offline file contract

- Canonical CSV requires `timestamp,bid,ask`, with optional `sequence`. Use an explicit ISO-8601 timezone and up to six fractional digits. For example, `2024-03-25T08:00:00.125Z`. Prices must be positive, preserve the declared decimal places, and satisfy ask ≥ bid. Extra columns are not stored. In particular, volume is unavailable for these bars.
- The `dukascopy-csv` adapter accepts paired bid/ask quote CSVs with an explicit `Gmt time` or `Time (UTC)` header. It recognizes day-first timestamps in those fields, plus explicit-offset ISO timestamps. It rejects ambiguous headers and does not accept raw BI5 or OHLC-only exports. Its parsing was tested offline against a synthetic example, pending a permitted real export.
- Sequence defaults to zero. Provide a stable sequence if distinct quotes share the same timestamp. Identical overlaps deduplicate across files and offsets. Conflicting same-timestamp/same-sequence rows reject the entire batch. Retrying with the same feed settings is safe.
- The input hash covers original bytes. The snapshot hash covers the sorted canonical integer records, including timestamp, sequence, price and declared scale. SQLite records source, venue, provenance reference, input hash and resulting snapshot. Parquet stores the exact integer quotes. The hash does not establish that a source is genuine or licensed.

```sh
# Use a private directory and supply a reference that contains no secrets.
export MIMIR_MARKET_DATA_DIR=/absolute/private/market-data
vibe-trade market-data import authorized-quotes.csv --source Dukascopy \
  --venue Dukascopy --source-ref 'authorized-export-reference' --precision 3 \
  --format dukascopy-csv
vibe-trade market-data list
vibe-trade market-data history DATASET_ID
vibe-trade market-data bars DATASET_ID --timeframe 1H --session london \
  --since 2024-03-25T00:00:00Z --as-of 2024-03-26T00:00:00Z --snapshot SNAPSHOT_SHA256
```

Use `--synthetic` for test data and omit the snapshot argument for the latest imported version. The browser provides a limited chart window and venue bid display. Use the CLI and private API for exact bid and ask OHLC, quote counts and quality flags. See [PHASE_2A_REPORT.md](PHASE_2A_REPORT.md) for storage and validation details.

## Phase 2B recheck

On 30 November 2026, official Dukascopy historical-data and legal pages and the datafeed host again returned proxy CONNECT 403. The HistData download page also returned proxy CONNECT 403. There was no authorized genuine quote sample to validate, and no network controls were bypassed. An explicitly permitted operator export with paired bid/ask remains the viable alternative, conditional on source rights and the file's actual properties. Confirm coverage and continuity, venue, timestamp/sequence semantics, precision and permission before ingesting such an export. Gold benchmark observations and gold futures are unsuitable as substitute execution tape. Phase 2B tests only use labeled synthetic quote tapes.
