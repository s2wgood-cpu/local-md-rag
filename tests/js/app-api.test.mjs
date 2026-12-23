import test from "node:test";
import assert from "node:assert/strict";

import {
  API_BASE,
  POST_HEADERS,
  formatBytes,
  pad2,
  formatTime,
  buildApiHeaders,
  getAuthToken,
  setAuthToken,
  captureAuthTokenFromHash,
  getQueryParam,
  setQueryParam,
  apiRequest,
} from "../../src/local_md_rag/ui_assets/app-api.js";

function installBrowserMocks({ pathname = "/", search = "", hash = "", fetchImpl = null, promptImpl = null } = {}) {
  const store = new Map();
  globalThis.sessionStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: (k) => store.delete(k),
  };
  const location = { pathname, search, hash };
  globalThis.history = {
    replaceState: (_state, _title, nextUrl) => {
      const url = new URL(nextUrl, "http://127.0.0.1:8787");
      location.pathname = url.pathname;
      location.search = url.search;
      location.hash = url.hash;
    },
  };
  globalThis.window = {
    location,
    fetch: fetchImpl || (async () => ({ ok: true, status: 200, json: async () => ({ ok: true }) })),
    prompt: promptImpl || (() => null),
  };
  return { location, store };
}

test("node import works cleanly without window globals", () => {
  assert.equal(typeof API_BASE, "string");
  assert.equal(POST_HEADERS["X-MD-RAG-UI"], "1");
});

test("formatBytes, pad2, and formatTime format values accurately", () => {
  assert.equal(formatBytes(512), "512 B");
  assert.equal(formatBytes(2048), "2.0 KB");
  assert.equal(formatBytes(2 * 1024 * 1024), "2.00 MB");
  assert.equal(pad2(4), "04");
  assert.equal(pad2(12), "12");
  assert.equal(formatTime(null), "—");
  assert.equal(formatTime("2026-12-23T10:15:30Z"), "2026-12-23 10:15:30");
});

test("buildApiHeaders attaches X-MD-RAG-Token only when present", () => {
  assert.deepEqual(buildApiHeaders({ Accept: "application/json" }, ""), { Accept: "application/json" });
  assert.deepEqual(buildApiHeaders({ Accept: "application/json" }, "secret"), {
    Accept: "application/json",
    "X-MD-RAG-Token": "secret",
  });
});

test("auth token storage and hash capture strip #token from URL", () => {
  const { location } = installBrowserMocks({
    pathname: "/ui",
    search: "?q=test",
    hash: "#token=abc%20123&extra=1",
  });
  setAuthToken("");
  assert.equal(getAuthToken(), "");
  captureAuthTokenFromHash();
  assert.equal(getAuthToken(), "abc 123");
  assert.equal(location.hash, "");
  assert.equal(location.search, "?q=test");
});

test("getQueryParam and setQueryParam round-trip URL query state", () => {
  installBrowserMocks({ pathname: "/", search: "?a=1" });
  assert.equal(getQueryParam("a"), "1");
  setQueryParam("b", "two");
  assert.equal(getQueryParam("b"), "two");
  setQueryParam("a", "");
  assert.equal(getQueryParam("a"), null);
});

test("apiRequest handles 200 OK, non-OK error, and single 401 retry", async () => {
  installBrowserMocks({
    fetchImpl: async () => ({
      ok: true,
      status: 200,
      json: async () => ({ value: 42 }),
    }),
  });
  assert.deepEqual(await apiRequest("/api/ok", { method: "GET" }, {}, false), { value: 42 });

  installBrowserMocks({
    fetchImpl: async () => ({
      ok: false,
      status: 500,
      json: async () => ({ error: "boom" }),
    }),
  });
  await assert.rejects(() => apiRequest("/api/err", { method: "GET" }, {}, false), /boom/);

  let calls = 0;
  installBrowserMocks({
    promptImpl: () => "fresh-tok",
    fetchImpl: async (_url, opts) => {
      calls += 1;
      if (calls === 1) {
        return { ok: false, status: 401, json: async () => ({ error: "unauthorized" }) };
      }
      assert.equal(opts.headers["X-MD-RAG-Token"], "fresh-tok");
      return { ok: true, status: 200, json: async () => ({ retried: true }) };
    },
  });
  setAuthToken("stale");
  assert.deepEqual(await apiRequest("/api/protected", { method: "GET" }, {}, false), { retried: true });
  assert.equal(calls, 2);
});
