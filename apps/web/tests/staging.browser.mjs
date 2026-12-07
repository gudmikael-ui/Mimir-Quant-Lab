import assert from "node:assert/strict";
import { test } from "node:test";
import { chromium, devices, webkit } from "playwright";

test("private mobile staging keeps key controls visible and the token in memory", async () => {
  const { MIMIR_STAGING_URL: url, MIMIR_STAGING_TOKEN: token } = process.env;
  assert.ok(url && token, "Use a local staging URL and a disposable staging token.");
  const useWebKit = process.env.MIMIR_TEST_BROWSER === "webkit";
  const browser = await (useWebKit ? webkit : chromium).launch({
    executablePath: useWebKit ? undefined : process.env.CHROMIUM_EXECUTABLE || undefined,
  });
  try {
    for (const device of ["iPhone SE", "iPhone 13"]) {
      const page = await browser.newPage({ ...devices[device], ignoreHTTPSErrors: true });
      await page.route("https://api.github.com/**", (route) => route.abort());
      const authorized = [];
      page.on("request", (request) => {
        if (request.headers().authorization) authorized.push(new URL(request.url()).pathname);
      });
      await page.goto(url);
      const locked = await page.request.get(new URL("/skills", url).href);
      assert.equal(locked.status(), 401);
      const unlock = page.getByRole("button", { name: "Unlock API" });
      await unlock.waitFor();
      await page.waitForFunction(() => {
        const button = [...document.querySelectorAll("button")].find((element) => element.textContent === "Unlock API");
        const rect = button?.getBoundingClientRect();
        return rect && rect.left >= 0 && rect.right <= window.innerWidth;
      });
      const mobileWidth = page.viewportSize().width;
      const box = await unlock.boundingBox();
      assert.ok(box.x + box.width <= mobileWidth, "Unlock control is inside the configured viewport.");
      await unlock.tap();
      const input = page.getByLabel("Private API token");
      const inputBox = await input.boundingBox();
      assert.ok(inputBox.x >= 0 && inputBox.x + inputBox.width <= mobileWidth,
        "Token field is visible inside the configured viewport.");
      await input.fill(token);
      const skills = page.waitForResponse((response) => response.url().endsWith("/skills"));
      await page.getByRole("button", { name: "Unlock", exact: true }).tap();
      const verified = await skills;
      assert.equal(verified.status(), 200);
      assert.equal(verified.headers()["cache-control"], "no-store");
      assert.deepEqual(authorized, ["/api/session", "/skills"]);
      assert.equal(await page.evaluate((value) =>
        [document.cookie, JSON.stringify(localStorage), JSON.stringify(sessionStorage), location.href]
          .some((source) => source.includes(value)), token), false);
      if (process.env.MIMIR_STAGING_EXPECT_QUOTES === "1" && device === "iPhone SE") {
        await page.getByRole("button", { name: "Research", exact: true }).tap();
        const research = page.getByRole("dialog", { name: "Canonical strategy research" });
        await research.getByLabel("XAUUSD snapshot").selectOption({ label: "Fixture / Synthetic lab · Synthetic" });
        await research.getByLabel("Strategy hypothesis").selectOption("flat-benchmark");
        await research.getByRole("button", { name: "Run canonical backtest" }).tap();
        await research.getByRole("heading", { name: "Canonical research results" }).waitFor();
        await research.getByText(/Synthetic quote data/).waitFor();
        await research.getByRole("img", { name: "Equity curve" }).waitFor();
        await research.getByText("No positions filled.").waitFor();
        await research.getByText(/2 missing UTC minute buckets/).waitFor();
        await research.getByLabel("Strategy hypothesis").selectOption("long-5-bar-benchmark");
        await research.getByRole("button", { name: "Run canonical backtest" }).tap();
        await research.getByText(/entry-1 · buy · open/).waitFor();
        const researchRect = await research.boundingBox();
        assert.ok(researchRect.x >= 0 && researchRect.x + researchRect.width <= mobileWidth + 1);
        const exported = page.waitForEvent("download");
        await research.getByRole("button", { name: "Export ledger and equity JSON" }).tap();
        assert.match((await exported).suggestedFilename(), /^mimir-research-[0-9a-f]{64}\.json$/);
        const history = page.waitForResponse((response) => response.url().endsWith("/optimization/history"));
        await research.getByRole("button", { name: "Walk-forward optimization" }).tap();
        assert.equal((await history).status(), 200);
        await research.getByLabel("XAUUSD snapshot").selectOption({ label: "Fixture / Synthetic optimization · Synthetic" });
        await research.getByLabel("Strategy hypothesis").selectOption("flat-benchmark");
        await research.getByLabel("Optimization plan (JSON)").fill(JSON.stringify({
          windows: { mode: "rolling", train_minutes: 8, validation_minutes: 6, test_minutes: 6,
            holdout_minutes: 8, warmup_minutes: 3, folds: 2 },
          dimensions: [{ path: "risk.stop_distance", start: "1", stop: "2", step: "1" }],
        }));
        const created = page.waitForResponse((response) => response.url().endsWith("/optimization/start"));
        await research.getByRole("button", { name: "Create optimization experiment" }).tap();
        const started = await created;
        assert.equal(started.status(), 200, await started.text());
        assert.equal((await started.json()).status, "running");
        await research.getByText(/0 jobs checkpointed/).waitFor();
        let releaseStep;
        const gate = new Promise((resolve) => { releaseStep = resolve; });
        await page.route("**/optimization/step", async (route) => { await gate; await route.continue(); }, { times: 1 });
        await research.getByRole("button", { name: "Run or resume experiment" }).tap();
        await research.getByRole("button", { name: "Cancel after current batch" }).tap();
        releaseStep();
        await research.getByText(/jobs checkpointed · paused/).waitFor();
        await research.getByRole("button", { name: "Run or resume experiment" }).tap();
        await research.getByText("No development finalist").waitFor();
        await research.getByText("Synthetic data · research diagnostics only", { exact: false }).waitFor();
        await research.getByRole("region", { name: "Parameter sensitivity" }).waitFor();
        const optimizationExport = page.waitForEvent("download");
        await research.getByRole("button", { name: "Export experiment JSON" }).tap();
        assert.match((await optimizationExport).suggestedFilename(), /^mimir-optimization-[0-9a-f]{64}\.json$/);
        const riskHistory = page.waitForResponse((response) => response.url().endsWith("/monte-carlo/history"));
        await research.getByRole("button", { name: "Monte Carlo risk" }).tap();
        assert.equal((await riskHistory).status(), 200);
        await research.getByLabel("Simulation source").selectOption("demo");
        await research.getByLabel("Risk levels (comma separated)").fill("0.25, 1");
        await research.getByLabel("Paths", { exact: true }).fill("6000");
        await research.getByRole("button", { name: "Create risk simulation" }).tap();
        let releaseRisk;
        const riskGate = new Promise((resolve) => { releaseRisk = resolve; });
        await page.route("**/monte-carlo/step", async (route) => { await riskGate; await route.continue(); }, { times: 1 });
        await research.getByRole("button", { name: "Run or resume simulation" }).tap();
        await research.getByRole("button", { name: "Pause after current batch" }).tap();
        releaseRisk();
        await research.getByText(/5000\/6000 paths per scenario · paused/).waitFor();
        await research.getByRole("button", { name: "Run or resume simulation" }).tap();
        await research.getByRole("img", { name: "Equity fan with percentile bands" }).waitFor();
        await research.getByRole("img", { name: "Terminal equity distribution" }).waitFor();
        await research.getByRole("img", { name: "Maximum drawdown distribution" }).waitFor();
        await research.getByText(/Synthetic data · Research diagnostics only/).waitFor();
        const riskExport = page.waitForEvent("download");
        await research.getByRole("button", { name: "Export risk simulation JSON" }).tap();
        assert.match((await riskExport).suggestedFilename(), /^mimir-risk-[0-9a-f]{64}\.json$/);
        await research.getByRole("button", { name: "Strategy governance" }).tap();
        const governance = research.getByRole("region", { name: "Portfolio governance workspace" });
        await governance.getByText("Strategy registry", {exact: true}).tap();
        await governance.getByLabel("Registration reason").fill("Synthetic mobile staging fixture");
        const registerPending = page.waitForResponse((response) => response.url().endsWith("/governance/register"));
        await governance.getByRole("button", { name: "Register strategy" }).tap();
        const registered = await registerPending;
        assert.equal(registered.status(), 200, await registered.text());
        const asset = (await registered.json()).strategy_id;
        await governance.getByText("Strategy lifecycle", {exact: true}).tap();
        await governance.getByLabel("Lifecycle reason").fill("Review offline hypothesis");
        await governance.getByRole("button", { name: "Record lifecycle decision" }).tap();
        await governance.getByText("Lifecycle decision recorded").waitFor();
        await governance.getByLabel("Scoring profile").selectOption("custom");
        await governance.getByLabel("Custom weights (JSON)").fill(JSON.stringify({
          capital_protection: 50, net_returns: 15, consistency: 15, market_adaptability: 10, execution_feasibility: 10,
        }));
        await governance.getByRole("group", {name: "Strategy 1"}).getByLabel("Registered strategy").selectOption(asset);
        await governance.getByLabel("Fold-test experiment").selectOption((await started.json()).experiment_id);
        await governance.getByRole("button", { name: "Evaluate strategies" }).tap();
        await governance.getByRole("heading", { name: "Strategy leaderboard" }).waitFor();
        await governance.getByText(/Synthetic data · Diagnostic scores only/).waitFor();
        await governance.getByRole("region", { name: "Portfolio analysis" }).waitFor();
        await governance.getByText("Blocked", {exact: true}).waitFor();
        const governanceExport = page.waitForEvent("download");
        await governance.getByRole("button", { name: "Export governance JSON" }).tap();
        assert.match((await governanceExport).suggestedFilename(), /^mimir-governance-[0-9a-f]{64}\.json$/);
        await research.getByRole("button", { name: "Close research" }).tap();
        await page.getByTitle("Show sidebar").last().tap();
        await page.getByTitle("Add", { exact: true }).tap();
        await page.getByRole("button", { name: /^Dataset/ }).tap();
        await page.getByLabel("Timeframe").selectOption("5m");
        await page.getByLabel("Session").selectOption("london");
        await page.getByRole("button", { name: /XAUUSD · Fixture \/ Synthetic lab/ }).tap();
        await page.getByRole("button", { name: "Close sidebar", exact: true }).tap();
        await page.getByText(/5m · london · Fixture \/ Synthetic lab bid/).waitFor();
        await page.getByTitle("Show sidebar").last().tap();
        await page.getByTitle("Add", { exact: true }).tap();
        await page.getByRole("button", { name: /^Dataset/ }).tap();
        await page.getByText(/Synthetic fixture only/).waitFor();
        await page.getByText(/Trading212 execution prices/).waitFor();
      }
      await page.reload();
      await page.getByRole("button", { name: "Unlock API" }).waitFor();
      await page.close();
    }

    const workspace = await browser.newPage({ ...devices["iPhone SE"], ignoreHTTPSErrors: true });
    await workspace.route("https://api.github.com/**", (route) => route.abort());
    await workspace.goto(url);
    await workspace.getByTitle("Show sidebar").last().tap();
    await workspace.getByTitle("Add", { exact: true }).tap();
    await workspace.getByRole("button", { name: /^Dataset/ }).tap();
    const rows = Array.from({ length: 24 }, (_, i) => `${1700000000 + 60 * i},100,102,99,101,10`);
    await workspace.locator('input[type=file]').setInputFiles({
      name: "offline-fixture.csv", mimeType: "text/csv",
      buffer: Buffer.from(["time,open,high,low,close,volume", ...rows].join("\n")),
    });
    await workspace.getByRole("button", { name: /^offline-fixture.csv/ }).tap();
    await workspace.getByRole("button", { name: "Close sidebar", exact: true }).tap();
    await workspace.getByTitle("Show sidebar").first().tap();
    await workspace.getByRole("button", { name: "Playground", exact: true }).tap();
    await workspace.getByTitle("Hide sidebar").first().tap();
    const range = workspace.getByRole("slider", { name: "Replay position" });
    const start = Number(await range.inputValue());
    await workspace.getByTitle("Step forward").tap();
    assert.equal(Number(await range.inputValue()), start + 1);
    await range.fill("0");
    assert.equal(await range.inputValue(), "0");
  } finally {
    await browser.close();
  }
});
