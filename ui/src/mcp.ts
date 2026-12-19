/**
 * How to connect a coding agent to a hub over MCP: the hub's home page shows
 * these. One server covers every project (list_projects, create_project, and
 * each project tool with a `project` argument).
 *
 * The hub is an MCP server itself, at `<hub>/mcp` over Streamable HTTP
 * (exuvia/mcp_http.py), so a client needs only that address and, where the
 * hub has auth, a bearer token. On a hub where people sign in, each person
 * makes an agent token of their own (`token`): it goes into the config as it
 * is, so the commands are copied and pasted with nothing else to set up (Codex
 * reads it from an environment variable), and the agent's work is recorded as
 * theirs. It can be revoked any time.
 *
 * With the hub's shared API token instead, the token stays out of every
 * config: the client runs the local relay (`uvx exuvia mcp --url`, exuvia/
 * mcp_server.py), which reads it from a file only the user can read
 * (EXUVIA_API_TOKEN_FILE; `~` there is the home directory, exuvia/cli.py).
 * HTTP clients have no portable way to read a header from a file. The same
 * file name is in the README's deploy prompt.
 *
 * Claude Code cloud sessions (claude.ai/code) don't see servers added with
 * `claude mcp add --scope user` on someone's own machine: they read a
 * project's committed `.mcp.json`, so the token can't be in it. It comes from
 * an environment variable set in the cloud environment, expanded by Claude
 * Code when a session starts (`${EXUVIA_API_TOKEN:-}`), whichever token the
 * hub takes. `exuvia setup claude --cloud` writes the same file.
 */
export type ConnectClient = "prompt" | "claude" | "claudeCloud" | "codex" | "antigravity" | "json";

export const CONNECT_CLIENTS: { id: ConnectClient; label: string; hint: string }[] = [
  { id: "prompt", label: "Ask your agent", hint: "Paste this into Claude Code, Cursor, Codex, Grok or any coding agent with a terminal: it adds the server itself." },
  { id: "claude", label: "Claude Code", hint: "Run this in a terminal. The tools are there from your next session." },
  { id: "claudeCloud", label: "Claude Code (cloud)", hint: "For claude.ai/code: commit .mcp.json to the repo, and set the token in the cloud environment." },
  { id: "codex", label: "Codex", hint: "Run this in a terminal. The tools are there from your next session." },
  { id: "antigravity", label: "Antigravity", hint: "Use local MCP config for App / CLI / IDE, or a Network secret and repo skill for Remote Agents." },
  { id: "json", label: "JSON config", hint: "Add this under mcpServers in your client's MCP config (Cursor, a project's .mcp.json, ...)." },
];

export interface AntigravitySetup {
  /** Local Antigravity (`~/.gemini/config/mcp_config.json`) snippet. */
  localConfig: string;
  /** CLI command that merges the `exuvia` entry into `~/.gemini/config/mcp_config.json`. */
  localCommand: string;
  /** Network secret fields for Antigravity Project Settings -> Environment (null when hub has no auth). */
  cloudSecret: {
    envVar: string;
    allowedHost: string;
    auth: string;
    value: string;
  } | null;
  /** CLI command that scaffolds `.agents/skills/exuvia/SKILL.md` for Antigravity Remote Agents. */
  cloudCommand: string;
  /** Example `uvx exuvia@latest tool` command for Antigravity Remote Agents. */
  cloudTool: string;
}

export interface ClaudeCloudSetup {
  /** The project's `.mcp.json`, to commit: the token is read from `envVar` when a session starts, never written in. */
  mcpJson: string;
  /** CLI command that writes or merges that `.mcp.json` in the current repo. */
  command: string;
  /** The environment variable to set in the cloud environment's settings (null when the hub has no auth). */
  envVar: { name: string; value: string } | null;
  /** `.claude/settings.json` lines that approve the server, so sessions use it without asking. */
  settings: string;
}

export interface McpSetup {
  /** The MCP server's name in the client. */
  server: string;
  /** The hub's address. */
  url: string;
  /** The hub's own MCP endpoint, when the client connects to it directly; null: through the local relay. */
  endpoint: string | null;
  /** Codex reads a bearer token from an environment variable: how to set it (POSIX shells, Windows). */
  codexToken: { posix: string; windows: string } | null;
  /** Where the token file goes; null when the hub needs no token, or with an agent token. */
  tokenFile: string | null;
  /** A shell command that saves the token there (paste it, Enter, Ctrl-D). */
  saveToken: string | null;
  /** A prompt for any coding agent that sets itself up. */
  prompt: string;
  claude: string;
  /** Claude Code on the web (claude.ai/code): a committed `.mcp.json` and an environment variable. */
  claudeCloud: ClaudeCloudSetup;
  codex: string;
  /** Local Antigravity MCP config and Antigravity Remote Agents (cloud) setup. */
  antigravity: AntigravitySetup;
  /** `mcpServers` JSON for Cursor, a project's .mcp.json and the like. */
  json: string;
}

export const CLOUD_TOKEN_VAR = "EXUVIA_API_TOKEN";

/** The Claude Code cloud setup: the same for every kind of hub but for the token in the variable. */
function claudeCloud(server: string, url: string, token: string | null): ClaudeCloudSetup {
  // `:-` expands an unset variable to nothing instead of failing the file; the hub
  // then answers "no token was sent" (exuvia/routes_auth.py).
  const headers = token !== null ? { headers: { Authorization: `Bearer \${${CLOUD_TOKEN_VAR}:-}` } } : {};
  return {
    mcpJson: JSON.stringify({ mcpServers: { [server]: { type: "http", url: `${url}/mcp`, ...headers } } }, null, 2),
    command: `uvx exuvia@latest setup claude --cloud --url ${url}`,
    envVar: token !== null ? { name: CLOUD_TOKEN_VAR, value: token } : null,
    settings: JSON.stringify({ enabledMcpjsonServers: [server] }, null, 2),
  };
}

/** `exuvia.example.com` or `localhost-7420`: a file name for the hub's token. */
export const hostSlug = (host: string) => host.toLowerCase().replace(/[^a-z0-9.-]+/g, "-");

/** Agent tokens are `exv_` and URL-safe base64: nothing a shell or JSON needs quoted. */
const AGENT_TOKEN = /^exv_[A-Za-z0-9_-]+$/;

export function mcpSetup(o: { origin: string; host: string; auth: boolean; token?: string }): McpSetup {
  const server = "exuvia";
  const url = o.origin;
  if (o.token !== undefined && !AGENT_TOKEN.test(o.token)) throw new Error("not an agent token");
  const token = o.token;
  // Straight to the hub's /mcp unless the shared token has to come from a file.
  if (token || !o.auth) return direct(server, url, o.host, token, o.auth);

  const tokenFile = `~/.config/exuvia/${hostSlug(o.host)}.token`;
  // In a shell, `~` after `=` is not expanded; $HOME is (inside double quotes).
  const envVar = `EXUVIA_API_TOKEN_FILE="$HOME${tokenFile.slice(1)}"`;
  // @latest: a plain `uvx exuvia` runs an exuvia installed with `uv tool
  // install` when there is one, whatever its version, and hub-wide MCP is new.
  const command = ["uvx", "exuvia@latest", "mcp", "--url", url];

  const prompt = [
    `Connect yourself over MCP to the exuvia hub at ${url}, so you have its tools natively from your next session on: every project on it (list_projects, create_project, and each project's tools).`,
    `Add an MCP server named ${server} to your own configuration, with your CLI's own command if it has one, such as \`claude mcp add\` (with --scope user), \`codex mcp add\` or \`grok mcp add\`.`,
    `The server's command: \`${command.join(" ")}\` (\`pipx run exuvia mcp --url ${url}\` without uv).`,
    `Set the environment variable EXUVIA_API_TOKEN_FILE to ${tokenFile}: that file holds the hub's API token and only I can read it.`,
    `If it doesn't exist, ask me to create it; never put the token itself in the configuration and never print it.`,
    `Then check that its \`list_projects\` tool answers, and tell me what you added.`,
  ].join(" ");

  const relayJson = JSON.stringify(
    { mcpServers: { [server]: { command: command[0], args: command.slice(1), env: { EXUVIA_API_TOKEN_FILE: tokenFile } } } },
    null,
    2,
  );

  return {
    server,
    url,
    endpoint: null,
    codexToken: null,
    tokenFile,
    saveToken: `mkdir -p ~/.config/exuvia && (umask 077 && cat > ${tokenFile})`,
    prompt,
    // The name goes first: `--env` takes several values and would swallow it.
    // --scope user: from any folder, not only the one the command ran in.
    claude: `claude mcp add ${server} --scope user --env ${envVar} -- ${command.join(" ")}`,
    // A cloud session has no token file: it sends the shared token straight to /mcp.
    claudeCloud: claudeCloud(server, url, "<hub API token>"),
    codex: `codex mcp add ${server} --env ${envVar} -- ${command.join(" ")}`,
    antigravity: {
      localConfig: relayJson,
      localCommand: `uvx exuvia@latest setup antigravity --url ${url} --token-file ${tokenFile}`,
      cloudSecret: {
        envVar: "EXUVIA_API_TOKEN",
        allowedHost: o.host,
        auth: "Bearer",
        value: "<hub API token>",
      },
      cloudCommand: `uvx exuvia@latest setup antigravity --cloud --url ${url}`,
      cloudTool: `uvx exuvia@latest tool --url ${url} list_projects`,
    },
    json: relayJson,
  };
}

/** A client of the hub's own MCP endpoint, with a person's agent token or none. */
function direct(server: string, url: string, host: string, token: string | undefined, auth: boolean): McpSetup {
  const endpoint = `${url}/mcp`;
  const bearer = token && `Authorization: Bearer ${token}`;
  const prompt = [
    `Connect yourself over MCP to the exuvia hub at ${url}, so you have its tools natively from your next session on: every project on it (list_projects, create_project, and each project's tools).`,
    `It is a remote MCP server (Streamable HTTP) at ${endpoint}: add it to your own configuration as a server named ${server}, with your CLI's own command if it has one, such as \`claude mcp add --transport http --scope user\` or \`codex mcp add ${server} --url ${endpoint}\`. Nothing needs installing.`,
    ...(token
      ? [
          `Send the header \`${bearer}\` with every request: it is my personal agent token for this hub, so the work is recorded as mine.`,
          `If your client only takes the token from an environment variable (Codex: \`--bearer-token-env-var EXUVIA_API_TOKEN\`), tell me to set EXUVIA_API_TOKEN to it myself.`,
          `Don't print it or put it anywhere else.`,
        ]
      : []),
    `Then check that its \`list_projects\` tool answers, and tell me what you added.`,
  ].join(" ");
  return {
    server,
    url,
    endpoint,
    codexToken: token ? { posix: `export EXUVIA_API_TOKEN=${token}`, windows: `setx EXUVIA_API_TOKEN ${token}` } : null,
    tokenFile: null,
    saveToken: null,
    prompt,
    // --header goes last: it takes several values and would swallow the name.
    // --scope user: from any folder, not only the one the command ran in.
    claude: `claude mcp add --transport http --scope user ${server} ${endpoint}${bearer ? ` --header "${bearer}"` : ""}`,
    claudeCloud: claudeCloud(server, url, token ?? (auth ? "<agent token (exv_...)>" : null)),
    codex: `codex mcp add ${server} --url ${endpoint}${token ? " --bearer-token-env-var EXUVIA_API_TOKEN" : ""}`,
    antigravity: {
      localConfig: JSON.stringify(
        { mcpServers: { [server]: { serverUrl: endpoint, ...(bearer ? { headers: { Authorization: `Bearer ${token}` } } : {}) } } },
        null,
        2,
      ),
      localCommand: `uvx exuvia@latest setup antigravity --url ${url}${token ? ` --token ${token}` : ""}`,
      cloudSecret: token
        ? {
            envVar: "EXUVIA_API_TOKEN",
            allowedHost: host,
            auth: "Bearer",
            value: token,
          }
        : null,
      cloudCommand: `uvx exuvia@latest setup antigravity --cloud --url ${url}`,
      cloudTool: `uvx exuvia@latest tool --url ${url} list_projects`,
    },
    json: JSON.stringify(
      { mcpServers: { [server]: { type: "http", url: endpoint, ...(bearer ? { headers: { Authorization: `Bearer ${token}` } } : {}) } } },
      null,
      2,
    ),
  };
}
