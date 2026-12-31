// Serve the built site, then run CHROME_PATH=/path/to/chromium node tools/check-navigation.mjs http://localhost:4380
import assert from "node:assert/strict";
import { chromium } from "playwright-core";

const base = (process.argv[2] ?? "http://localhost:4380").replace(/\/+$/, "");
const browser = await chromium.launch(process.env.CHROME_PATH
  ? { executablePath: process.env.CHROME_PATH }
  : { channel: "chrome" });

try {
  const page = await browser.newPage({ reducedMotion: "reduce" });
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  const nav = page.locator("#site-links");
  await page.goto(base + "/");
  await nav.getByText("Product", { exact: true }).click();
  await nav.getByText("Resources", { exact: true }).click();
  assert.equal(await nav.locator("details[open]").count(), 1);
  await page.keyboard.press("Escape");
  assert.equal(await nav.locator("details[open]").count(), 0);

  await page.setViewportSize({ width: 375, height: 812 });
  const toggle = page.getByRole("button", { name: "Menu", exact: true });
  await toggle.click();
  await nav.getByText("Examples", { exact: true }).click();
  await nav.getByRole("link", { name: "Global climate warming" }).click();
  await page.waitForURL(base + "/examples/climate-warming/");
  assert.equal(await nav.isVisible(), false);
  await toggle.click();
  await nav.getByText("Connectors").click();
  await page.waitForURL(base + "/connectors/");

  const results = page.locator(".entries a:visible");
  const total = await results.count();
  // Each connector gets its own mark, reused if it appears in multiple categories.
  const marks = await results.locator("h3").evaluateAll(async headings => Promise.all(headings.map(async heading => {
    const icon = heading.querySelector("img, svg");
    if (icon instanceof HTMLImageElement) await icon.decode();
    const key = icon instanceof HTMLImageElement ? icon.currentSrc : icon?.querySelector("path")?.getAttribute("d");
    return [heading.textContent.trim(), key];
  })));
  assert.equal(marks.length, total);
  const owners = new Map();
  for (const [name, key] of marks) {
    assert.ok(key, `Missing connector icon for ${name}`);
    assert.equal(owners.get(key) ?? name, name, `Duplicate connector icon for ${name}`);
    owners.set(key, name);
  }
  const search = page.getByRole("searchbox");
  await search.fill("postgres");
  const titles = await results.locator("h3").allTextContents();
  assert.ok(titles.length > 1 && titles.every(title => title.trim() === "PostgreSQL"));
  await page.getByRole("combobox").selectOption("Destinations");
  assert.equal(await results.count(), 1);
  await search.fill("no-such-connector");
  assert.equal(await results.count(), 0);
  await page.getByRole("button", { name: "Clear filters" }).click();
  assert.equal(await results.count(), total);

  await page.goto(base + "/#agent-setup");
  await page.waitForURL(base + "/get-started/#agent-setup");
  await page.getByRole("tab", { name: "On a server" }).click();
  await page.locator('[name="hostname"]').fill("https://hub.example.org/");
  assert.match(await page.locator("#handoff-server pre").textContent(), /hub\.example\.org/);
  await page.goto("about:blank");
  await page.goto(base + "/get-started/#server");
  await page.locator("#handoff-server").waitFor();

  // The call to action copies the prompt.
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"], { origin: new URL(base).origin });
  for (const path of ["/", "/get-started/", "/docs/", "/product/"]) {
    await page.goto(base + path);
    const button = page.locator("[data-code]:visible .copy").first();
    await button.click();
    await page.locator('.copy[data-state="copied"]').waitFor();
    assert.match(await page.evaluate(() => navigator.clipboard.readText()), /^Fetch https:\/\/exuvia\.run\/agents\.md and set up exuvia for me\.$/);
  }
  // Its other tabs copy commands to run by hand, and the prompt for a hub.
  await page.goto(base + "/");
  const starter = page.locator(".get-started").first();
  for (const [tab, command] of [["uv", /^uvx exuvia init/], ["pip", /^pip install exuvia; exuvia init/], ["Team hub", /^Fetch https:\/\/exuvia\.run\/agents\.md and set up a team hub\.$/]]) {
    await starter.getByRole("tab", { name: tab, exact: true }).click();
    assert.equal(await starter.locator(".copy:visible").count(), 1);
    await starter.locator(".copy:visible").click();
    await starter.locator('.copy[data-state="copied"]:visible').waitFor();
    assert.match(await page.evaluate(() => navigator.clipboard.readText()), command);
  }
  // A click on the text copies too, but dragging over it to select leaves the clipboard alone.
  const clipboard = () => page.evaluate(() => navigator.clipboard.readText());
  for (const [path, text] of [["/", ".get-started pre:visible"], ["/get-started/", "#agent-setup pre:visible"]]) {
    await page.goto(base + path);
    const pre = page.locator(text).first();
    await page.evaluate(() => navigator.clipboard.writeText("before"));
    const box = await pre.locator("code").boundingBox();
    const y = box.y + 8;
    await page.mouse.move(box.x + 30, y);
    await page.mouse.down();
    await page.mouse.move(box.x + 120, y, { steps: 4 });
    await page.mouse.up();
    assert.ok(await page.evaluate(() => getSelection().toString().length > 0), "the drag selects");
    await page.waitForTimeout(200);
    assert.equal(await clipboard(), "before");
    await page.mouse.click(box.x + 60, y);
    await page.locator('.copy[data-state="copied"]:visible').waitFor();
    assert.equal(await clipboard(), (await pre.textContent()).trimEnd());
  }

  // The one page to send a coding agent to has the setup steps, word for word.
  const text = async path => {
    const answer = await page.request.get(base + path);
    assert.equal(answer.status(), 200, path);
    return answer.text();
  };
  assert.ok((await text("/agents.md")).includes((await text("/agent/setup.txt")).trimEnd()));
  assert.deepEqual(errors, []);
  console.log("Site navigation, connector filtering, agent setup and the prompt to copy passed.");
} finally {
  await browser.close();
}
