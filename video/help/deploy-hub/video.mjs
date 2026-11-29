/**
 * Deploy a hub: the published image (ghcr.io/rlancer/exuvia) brought up with
 * deploy/compose.yaml, downloaded from GitHub as the deploying docs say,
 * opened with its token, and then put behind a sign-in: Dex (standing in for
 * a company's accounts) and oauth2-proxy, added by a Compose override file,
 * with the hub on EXUVIA_AUTH=headers.
 *
 * Everything on screen is real: Docker runs on this machine (the recording
 * needs a running Docker daemon with Compose), the containers are the
 * published ones, and the browser signs in through the proxy.
 */
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const DOCS = "exuvia.lobster.mp/docs/deploying";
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
     redirectURIs: ["http://localhost:4180/oauth2/callback"]}
`;
export const OVERRIDE = `services:
  hub:
    ports: !reset []
    environment:
      EXUVIA_AUTH: headers
      EXUVIA_AUTH_USER_HEADER: X-Forwarded-Email
      EXUVIA_ADMINS: ana@example.com
  dex:
    image: ghcr.io/dexidp/dex:v2.44.0
    command: dex serve /etc/dex.yaml
    volumes: ["./dex.yaml:/etc/dex.yaml:ro"]
    ports: ["5556:5556"]
  sign-in:
    image: quay.io/oauth2-proxy/oauth2-proxy:v7.12.0
    ports: ["4180:4180"]
    environment:
      OAUTH2_PROXY_COOKIE_SECRET: \${COOKIE_SECRET:?}
    command:
      - --http-address=0.0.0.0:4180
      - --upstream=http://hub:7420
      - --provider=oidc
      - --client-id=exuvia
      - --client-secret=demo-secret
      - --oidc-issuer-url=http://localhost:5556/dex
      - --skip-oidc-discovery
      - --login-url=http://localhost:5556/dex/auth
      - --redeem-url=http://dex:5556/dex/token
      - --oidc-jwks-url=http://dex:5556/dex/keys
      - --email-domain=*
      - --cookie-secure=false
      - --skip-provider-button
      - --approval-prompt=auto
      - --skip-auth-route=^/mcp/?$
      - --skip-auth-route=^/p/[^/]+/mcp/?$
      - --skip-auth-route=^/api/data/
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
    env: { ...process.env, EXUVIA_API_TOKEN: "x", COOKIE_SECRET: "x" },
  });
  fs.rmSync(dir, { recursive: true, force: true });
}

export default async function film(s, { stage }) {
  const home = stage;
  const dir = path.join(home, "hub");
  cleanSlate(dir);

  const card = await s.card({ kicker: "exuvia tutorial", title: "Deploy a hub", url: DOCS });
  const shell = await s.terminal({ port: 7431, home, title: "~ — bash" });

  await s.show(card);
  s.start();
  await s.beat("intro");

  // ---- the Compose file ----------------------------------------------------
  await s.show(shell.page);
  await s.beat("download", async () => {
    await shell.run("mkdir hub && cd hub");
    await s.said("Download it");
    await shell.run(`curl -O ${COMPOSE_URL}`, { cps: 30 });
  });
  await s.beat("look", async () => {
    await shell.run("clear", { cps: 12 });
    await shell.run("sed -n '/^services:/,/healthcheck:/p' compose.yaml");
  });

  // ---- a token, and up -------------------------------------------------------
  await s.beat("token", async () => {
    await shell.run("clear", { cps: 12 });
    await s.said("Make a random one");
    await shell.run('echo "EXUVIA_API_TOKEN=$(openssl rand -hex 16)" > .env');
  });
  await s.beat("up", async () => {
    await shell.run("docker compose up -d --wait --pull always", { timeout: 600000 });
  });
  await s.beat("health", async () => {
    await shell.run("curl -s localhost:7420/healthz; echo");
  });

  // ---- the hub in a browser ------------------------------------------------------
  const token = fs.readFileSync(path.join(dir, ".env"), "utf8").match(/EXUVIA_API_TOKEN=(\w+)/)[1];
  const app = await s.newPage("http://localhost:7420/");
  await app.getByLabel("API token").waitFor();
  await s.show(app);
  await s.beat("open", async () => {
    await s.click(app.getByLabel("API token"));
    await s.type(token, { cps: 40 });
    await s.click(app.getByRole("button", { name: "Continue" }));
  });
  await s.beat("home", async () => {
    const create = app.getByRole("button", { name: "New project" }).last();
    await create.waitFor();
    await s.hover(create, 0.5);
    await s.said("Make one");
    await s.click(create);
    const dialog = app.getByRole("dialog");
    await s.click(dialog.getByPlaceholder("Market research"));
    await s.type("Sales");
    await s.wait(0.4);
    await s.click(dialog.getByRole("button", { name: "Create and open" }));
  });
  await s.beat("workbench", async () => {
    await app.waitForURL(/\/p\/sales\//);
    await app.getByRole("tab", { name: /^Graph/ }).waitFor();
    await s.wait(1);
  });

  // ---- a sign-in in front ----------------------------------------------------------
  await s.show(shell.page);
  await s.beat("why", async () => {
    await shell.run("clear", { cps: 12 });
  });
  await s.beat("dex", async () => {
    await shell.paste(heredoc("dex.yaml", DEX_YAML));
    await s.wait(0.6);
  });
  await s.beat("override", async () => {
    await shell.run("clear", { cps: 12 });
    await shell.paste(heredoc("compose.override.yaml", OVERRIDE));
    await s.wait(1);
    await shell.run("clear", { cps: 12 });
    await s.said("three things");
    await shell.run("head -7 compose.override.yaml");
  });
  await s.beat("up2", async () => {
    await shell.run('echo "COOKIE_SECRET=$(openssl rand -hex 16)" >> .env');
    await s.said("Then bring");
    await shell.run("docker compose up -d --wait", { timeout: 600000 });
  });

  // ---- signing in -------------------------------------------------------------------
  const site = await s.newPage();
  await s.show(site);
  await s.beat("signin", async () => {
    await site.goto("http://localhost:4180/");
    await site.locator("input[name=login]").waitFor();
    await s.wait(0.6);
    await s.click(site.locator("input[name=login]"));
    await s.type("ana@example.com", { cps: 20 });
    await s.click(site.locator("input[name=password]"));
    await s.type("demo", { cps: 10 });
    await s.click(site.locator("button[type=submit]"));
    await site.waitForURL(/localhost:4180\//);
  });
  await s.beat("signedin", async () => {
    await site.getByText("Sales").first().waitFor();
    await s.wait(0.5);
    const account = site.getByRole("button", { name: /account/i }).first();
    await s.click(account);
    await s.wait(1.6);
    await s.press("Escape");
  });
  await s.beat("admin", async () => {
    await s.click(site.getByRole("link", { name: "Admin" }).or(site.getByRole("button", { name: "Admin" })).first());
    await s.wait(0.6);
    await s.said("Users lists");
    await s.click(site.getByText("Users", { exact: true }).first());
    await s.wait(1);
  });

  const end = await s.card({ kicker: "exuvia docs", title: "Where to go next", url: DOCS });
  await s.show(end);
  await s.beat("outro");
}
