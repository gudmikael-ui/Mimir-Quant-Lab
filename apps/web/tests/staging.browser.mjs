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
      await page.reload();
      await page.getByRole("button", { name: "Unlock API" }).waitFor();
      await page.close();
    }
  } finally {
    await browser.close();
  }
});
