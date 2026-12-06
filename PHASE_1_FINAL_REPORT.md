# Phase 1 final integration report

30 November 2026. Integration starts at Phase 1B commit `a1c194d10d3f7ba7230e1a2d8ee2b97d19f5f393`. The audit documents were restored from approved commit `e58743c8ebe4bbde528624e55bde1aacbd7aeccb` and annotated with the Phase 1 architecture and Phase 2 priorities. See [Phase 1A](PHASE_1A_REPORT.md), [Phase 1B](PHASE_1B_REPORT.md), [audit](AUDIT.md), [roadmap](ROADMAP.md) and [architecture](ARCHITECTURE.md).

## Acceptance criteria

| Criterion | Status | Evidence and limits |
|---|---|---|
| Independently review Phase 1A and 1B | **PASS** | Reviewed the diffs and runtime paths for the ledger, timeline, private API, request budgets, fetch/TLS policy, generated code and typed legacy API errors. Confirmed and fixed the defects below. |
| Verify hosted Actions for Phase 1A and 1B | **PASS** | Public GitHub run metadata identifies both exact commits and successful conclusions. The API endpoint returned Forbidden, but the website was accessible. [Phase 1A run](https://github.com/gudmikael-ui/Mimir-Quant-Lab/actions/runs/46336022161) · [Phase 1B run](https://github.com/gudmikael-ui/Mimir-Quant-Lab/actions/runs/46339888529) |
| Verify hosted Actions for integration | **PASS** | All API, web and WebKit jobs passed on implementation commit `8ca4bb24762963978a8194ca57909e8917fac913`. The following commit records these results and contains only this report. [Integration run](https://github.com/gudmikael-ui/Mimir-Quant-Lab/actions/runs/46473547455) |
| Local automated and build verification | **PASS** | 43 pytest cases, 13 TypeScript cases, a Chromium sandbox regression, both frontend builds and the long-replay regression passed. Python synced from the lock. |
| Mobile viewport | **PASS** | Tested the built app in Chromium with Playwright iPhone SE and iPhone 13 profiles, including touch, visible auth controls, unlock, authenticated skills and lock on reload. A 320 px workspace smoke test also passed for opening and closing the analysis drawer, uploading a local CSV, entering Playground, Step, and rewind. This does not cover iOS Safari. |
| WebKit sandbox compatibility | **PASS** | The hosted WebKit job passed the sandbox regression under an iPhone SE profile. Both official Playwright download hosts returned 403 from the local environment. [Hosted WebKit job](https://github.com/gudmikael-ui/Mimir-Quant-Lab/actions/runs/46472871995/job/142039139624) |
| Full mobile workspace in WebKit | **PASS** | Hosted Linux WebKit passed the production static export test over loopback TLS with the iPhone SE and iPhone 13 profiles. It covered authentication, storage and request checks, local CSV upload, drawer dismissal, Playground Step and rewind. [Hosted WebKit staging job](https://github.com/gudmikael-ui/Mimir-Quant-Lab/actions/runs/46473547455/job/142041522001) |
| Physical iPhone Safari | **UNVERIFIED** | No physical device or simulator was available. Check the full workspace, auth form, file upload, replay controls and chart gestures on iOS. |
| Long replay integrity and performance | **PASS** | The 60,000-bar synthetic dataset and 400 historical orders exercised pending orders, partial closes, rewind, restore and alternate timelines. Reconciled identical P&L, fees, equity and pending state. The measured retained-heap regression passes its 150 MiB cap. |
| Auth, rotation, CORS and credential leakage | **PASS** | Local TLS staging verified denied unauthenticated requests, bearer restart rotation, exact-origin rejection/acceptance and preflight. A disposable token was absent from cookies, browser storage, URLs and captured server logs. Browser Authorization was observed only on session and skills requests. Sentinel provider errors were absent from application logs and chat replies. This is targeted assurance, not a formal secret audit. |
| Outbound request restrictions | **PASS** | Regression tests use controlled DNS/HTTP fixtures to verify HTTPS-only policy, rejection of nonpublic/mixed addresses, redirect revalidation, bounded responses and failure when an HTTPS proxy is configured. No private or public live research destination was contacted for testing. Deployment egress policy remains to be evaluated if hosting changes. |
| Inventory affected functionality | **PASS** | Reviewed the compatibility paths and identified disabled features, changed runtime expectations and the remaining deployment restrictions below. |
| Local private staging | **PASS** | Started the production static export and API on loopback HTTPS with a disposable certificate. curl verified the certificate using the local trust file. Browser automation accepted the disposable local certificate for its separate viewport test. No hosting or live provider was used. |
| Consolidate docs and Phase 2 roadmap | **PASS** | Root audit, architecture and roadmap are present alongside both prior reports. Phase 2 starts with real XAUUSD historical evidence, deterministic ingestion and offline research. |
| Authoritative repository license | **UNVERIFIED** | No rights-holder confirmation or license text was provided. Existing metadata and license terms remain as they were. This is a separate redistribution gate. |

## Confirmed defects and resolutions

- **Credential exposure.** SDK errors could carry raw provider response bodies into event messages and chat diagnostics. The chat error helper previously logged exception text and tracebacks and could forward raw exceptions to a model. SDK failures now return a safe status category, and the chat error path logs and returns only its category and guidance. No additional model call is made for the error.
- **Rotation precedence.** Checkout `.env` was loaded with override and could replace a deployment-supplied token or CORS configuration. Explicit process values now take precedence for the two perimeter settings. Other dotenv precedence is preserved.
- **Replay heap retention.** The per-bar engine copied historical order records even when statuses were unchanged, and checkpoints held these copies. Order arrays are now shared until a matching decision changes an order. The current checkpoint stays immutable when future state is edited. The acceptance fixture keeps the regression visible.
- **Mobile access.** On Phase 1B at a 320 CSS-pixel viewport, the Unlock API button started at x=329.5 before Playwright attempted to scroll it into view. Narrow screens now start with both drawers collapsed and preserve chart width, the unlock form fits the viewport, and replay controls can wrap. A second mobile test found that the full-width analysis drawer intercepted the original close control. An in-drawer close button fixed it, and the offline CSV and replay smoke test then passed.

## Replay measurements

Measured on the cloud development machine with Node 24 and forced garbage collection before heap samples. The fixture uses synthetic minute bars. Retained values come from process heap and include the input, store and test snapshots. Times are individual synchronous measurements and should not be treated as a mobile service level.

| Metric | Phase 1B | Phase 1C |
|---|---:|---:|
| Heap immediately before the long forward seek | 70.7 MiB | 24.1 MiB |
| Heap after forward replay | 216.5 MiB | 45.1 MiB |
| Heap after branching | 239.8 MiB | 52.8 MiB |
| Forward seek to final bar | 473.4 ms | 525.4 ms |
| Rewind / restore | 5.4 / 3.9 ms | 4.5 / 5.1 ms |
| Forward seek on alternate timeline | 336.0 ms | 362.1 ms |

The common branch closed at **$10,129.10** from $10,000 with $130.00 gross P&L and $0.90 total fees. Rewinding restored the $10,039.37 balance after the first partial close, the remaining 600 notional and its pending closing order. Cancelling that order and advancing restored the correct alternate equity without recreating the second close. Measured latency remains substantial for long synchronous seeks and did not improve in this sample.

Run the repeatable profile from `apps/web` with `node --expose-gc --import tsx tests/replayProfile.ts`. Run the TLS staging browser test against a local endpoint with `MIMIR_STAGING_URL`, a disposable `MIMIR_STAGING_TOKEN`, and `node --test tests/staging.browser.mjs`. Set `MIMIR_TEST_BROWSER=webkit` when WebKit is installed.

## Compatibility and remaining gates

- **Deliberately disabled.** Server-side Python strategy, simulation and pattern endpoints keep their actionable 403 responses. Raw PDF parsing and direct PineTS execution are disabled. Existing Pine conversion still needs a configured model. Stored Pine plot values can render without rerunning the original script. Direct HTML fetching is unavailable behind an HTTPS proxy under the current verified-address policy.
- **Operational changes.** Private API features require the configured bearer token and **Unlock API**. Process restart rotates the token and resets in-memory server records. Keep a private ingress, TLS, trusted host configuration, and outbound firewall in any deployed environment.
- **Remaining technical limits.** Paper replay uses approximate OHLC execution. Intrabar order, spread and gap models, quote-source parity and exact decimal settlement remain Phase 2 concerns. Sync seeks and dense long-running histories still need device profiling. Python threads, DNS and provider libraries do not have a hard OS resource boundary. The browser sandbox limits capabilities without providing hard CPU or memory isolation. No live market integrations or paid APIs were used.

**Recommended sequence.** Run the physical iPhone smoke test before calling Phase 1 fully accepted on native Safari. Start Phase 2 with a permissioned, genuine XAUUSD historical snapshot, a deterministic offline importer and a reference ledger fixture. Keep the unresolved repository license as a separate gate for redistribution.
