import { describe, expect, test } from "bun:test";
import { mkdtemp, mkdir, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import worker, { isAllowedOrigin, isBotUserAgent, parseEvent } from "./worker.js";
import { MARKER, SNIPPET, injectDirectory, injectIntoHtml } from "./tools/inject-analytics.mjs";

function makeEnv() {
  const points = [];
  const assetCalls = [];
  return {
    points,
    assetCalls,
    env: {
      ASSETS: {
        async fetch(req) {
          assetCalls.push(new URL(req.url).pathname);
          return new Response("asset-ok", { status: 200 });
        },
      },
      ANALYTICS: {
        writeDataPoint(point) {
          points.push(point);
        },
      },
    },
  };
}

function makeRequest(url, { method = "POST", body, headers = {}, cf } = {}) {
  const req = new Request(url, {
    method,
    headers: {
      "content-type": "application/json",
      ...headers,
    },
    body: body === undefined ? undefined : typeof body === "string" ? body : JSON.stringify(body),
  });
  if (cf) {
    Object.defineProperty(req, "cf", { value: cf });
  }
  return req;
}

describe("site/worker.js", () => {
  test("passes non-analytics paths through to static ASSETS", async () => {
    const { env, assetCalls, points } = makeEnv();
    const res = await worker.fetch(new Request("https://exuvia.run/docs/getting-started/"), env);
    expect(res.status).toBe(200);
    expect(await res.text()).toBe("asset-ok");
    expect(assetCalls).toEqual(["/docs/getting-started/"]);
    expect(points).toHaveLength(0);
  });

  test("rejects non-POST methods on /api/e", async () => {
    const { env } = makeEnv();
    const res = await worker.fetch(new Request("https://exuvia.run/api/e", { method: "GET" }), env);
    expect(res.status).toBe(405);
    expect(res.headers.get("allow")).toBe("POST");
  });

  test("enforces same-origin headers on /api/e", async () => {
    const { env, points } = makeEnv();
    const missing = await worker.fetch(makeRequest("https://exuvia.run/api/e", { body: { event: "pageview", path: "/" } }), env);
    expect(missing.status).toBe(403);

    const cross = await worker.fetch(
      makeRequest("https://exuvia.run/api/e", {
        body: { event: "pageview", path: "/" },
        headers: { origin: "https://evil.example", "sec-fetch-site": "cross-site" },
      }),
      env,
    );
    expect(cross.status).toBe(403);
    expect(isAllowedOrigin(new Request("https://exuvia.run/api/e", { headers: { origin: "https://exuvia.run" } }), new URL("https://exuvia.run/api/e"))).toBe(true);
    expect(points).toHaveLength(0);
  });

  test("writes sanitized data points for exuvia.run and slop.exuvia.run", async () => {
    const { env, points } = makeEnv();
    const res1 = await worker.fetch(
      makeRequest("https://www.exuvia.run/api/e", {
        body: {
          event: "pageview",
          path: "/docs/getting-started/?secret=1#top",
          ref_host: "https://www.news.ycombinator.com/item?id=123",
          utm_source: "hn",
          utm_medium: "social",
          utm_campaign: "launch_2026",
          device: "desktop",
        },
        headers: { origin: "https://www.exuvia.run", "sec-fetch-site": "same-origin" },
        cf: { country: "US" },
      }),
      env,
    );
    expect(res1.status).toBe(204);

    const res2 = await worker.fetch(
      makeRequest("https://slop.exuvia.run/api/e", {
        body: {
          event: "outbound",
          path: "/p/foo/bar/",
          target: "github.com/rlancer/exuvia/issues/new?title=private+draft",
          device: "mobile",
        },
        headers: { origin: "https://slop.exuvia.run", "sec-fetch-site": "same-origin" },
        cf: { country: "DE" },
      }),
      env,
    );
    expect(res2.status).toBe(204);

    expect(points).toEqual([
      {
        indexes: ["exuvia.run:pageview"],
        blobs: [
          "pageview",
          "exuvia.run",
          "/docs/getting-started/",
          "",
          "news.ycombinator.com",
          "hn",
          "social",
          "launch_2026",
          "US",
          "desktop",
        ],
        doubles: [1],
      },
      {
        indexes: ["slop.exuvia.run:outbound"],
        blobs: [
          "outbound",
          "slop.exuvia.run",
          "/p/foo/bar/",
          "github.com/rlancer/exuvia/issues/new",
          "",
          "",
          "",
          "",
          "DE",
          "mobile",
        ],
        doubles: [1],
      },
    ]);
  });

  test("ignores preview hosts and crawlers without writing", async () => {
    const { env, points } = makeEnv();
    const preview = await worker.fetch(
      makeRequest("https://feat-test-exuvia-site.example.workers.dev/api/e", {
        body: { event: "pageview", path: "/" },
        headers: {
          origin: "https://feat-test-exuvia-site.example.workers.dev",
          "sec-fetch-site": "same-origin",
        },
      }),
      env,
    );
    expect(preview.status).toBe(204);

    const bot = await worker.fetch(
      makeRequest("https://exuvia.run/api/e", {
        body: { event: "pageview", path: "/" },
        headers: {
          origin: "https://exuvia.run",
          "sec-fetch-site": "same-origin",
          "user-agent": "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
        },
      }),
      env,
    );
    expect(bot.status).toBe(204);
    expect(isBotUserAgent("GPTBot/1.0")).toBe(true);
    expect(points).toHaveLength(0);
  });

  test("rejects oversized payloads, bad JSON, and disallowed events", async () => {
    const { env, points } = makeEnv();
    const headers = { origin: "https://exuvia.run", "sec-fetch-site": "same-origin" };

    const tooBig = await worker.fetch(
      makeRequest("https://exuvia.run/api/e", { body: "x".repeat(3000), headers }),
      env,
    );
    expect(tooBig.status).toBe(413);

    const badJson = await worker.fetch(
      makeRequest("https://exuvia.run/api/e", { body: "{not-json", headers }),
      env,
    );
    expect(badJson.status).toBe(400);

    const badEvent = await worker.fetch(
      makeRequest("https://exuvia.run/api/e", { body: { event: "custom_spam", path: "/" }, headers }),
      env,
    );
    expect(badEvent.status).toBe(400);

    expect(parseEvent({ event: "copy", path: "relative/path" }, { hostname: "exuvia.run" })).toBeNull();
    expect(points).toHaveLength(0);
  });

  test("swallows Analytics Engine write failures and still returns 204", async () => {
    const env = {
      ASSETS: { fetch: async () => new Response("ok") },
      ANALYTICS: {
        writeDataPoint() {
          throw new Error("dataset unavailable");
        },
      },
    };
    const res = await worker.fetch(
      makeRequest("https://exuvia.run/api/e", {
        body: { event: "copy", path: "/", target: "uv tool install exuvia" },
        headers: { origin: "https://exuvia.run", "sec-fetch-site": "same-origin" },
      }),
      env,
    );
    expect(res.status).toBe(204);
  });
});

describe("site/tools/inject-analytics.mjs", () => {
  test("injects beacon once before </body> without assets/ or data/ references", () => {
    expect(SNIPPET).not.toMatch(/(?:assets|data)\/[A-Za-z0-9._-]+/);

    const sample = "<!doctype html><html><body><div id='root'></div></body></html>";
    const first = injectIntoHtml(sample);
    expect(first.changed).toBe(true);
    expect(first.html).toContain(MARKER);
    expect(first.html.indexOf(MARKER)).toBeLessThan(first.html.indexOf("</body>"));

    const second = injectIntoHtml(first.html);
    expect(second.changed).toBe(false);
    expect(second.html).toBe(first.html);
  });

  test("injectDirectory updates nested demo and project HTML files", async () => {
    const dir = await mkdtemp(join(tmpdir(), "exuvia-inject-"));
    try {
      await mkdir(join(dir, "slopdex", "p", "org", "repo"), { recursive: true });
      await mkdir(join(dir, "slopdex", "workbench"), { recursive: true });
      const files = [
        join(dir, "slopdex", "index.html"),
        join(dir, "slopdex", "workbench", "index.html"),
        join(dir, "slopdex", "p", "org", "repo", "index.html"),
      ];
      for (const file of files) {
        await writeFile(file, "<!doctype html><html><body>ok</body></html>", "utf8");
      }
      await writeFile(join(dir, "slopdex", "manifest.json"), "{}", "utf8");

      expect(await injectDirectory(dir)).toBe(3);
      expect(await injectDirectory(dir)).toBe(0);
      for (const file of files) {
        expect(await readFile(file, "utf8")).toContain(MARKER);
      }
    } finally {
      await rm(dir, { recursive: true, force: true });
    }
  });
});
