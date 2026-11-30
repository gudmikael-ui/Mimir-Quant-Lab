import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import { chromium, devices, webkit } from "playwright";
import ts from "typescript";

test("generated scripts use an opaque worker with restricted capabilities and bounded output", async () => {
  const source = await readFile(new URL("../src/lib/scriptSandbox.ts", import.meta.url), "utf8");
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
  });
  const useWebKit = process.env.MIMIR_TEST_BROWSER === "webkit";
  const browser = await (useWebKit ? webkit : chromium).launch({
    executablePath: useWebKit ? undefined : process.env.CHROMIUM_EXECUTABLE || undefined,
    headless: true,
  });
  try {
    const page = await browser.newPage(useWebKit ? devices["iPhone SE"] : undefined);
    await page.setContent("<main>Mimir sandbox regression</main>");
    await page.addScriptTag({ content: `(() => {
      const exports = {};
      ${outputText}
      window.run = exports.runIsolatedScript;
    })();` });
    const input = [{ time: 1, open: 100, high: 105, low: 95, close: 102 }];
    assert.deepEqual(await page.evaluate((bars) => window.run(
      "return { origin: self.origin, capabilities: [typeof fetch, typeof indexedDB, typeof WebSocket, typeof importScripts, typeof Worker], value: data[0].close + params.offset };",
      bars, "params", { offset: 5 },
    ), input), {
      origin: "null",
      capabilities: Array(5).fill("undefined"),
      value: 107,
    });
    await assert.rejects(page.evaluate(() => window.run("return 'x'.repeat(2100000);", [])), /output budget/);
    await assert.rejects(page.evaluate(() => window.run("def strategy_fn(data):\n  return []", [])), /Convert the script to JavaScript/);
    await assert.rejects(page.evaluate(() => window.run(" ".repeat(130000), [])), /input exceeds/);
    assert.equal(await page.locator("iframe").count(), 0);
  } finally {
    await browser.close();
  }
});
