import assert from "node:assert/strict";
import { test } from "node:test";
import { listSkills, lockPrivateApi, runPattern, unlockPrivateApi } from "./api";

test("API clients authenticate in memory, omit cookies and refuse redirects", async (t) => {
  const token = "local-ui-test-token-000000000000000000";
  const requests: Array<{ path: string; options?: RequestInit }> = [];
  t.mock.method(globalThis, "fetch", async (path: string, options?: RequestInit) => {
    requests.push({ path, options });
    if (path.endsWith("/api/session")) return Response.json({ status: "unlocked" });
    if (path.endsWith("/run-pattern")) {
      return Response.json({ detail: {
        error: "legacy_python_disabled",
        message: "Server-side Python is disabled. Convert to JavaScript and use Run in the Code tab.",
      } }, { status: 403 });
    }
    return Response.json([]);
  });
  try {
    await unlockPrivateApi(token);
    await listSkills();
    await assert.rejects(runPattern("results = []", "dataset"), /Convert to JavaScript and use Run/);
    lockPrivateApi();
    await listSkills();
    assert.deepEqual(requests.map(({ options }) => new Headers(options?.headers).get("Authorization")),
      [`Bearer ${token}`, `Bearer ${token}`, `Bearer ${token}`, null]);
    assert.ok(requests.every(({ options }) => options?.credentials === "omit" && options.redirect === "error"));
  } finally {
    lockPrivateApi();
  }
});
