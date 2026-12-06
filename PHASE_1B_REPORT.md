# Phase 1B · Security Hardening and Replay Integrity

30 November 2026. The Phase 1B branch starts at Phase 1A commit `59c2fff06c9dc21baeaa1ab424980f475d0429d0`. Phase 1A’s measurements and remaining issues are in [PHASE_1A_REPORT.md](PHASE_1A_REPORT.md). This work used local data, mocked outbound destinations and a synthetic login token for tests. No brokerage, trading, paid provider, or license change was involved.

## Changes implemented

| Area | Implementation |
|---|---|
| Replay timeline | The store restores a checkpoint from the active dataset and recomputes intervening bars when seeking past the recorded frontier. Checkpoints include wallet balance, positions, queued/filled/cancelled orders and the closed-trade ledger. Equity is reconstructed from the current branch. Read-only rewind preserves the recorded future. Trading, cancellation or stop/target edits on an earlier bar fork the timeline and discard the old future. Data identity changes reset the account before it can match orders against another dataset. Step and autoplay use the same engine. |
| API authentication | The API fails closed without a printable ASCII `MIMIR_API_TOKEN` of at least 32 characters. It verifies bearer tokens in constant time for matching-length input and keeps protected responses out of HTTP caches. The public shell, build assets, health and minimal status remain accessible. The browser keeps the credential in memory, sends it only through the API client, omits cookies, rejects redirects and requires HTTPS off loopback. The top bar has unlock/lock controls. |
| Origin and ownership | CORS defaults to same-origin. A separate dev frontend must be listed with an exact HTTP(S) origin. Wildcards, credentials and non-origin values are refused. Dataset, script and result access resolves against the authenticated server-side owner namespace. Unauthenticated calls and CLI/local records cannot use a supplied ID to cross that boundary. The service supports one configured owner. |
| Admission and budgets | The app bounds bodies before JSON/multipart parsing, including chunked requests. Limits are 512 KiB for ordinary API calls and 8 MiB for upload/sync, with a 10-second read timeout. CSV and sync are capped at 60,000 rows, CSV at 64 columns, sync metadata at 16 KiB serialized, and each in-memory collection at 24 records. Validation responses omit raw inputs. The process allows 120 authenticated and 12 expensive requests per minute, 20 failed authentications per minute and four active protected requests. Endpoint execution deadlines are 20 seconds for ordinary calls and 120 seconds for expensive calls, measured from admission. Blocking call slots are released when the work ends. Model requests reserve up to 32 aggregate attempts and 32,768 requested output tokens per API request. The shared research budget allows 24 explicit search/download attempts. SDK retries are counted at the application layer. |
| Outbound research | Direct HTML/text fetching allows public HTTPS on port 443, validates every redirect and every resolved address, pins the connection to a checked IP and verifies TLS against the original hostname. No credentials or cookies are forwarded. The downloader rejects compressed, unexpected and oversized responses, limits redirects to three and caps the body at 512 KiB. Direct document fetching fails closed when an HTTPS proxy is configured because this client cannot validate proxy-side address selection. DDGS remains a separate fixed-provider search path with bounded dispatch. PDF parsing is disabled pending isolation. |
| Browser scripts | Pattern, indicator and strategy JavaScript share one runner. An iframe with `allow-scripts` and an opaque origin starts a CSP-restricted worker. The policy blocks network connections, while the bootstrap removes ambient networking, storage and worker-spawning globals. A private message port carries bounded JSON output. Script and bar limits, a 30-second wall limit, and two simultaneous runs apply. No bearer token is passed into this context. |
| Compatibility and delivery | Legacy Python endpoints remain disabled and return a stable error code with instructions for the relevant JavaScript or Playground workflow. The Code tab detects common legacy Python artifacts before offering auto-fix. Direct PineTS execution was removed from application paths because it transpiled on the app’s main thread. The Pine editor and existing conversion flow remain, and stored plot values can still render without rerunning Pine. The configuration is documented in the README. `uv.lock` pins the Python dependency graph and artifact hashes. CI uses locked installs, adds a Chromium sandbox regression and retains both builds. |

## Before and after

| Test | Phase 1A baseline observed locally | Phase 1B result |
|---|---|---|
| Existing suites | 4 pytest and 10 TypeScript tests passed. | 39 pytest and 13 TypeScript tests passed. Existing replay accounting cases still pass. |
| Rewind | After a $1,000 wallet closed a profitable trade, rewinding to index 0 retained the trade and $1,099.10 future balance. | Rewind restores the earlier balance, pending order, open collateral, fees, P&L and equity prefix. Forward restoration reproduces the recorded checkpoint. An earlier cancellation replaces the future. Switching datasets clears replay state. |
| API access | An unauthenticated request to `/skills` returned 200. | Unauthenticated API access returns 401 when configured, or 503 when configuration is absent or invalid. A browser smoke test of the built export verified unlock, authenticated skill loading, lock and reload. |
| Boundary and requests | Phase 1A tests covered blocked Python execution and static routing, without owner/origin/budget coverage. | Added regressions for exact CORS/preflight, owner namespace collisions, private cache headers, fixed and chunked body limits, compressed input, dataset validation, rate/concurrency limits, cancellation deadline and provider quotas. |
| Outbound and browser isolation | Source review found automatic URL redirects and downloads, plus same-origin blob workers and direct Pine execution. | Mocked outbound tests verify URL/IP and redirect handling, DNS answer validation, encoding and byte limits, proxy behavior and disabled PDF parsing. A headless Chromium test passed for sandbox origin, stripped capabilities, bounded input/output, cleanup and legacy Python guidance. The built export loaded successfully in Chromium. |
| Builds and reproducibility | Phase 1A build results were recorded in its report. Python CI resolved unconstrained transitive versions at install time. | A separate Python 3.12 environment synced from the lock and passed its dependency check. `npm ci`, standard Next.js build and release-style static export passed, including TypeScript and static generation. Local Chromium 156 ran the browser check. The GitHub Actions API returned Forbidden in the cloud environment, so hosted run results remain unverified. |

Local verification commands:

```sh
uv sync --locked --extra dev --python 3.12
uv run --locked --extra dev python -m pytest -q
cd apps/web
npm ci
npm test
npx --no-install playwright install --with-deps chromium
npm run test:browser
NEXT_TELEMETRY_DISABLED=1 npm run build
NEXT_TELEMETRY_DISABLED=1 EXPORT=1 ./node_modules/.bin/next build
test -s out/index.html
```

The browser regression can use a locally installed Chromium via `CHROMIUM_EXECUTABLE`. In this environment npm emitted install-script policy warnings and completed successfully. The first updated replay test expected one equity mark instead of the two marks for opening and current bars. Its assertions were corrected and re-run.

## Architectural decisions and remaining risks

- **Single process and bearer token.** Deploy behind a private, TLS-terminating ingress with its own network limits. There is no per-user account registration, persistent login, session expiry or token refresh. Locking clears only the current browser’s token. Revoke a compromised token by replacing it and restarting the server. Any same-origin application compromise, browser extension or stolen token can still act as the owner. Backend private data and limits are process-local, and the in-memory artifact cap can require restarting after a long session.
- **Checkpoints in memory.** Array identity and dataset identity invalidate previous replay state on bar replacement or change of active dataset. Existing playback and chart controls were retained. Checkpoints do not persist across reloads. Large or long, heavily traded sessions need profiling for memory use and whole-range seek latency. Replay keeps its earlier bar-based fill, margin and liquidation assumptions. It remains a paper-trading research tool.
- **Bounded work rather than OS isolation.** Request cancellation cannot forcibly end every Python thread, DNS call or provider-internal retry. The process limits, SDK deadlines and bounded slots reduce exposure. They do not prove hard CPU or memory isolation. DDGS, yfinance and CCXT are separate third-party network clients with deployment-level egress requirements. Use an outbound firewall and verify the deployment’s actual policy. Restricted networking can prevent optional research features from working.
- **Browser capability isolation.** CSP and an opaque origin separate scripts from application credentials and origin storage. A worker can still consume CPU or memory before a timeout, and browsers differ in worker and CSP behavior. Output remains untrusted research data. HTML/PDF content can still contain misleading text or prompt injection, and PDF execution is disabled rather than relying on a byte cap for decoded PDF structures. Direct Pine parity and support for browsers other than Chromium are unverified.
- **Build and distribution.** The hash-bearing lock covers runtime and development dependencies for the locked workflow. Build-backend isolation and the release pipeline’s build toolchain still have separate inputs. Font fetching depends on Google Fonts at build time. The repository license and rights for bundled assets remain unresolved, and no license text or declaration was changed.

## Acceptance criteria for completing Phase 1

- Verify a green hosted CI run for this exact commit, including locked Python installation, pytest, TypeScript, Chromium, standard production build and release-style export.
- Validate a private staging deployment through its actual TLS ingress. Confirm bearer rotation, owner scoping, CORS, abuse limits, denied egress and log/reverse-proxy redaction with the deployed configuration.
- Confirm replay/seek behavior on a representative long dataset, with mixed pending orders, partial settlements, restarts and alternate timelines. Record latency and memory against deployment targets.
- Exercise the browser boundary in supported browsers and under the deployed CSP. Keep direct Pine and untrusted PDF parsing disabled until equivalent isolation and regression coverage are available.
- Decide the supported deployment/provider matrix, including whether HTML research must work behind a proxy. Confirm the repository’s actual redistribution terms and obtain authoritative license text before distributing the code or bundled assets.
