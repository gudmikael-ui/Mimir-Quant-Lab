# Mimir Quant Lab architecture

**Baseline** · commit `b4c7ac4f5e67f387309e7721a954a260ab061f3f`. The first two sections describe the implementation reviewed and the last describes a proposed architecture. See [AUDIT.md](AUDIT.md) for executed checks and [ROADMAP.md](ROADMAP.md) for migration gates. [Existing project architecture notes](docs/ARCHITECTURE.md)

## Phase 1 implementation

The baseline and proposed diagrams below document the original audit. Phase 1 kept the static Next.js and FastAPI deployment, with the following changes:

- A private single-owner bearer boundary protects API routes, budgets and the owner-keyed artifact store. The static shell and minimal health/status stay public. Runtime perimeter variables take precedence over checkout dotenv values.
- Browser replay uses in-memory per-dataset checkpoints. Read-only rewind can restore the recorded future. An edit forks the timeline and discards later state. The ledger books fees and realized P&L once and carries open/pending collateral separately from balance.
- Untrusted chart JavaScript runs in an opaque iframe and CSP-restricted worker. Legacy HTTP Python runners, direct PineTS execution and unsandboxed PDF parsing are disabled. The Pine editor retains an explicit conversion workflow.
- Direct HTML research validates redirects and DNS results, pins HTTPS connections and fails closed when proxy-side DNS cannot be verified. The approved Phase 2 path starts with offline files and needs no outbound service.

See [PHASE_1_FINAL_REPORT.md](PHASE_1_FINAL_REPORT.md) for verified behavior, release gates and remaining limits.

## Baseline system

```mermaid
flowchart LR
    CSV["Local CSV"] --> UI["Next.js canvas and Zustand"]
    UI --> Browser["Browser indicators, PineTS and paper replay"]
    UI --> JS["Generated JS Web Workers"]
    UI --> API["FastAPI routers"]
    UI <--> Local["Browser localStorage"]
    CLI["Vibe Trade CLI"] --> Core["Python core"]
    API <--> Store["Process-local dataset and artifact store"]
    API --> Core
    API --> Skills["Skill registry, planner and processors"]
    Skills --> Core
    Core --> Market["Yahoo Finance and CCXT public data"]
    Skills --> Research["DDGS and remote HTML/PDFs"]
    Skills --> Model["Optional model providers or local Ollama"]
    Skills --> API
    API --> UI
```

| Boundary | Responsibilities and state |
|---|---|
| Browser | `apps/web` renders the canvas, charts, chat, editor, research panels and replay controls. Zustand holds active datasets and UI state. Browser localStorage retains conversations. CSV parsing, resampling, some indicators, pattern matching, PineTS and leveraged paper replay run client-side. [Store](apps/web/src/store/useStore.ts) · [Web libraries](apps/web/src/lib) |
| HTTP API | `services/api` exposes ingestion, market fetch, indicators, analysis, chat/plans, strategy and pattern endpoints, backtest, simulation, debate and interview. `NEXT_PUBLIC_API_URL` is baked into the web build if set. With the static export mounted in FastAPI, relative requests share the origin. With the import-time static mount, the status and health routes are shadowed by the root mount. Earlier API routers such as skills continue to respond. [API client](apps/web/src/lib/api.ts) · [Server entry](services/api/main.py) |
| Server state | `DataStore` keeps DataFrames, metadata, scripts and results behind a process-local lock. Locking protects individual map operations. Restart and multiple workers create separate lifecycles for datasets. The browser syncs data when a server operation needs it. [Store](services/api/store.py) · [Sync endpoint](services/api/routers/upload.py) |
| Research orchestration | Skill Markdown is discovered at startup/first access. The planner selects steps, backend processors build typed artifacts and the browser's tool handlers apply returned actions. Debate orchestration builds asset context and personas, gathers research, runs multiple discussion rounds and cross-examination, and produces a report and run events. [Skills](skills) · [Processors](core/agents/processors.py) · [Debate](core/engine/dag_orchestrator.py) |
| Delivery | The source workflow runs Next.js and Uvicorn separately. Release CI exports Next.js static assets, copies them into the Python package, and builds distributions. The CLI can mount the bundled frontend in FastAPI. Node is a build dependency for that package layout. [Publish workflow](.github/workflows/python-publish.yml) · [Serving CLI](vibe_trade/serve_cmd.py) |

## Data and execution flows

1. A local CSV becomes OHLC bars in the browser or through the upload route. Market fetch uses Yahoo Finance or CCXT according to symbol/provider rules. Browser-assigned datasets can be posted to the server as JSON for operations that need a DataFrame.
2. Chat can return a plan, generated scripts, research artifacts and tool actions. The frontend executes supported actions against the chart state. Generated JavaScript can run over an entire series and return trades and equity. Worker time limits bound execution time from the UI's perspective. This path has full-series visibility and delegates fill semantics to the artifact.
3. `/run-backtest` runs Python entry/exit callbacks over bars and maintains equity. `/simulate` has its own action-based Python engine. The paper playground implements a distinct order/margin model in TypeScript. `/debate` is an LLM research workflow with separate inputs, outputs and run state. These paths differ in execution rules and success criteria.
4. Local conversation history, in-run persona context and backend data all have separate lifetimes. UI history can survive a reload, while process state can be lost on restart. Research output depends on provider configuration and fetched content. Mock and fallback branches can return artifacts without equivalent external evidence.

**Baseline trust boundaries.** Browser-provided data, generated code and fetched documents enter the system from distinct sources. Request-supplied Python reaches execution in the API process, and generated JS runs in browser workers. The API process also handles configuration and outbound requests. Shared deployment requires enforcing isolation, ownership, quotas and egress before expanding access. [Python execution](services/api/routers/backtest.py) · [Worker execution](apps/web/src/lib/strategyExecutor.ts) · [Outbound research](core/agents/swarm_tools.py)

## Proposed private research architecture

```mermaid
flowchart LR
    UI["Static UI"] --> API["Authenticated same-origin API"]
    API --> Meta["SQLite metadata and job state"]
    API --> Jobs["Bounded internal job queue"]
    Import["CSV and validated provider adapters"] --> Bars["Immutable Parquet snapshots"]
    Jobs --> Exec["Isolated deterministic execution worker"]
    Jobs --> Research["Restricted research worker"]
    Bars --> Exec
    Bars --> Research
    Exec --> Ledger["Trades, equity and risk events"]
    Ledger --> Eval["Walk-forward, bootstrap and prop rules"]
    Eval --> Results["Versioned run artifacts"]
    Research --> Results
    Results --> API
```

| Component | Contract and proposed implementation |
|---|---|
| Instrument catalog and ingestion | Define instrument ID, asset class, venue, tick size, multiplier and quote currency. Each immutable dataset records source, retrieval time, available-at time, interval, timestamp semantics, bid/ask, adjustment/roll policy and quality flags. PyArrow/Parquet for storage and DuckDB for offline analysis are sufficient for modest datasets. |
| Strategy IR and engine | Declarative, versioned strategy and explicit order intents. Feed each decision only information available at its timestamp. Put fills, costs, P&L and margin in a deterministic engine and emit an auditable ledger. If custom code is retained, run it in an isolated worker with read-only allowlisted inputs, no secrets, restricted egress and OS-enforced limits. Keep rendering and exploratory chart analysis in the browser. |
| Evaluation and risk | Drive backtest, walk-forward and seeded Monte Carlo from canonical artifacts. Evaluate versioned prop policies against timestamped ledger/equity events. Include a regime and cost sensitivity report. No executable market integration is required. |
| Research and provider isolation | Keep tools behind a constrained network worker. Record the source URI, content hash, publication time, ingest time and citation for each evidence item. Use local mock mode and optional Ollama/llama.cpp. Explicit job budgets bound retries, time and token usage. Expose fallback and error status with the result. |
| Persistence and lifecycle | SQLite stores ownership, metadata, configurations and status on one host. Parquet stores market snapshots and large deterministic output. Store version, input hashes, config, seed, engine version and any model/prompt IDs with each run. Use isolated worker processes, cancellation and backup/restore tests. Upgrade storage/queue only when concurrent use warrants it. |

The main migration seam is the order and ledger contract. Keep existing chart workflows while gradually moving verified strategy, paper and risk accounting onto the same reference model. [Migration gates](ROADMAP.md)
