/**
 * Deploy a hub: the published image (ghcr.io/rlancer/exuvia) brought up with
 * deploy/compose.yaml, downloaded from GitHub as the deploying docs say,
 * opened with its token, and then switched to the hub's own OIDC sign-in
 * (EXUVIA_AUTH=oidc) against Dex, which stands in for a company's identity
 * provider and is added by a Compose override file.
 *
 * Everything on screen is real: Docker runs on this machine (the recording
 * needs a running Docker daemon with Compose), the containers are the
 * published ones, and the browser signs in directly through exuvia's OIDC
 * flow.
 */
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const DOCS = "exuvia.run/docs/deploying";
const COMPOSE_URL = "https://raw.githubusercontent.com/rlancer/exuvia/main/deploy/compose.yaml";

// Two made-up people for Dex; both passwords are "demo" (bcrypt).
const HASH = "$2a$10$REoNxcb/t263XZT25IVJA.PAmDwpBnP9SgozmPnFFp5BPvxKW2lki";
export const DEX_YAML = `issuer: http://localhost:5556/dex
storage: {type: memory}
web: {http: 0.0.0.0:5556}
oauth2: {skipApprovalScreen: true}
enablePasswordDB: true
staticPasswords:
  - {email: ana@example.com, username: ana, userID: ana, hash: "${HASH}"}
  - {email: ben@example.com, username: ben, userID: ben, hash: "${HASH}"}
staticClients:
  - {id: exuvia, name: exuvia, secret: demo-secret,
     redirectURIs: ["http://localhost:7420/auth/callback"]}
`;
export const OVERRIDE = `services:
  hub:
    ports:
      - "5556:5556"
    environment:
      EXUVIA_AUTH: oidc
      EXUVIA_OIDC_ISSUER: http://localhost:5556/dex
      EXUVIA_OIDC_CLIENT_ID: exuvia
      EXUVIA_OIDC_CLIENT_SECRET: demo-secret
      EXUVIA_PUBLIC_URL: http://localhost:7420
      EXUVIA_ADMINS: ana@example.com
  dex:
    image: ghcr.io/dexidp/dex:v2.44.0
    command: dex serve /etc/dex.yaml
    volumes: ["./dex.yaml:/etc/dex.yaml:ro"]
    network_mode: "service:hub"
`;
const heredoc = (file, body) => `cat > ${file} <<'EOF'\n${body}EOF\n`;

/** Takes down what an earlier take left: the Compose project is named after its folder, `hub`. */
export function cleanSlate(dir) {
  try {
    execFileSync("docker", ["info"], { stdio: "ignore" });
  } catch {
    throw new Error("deploy-hub needs a running Docker daemon (start dockerd first)");
  }
  fs.mkdirSync(dir, { recursive: true });
  // Compose needs the file to know what to remove; the token only has to be set.
  fs.writeFileSync(path.join(dir, "compose.yaml"), fs.readFileSync(path.resolve(import.meta.dirname, "../../../deploy/compose.yaml")));
  fs.writeFileSync(path.join(dir, "compose.override.yaml"), OVERRIDE);
  execFileSync("docker", ["compose", "-p", "hub", "down", "-v", "--remove-orphans"], {
    cwd: dir,
    stdio: "ignore",
    env: { ...process.env, EXUVIA_API_TOKEN: "x" },
  });
  fs.rmSync(dir, { recursive: true, force: true });
}

export default async function film(s, { stage }) {
  const home = stage;
  const dir = path.join(home, "hub");
  cleanSlate(dir);

  const card = await s.card({ kicker: "Tutorial", title: "Deploy a hub", url: DOCS, art: "graph" });
  const shell = await s.terminal({ port: 7431, home, title: "~" });

  await s.show(card);
  s.start();
  await s.beat("intro");

  // ---- one file, a token, and up ------------------------------------------------
  await s.show(shell.page);
  await s.beat("download", async () => {
    await shell.run("mkdir hub && cd hub");
    await s.said("Download it", { lead: 0.4 });
    await shell.run(`curl -sO ${COMPOSE_URL}`, { cps: 34 });
  });
  await s.beat("token", async () => {
    await s.said("Make a random", { lead: 0.6 });
    await shell.run('echo "EXUVIA_API_TOKEN=$(openssl rand -hex 16)" > .env', { cps: 24 });
  });
  await s.beat("up", async () => {
    await shell.run("docker compose up -d --wait --pull always", { cps: 24, timeout: 600000 });
  });

  // ---- the hub in a browser ------------------------------------------------------
  const token = fs.readFileSync(path.join(dir, ".env"), "utf8").match(/EXUVIA_API_TOKEN=(\w+)/)[1];
  const app = await s.newPage("http://localhost:7420/");
  const box = app.getByLabel("API token");
  await box.waitFor();
  await s.show(app);
  await s.beat("open", async () => {
    await s.click(box, { on: "paste the token" });
    await box.fill(token); // pasted
    await s.wait(0.5);
    await s.click(app.getByRole("button", { name: "Continue" }));
  });
  await s.beat("home", async () => {
    const create = app.getByRole("button", { name: "New project" }).last();
    await s.click(create, { on: "make the first" });
    const dialog = app.getByRole("dialog");
    await s.click(dialog.getByPlaceholder("Market research"));
    await s.type("Sales");
    await s.wait(0.3);
    await s.click(dialog.getByRole("button", { name: "Create and open" }));
    await app.waitForURL(/\/p\/sales\//);
    await app.getByRole("tab", { name: /^Graph/ }).waitFor();
  });
  await s.beat("workbench", () => s.wait(1));

  // ---- native OIDC sign-in ---------------------------------------------------------
  await s.beat("why", async () => {
    await s.click(app.getByRole("link", { name: "Home" }).or(app.getByRole("button", { name: "Home" })).first(), { on: "for everyone" });
    await app.getByText("Sales").first().waitFor();
    await s.wait(0.5);
  });
  await s.show(shell.page);
  await s.beat("dex", async () => {
    await shell.run("clear", { cps: 30 });
    await s.said("a small test server", { lead: 0.4 });
    await shell.paste(heredoc("dex.yaml", DEX_YAML));
    await s.wait(1);
  });
  await s.beat("override", async () => {
    await shell.run("clear", { cps: 30 });
    await shell.paste(heredoc("compose.override.yaml", OVERRIDE));
    await s.wait(1);
  });
  await s.beat("up2", async () => {
    await shell.run("clear", { cps: 30 });
    await shell.run("docker compose up -d --wait", { timeout: 600000 });
  });

  // ---- signing in -------------------------------------------------------------------
  // Fresh context: the earlier one still carries the API-token cookie for localhost:7420.
  const site = await s.newPage("http://localhost:7420/", { context: await s.window() });
  await site.locator("input[name=login]").waitFor({ timeout: 30000 });
  await s.show(site);
  await s.beat("signin", async () => {
    await s.click(site.locator("input[name=login]"));
    await s.type("ana@example.com", { cps: 20 });
    await s.click(site.locator("input[name=password]"));
    await s.type("demo", { cps: 10 });
    await s.click(site.locator("button[type=submit]"));
    await site.waitForURL(/localhost:7420\//);
    await site.getByText("Sales").first().waitFor();
  });
  // Ben signs in too, in a browser of their own that isn't filmed, so the Users page has two people.
  const ben = (async () => {
    const page = await s.newPage("http://localhost:7420/", { context: await s.window() });
    await page.locator("input[name=login]").fill("ben@example.com");
    await page.locator("input[name=password]").fill("demo");
    await page.locator("button[type=submit]").click();
    await page.getByText("Sales").first().waitFor();
  })();
  await s.beat("signedin", async () => {
    await s.click(site.getByRole("button", { name: /account/i }).first(), { on: "her own name" });
    await s.wait(2.4);
    await s.press("Escape");
    await ben;
  });
  await s.beat("admin", async () => {
    await s.click(site.getByRole("link", { name: "Admin" }).or(site.getByRole("button", { name: "Admin" })).first(), { on: "the admin" });
    await s.click(site.getByText("Users", { exact: true }).first(), { on: "everyone" });
    await s.wait(1);
  });

  // ---- for real ------------------------------------------------------------------------
  await s.show(shell.page);
  await s.beat("tls", async () => {
    await shell.run("clear", { cps: 30 });
    await shell.run("grep -A 5 '# caddy:' compose.yaml", { cps: 20 });
  });

  const end = await s.card({ kicker: "Build and ship data apps with AI", title: "Who's coming in first?", url: "exuvia.run" });
  await s.show(end);
  await s.beat("outro");
}
