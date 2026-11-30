# Phase 1A · Security and Financial Integrity

30 November 2026. Development branch `phase-1a/security-financial-integrity` starts at `main` commit `b4c7ac4f5e67f387309e7721a954a260ab061f3f`. The approved [audit](https://github.com/gudmikael-ui/Mimir-Quant-Lab/blob/e58743c8ebe4bbde528624e55bde1aacbd7aeccb/AUDIT.md), [roadmap](https://github.com/gudmikael-ui/Mimir-Quant-Lab/blob/e58743c8ebe4bbde528624e55bde1aacbd7aeccb/ROADMAP.md) and [architecture](https://github.com/gudmikael-ui/Mimir-Quant-Lab/blob/e58743c8ebe4bbde528624e55bde1aacbd7aeccb/ARCHITECTURE.md) are from `docs/mimir-technical-audit` at `e58743c8ebe4bbde528624e55bde1aacbd7aeccb`.

## Before and after

| Check | Baseline | Phase 1A |
|---|---|---|
| Replay take-profit regression | A $1,000 wallet, $1,000 notional at 2× and a move from 100 to 110 ended at **$1,599.10**. | Ends at **$1,099.10** with $100 gross P&L, $0.45 entry fee and $0.45 exit fee. |
| Competing market and limit orders | Both orders filled despite requiring more margin plus fees than the account held. | First eligible order fills. The second is cancelled at matching if available collateral is insufficient. Reservation is checked when queued as well. |
| Request-supplied Python | Valid requests with benign scripts returned 200 from `/run-backtest`, `/simulate` and `/run-pattern`. | The same requests return 403. The HTTP handlers no longer compile or execute scripts. |
| Static routing | The root static mount intercepted `/health` and `/api/status` in the audited mode. The new test reproduced the first 404. | Both return JSON with status 200 alongside the static index, a JS asset and `/skills`. |

The pre-fix suite intentionally recorded **2 failing TypeScript checks and 4 failing pytest cases**. The extended post-fix suite passed **10 TypeScript tests and 4 pytest cases**. TypeScript coverage includes pending/cancelled reservations, affordable multiple fills, proportional partial settlement, stale and oversized reduce-only orders, stop/target priority, liquidation, invalid orders, and duplicate manual-close/advance protection in the store.

## Replay accounting and API behavior

- Balance includes collateral. Free margin subtracts open collateral plus pending opening margin and fees. Entry fees debit balance at fill. Close changes balance by gross realized P&L less the exit fee. Releasing collateral reduces its reservation. The trade displays both sides of fees, including proportional entry fees on partial closes.
- Market orders match before touched limits, with queue order inside each group. Reduce-only offsets opposing positions in fill order, up to requested size, then discards any excess. A reduce-only order with zero opposing size at match time is cancelled. Liquidation, stop and target retain that priority for deterministic ambiguous bars.
- Both manual close buttons use the same atomic settlement. Manual Step and autoplay use the same state update for matching, positions, trade history, wallet and equity.
- Legacy script endpoints keep their paths and return a stable 403 to valid requests. There is no runtime flag that restores HTTP execution. Browser JavaScript strategy and pattern paths and direct Python engine libraries remain available for their existing callers.
- The root static mount comes after application and status routes. The separate CLI mount already attaches after app import.

## Checks and CI

Run from the repository root:

```sh
python -m pip install -e '.[dev]'
python -m pytest -q
cd apps/web
npm ci
npm test
NEXT_TELEMETRY_DISABLED=1 npm run build
NEXT_TELEMETRY_DISABLED=1 EXPORT=1 ./node_modules/.bin/next build
test -s out/index.html
```

[Development checks](.github/workflows/ci.yml) runs the Python suite and the TypeScript suite, standard build and release-style static export on pushes and pull requests. Both frontend builds passed, including TypeScript and static page generation. The actual export served its homepage, a bundled JS asset, both status endpoints and the skills API in a local smoke check. The Python dependency check also passed. Local checks used Python 3.12 and Node 24. Python dependency ranges still resolve at install time. The Next.js build still needs access to Google Fonts. npm emitted install-script policy warnings and pytest emitted the existing FastAPI startup-event deprecation warning. An initial Vitest installation was rejected because of its peer dependency on newer Node types. The final suite uses Node's test runner with pinned `tsx` and retains the existing Node types. An intermediate TypeScript build caught a missing seek callback after the Step change. The callback was restored before final validation.

## License investigation

`pyproject.toml` declares MIT and the README refers to `./LICENSE`. Commit `b75cf59` introduced the package declaration. The checkout is non-shallow. Inspection of the current tree and all locally reachable history found no tracked LICENSE, LICENCE, COPYING or NOTICE file. The origin advertised no tags at the time of the check. The README also links to an upstream repository, but the rights and provenance of the contents of this fork, including bundled demo assets, were not established. Metadata and README wording warrant a maintainer follow-up and provide no basis here for reconstructing copyright or license text. No license file or license metadata was changed. Ask the rights holder to confirm the applicable terms and supply the authoritative text before relying on redistribution rights.

## Remaining exposure and modeling limits

- Keep the app on a private boundary. Wildcard CORS, unauthenticated API routes, caller-chosen dataset IDs, lack of tenant ownership and request quotas, outbound research fetching, and browser-generated JavaScript execution remain. The legacy Python pattern executor still exists as a library and should only be used with trusted inputs. No runtime exploit tests were performed.
- Replay still approximates fills using OHLC, fixed fees against entry notional and simplified liquidation. Bar crossings do not reveal intrabar sequence. Spreads, funding, slippage, venue execution rules and decimal settlement were not validated. The timeline scrubber still moves the chart cursor without reconstructing ledger history. Use Restart for a fresh replay after seeking. The paper wallet is session state, with no migration or recovery of prior inflated results.
- Results are automated fixture checks and build verification. Interactive browser behavior, broker behavior, and provider calls were outside the validation scope. No live trades, brokerage connections, paid APIs, or provider credentials were used.
