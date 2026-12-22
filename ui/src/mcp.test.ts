import { describe, expect, it } from "vitest";
import { CONNECT_CLIENTS, hostSlug, mcpSetup, needsUv } from "./mcp";

const base = { origin: "https://exuvia.example.com", host: "exuvia.example.com" };

describe("MCP setup for a hub", () => {
  it("lists Antigravity among the ConnectDialog client tabs, and one Claude Code tab for local and cloud", () => {
    expect(CONNECT_CLIENTS.map((c) => c.id)).toEqual(["prompt", "claude", "codex", "antigravity", "json"]);
    expect(CONNECT_CLIENTS.find((c) => c.id === "antigravity")?.label).toBe("Antigravity");
    expect(CONNECT_CLIENTS.find((c) => c.id === "claude")?.label).toBe("Claude Code");
  });

  it("keeps the hub's shared token in a file, read by the local relay", () => {
    const s = mcpSetup({ ...base, auth: true });
    expect(s.server).toBe("exuvia");
    expect(s.url).toBe("https://exuvia.example.com");
    expect(s.endpoint).toBeNull();
    expect(s.codexToken).toBeNull();
    expect(s.codexHelper).toBeNull();
    expect(s.claude).toBe(
      'claude mcp add exuvia --scope user --env EXUVIA_API_TOKEN_FILE="$HOME/.config/exuvia/exuvia.example.com.token" -- uvx exuvia@latest mcp --url https://exuvia.example.com',
    );
    expect(s.codex).toBe(
      'codex mcp add exuvia --env EXUVIA_API_TOKEN_FILE="$HOME/.config/exuvia/exuvia.example.com.token" -- uvx exuvia@latest mcp --url https://exuvia.example.com',
    );
    expect(JSON.parse(s.json)).toEqual({
      mcpServers: {
        exuvia: {
          command: "uvx",
          args: ["exuvia@latest", "mcp", "--url", "https://exuvia.example.com"],
          env: { EXUVIA_API_TOKEN_FILE: "~/.config/exuvia/exuvia.example.com.token" },
        },
      },
    });
    expect(JSON.parse(s.antigravity.localConfig)).toEqual(JSON.parse(s.json));
    expect(s.antigravity.localCommand).toBe(
      "uvx exuvia@latest setup antigravity --url https://exuvia.example.com --token-file ~/.config/exuvia/exuvia.example.com.token",
    );
    expect(s.antigravity.cloudSecret).toEqual({
      envVar: "EXUVIA_API_TOKEN",
      allowedHost: "exuvia.example.com",
      auth: "Bearer",
      value: "<hub API token>",
    });
    expect(s.antigravity.cloudCommand).toBe("uvx exuvia@latest setup antigravity --cloud --url https://exuvia.example.com");
    expect(s.antigravity.cloudTool).toBe("uvx exuvia@latest tool --url https://exuvia.example.com list_projects");
    expect(s.saveToken).toEqual({
      posix: "mkdir -p ~/.config/exuvia && (umask 077 && cat > ~/.config/exuvia/exuvia.example.com.token)",
      windows:
        'New-Item -ItemType Directory -Force "$HOME/.config/exuvia" | Out-Null; Read-Host "Token" | Set-Content "$HOME/.config/exuvia/exuvia.example.com.token"',
    });
    expect(s.prompt).toContain("ask me before installing uv");
    expect(s.prompt).toContain("every project on it");
    expect(s.prompt).toContain("EXUVIA_API_TOKEN_FILE to ~/.config/exuvia/exuvia.example.com.token");
    expect(s.prompt).toContain("never print it");
    expect(s.prompt).toContain("`uvx exuvia@latest mcp --url https://exuvia.example.com`");
  });

  it("connects straight to the hub's /mcp when the hub has no token", () => {
    const s = mcpSetup({ ...base, auth: false });
    expect(s.endpoint).toBe("https://exuvia.example.com/mcp");
    expect(s.tokenFile).toBeNull();
    expect(s.saveToken).toBeNull();
    expect(s.codexToken).toBeNull();
    expect(s.codexHelper).toBeNull();
    expect(s.claude).toBe("claude mcp add --transport http --scope user exuvia https://exuvia.example.com/mcp");
    expect(s.codex).toBe("codex mcp add exuvia --url https://exuvia.example.com/mcp");
    expect(JSON.parse(s.json)).toEqual({ mcpServers: { exuvia: { type: "http", url: "https://exuvia.example.com/mcp" } } });
    expect(JSON.parse(s.antigravity.localConfig)).toEqual({
      mcpServers: { exuvia: { serverUrl: "https://exuvia.example.com/mcp" } },
    });
    expect(s.antigravity.localCommand).toBe("uvx exuvia@latest setup antigravity --url https://exuvia.example.com");
    expect(s.antigravity.cloudSecret).toBeNull();
    expect(s.antigravity.cloudCommand).toBe("uvx exuvia@latest setup antigravity --cloud --url https://exuvia.example.com");
    expect(s.antigravity.cloudTool).toBe("uvx exuvia@latest tool --url https://exuvia.example.com list_projects");
    expect(s.prompt).not.toContain("TOKEN");
    expect(s.prompt).not.toContain("uvx");
  });

  it("puts a person's agent token in place and offers Codex http_headers_helper without putting the secret in config or args", () => {
    const token = "exv_AbC-d_123";
    const s = mcpSetup({ ...base, auth: true, token });
    expect(s.endpoint).toBe("https://exuvia.example.com/mcp");
    expect(s.tokenFile).toBeNull();
    expect(s.saveToken).toBeNull();
    // --header after the name and the URL: it takes several values.
    expect(s.claude).toBe(
      'claude mcp add --transport http --scope user exuvia https://exuvia.example.com/mcp --header "Authorization: Bearer exv_AbC-d_123"',
    );
    // Codex prefers OS credential store + http_headers_helper (no token in command args or config.toml).
    expect(s.codexHelper).toEqual({
      token,
      command: "uvx exuvia@latest setup codex --url https://exuvia.example.com",
      configToml:
        '[mcp_servers.exuvia]\nurl = "https://exuvia.example.com/mcp"\nhttp_headers_helper = "uvx exuvia@latest mcp-headers --url https://exuvia.example.com"',
      envFallback: {
        posix: "export EXUVIA_API_TOKEN=exv_AbC-d_123",
        windows: "setx EXUVIA_API_TOKEN exv_AbC-d_123",
        command: "codex mcp add exuvia --url https://exuvia.example.com/mcp --bearer-token-env-var EXUVIA_API_TOKEN",
      },
    });
    expect(s.codexHelper?.command).not.toContain(token);
    expect(s.codexHelper?.configToml).not.toContain(token);
    // Environment variable fallback stays available for automation and older Codex clients.
    expect(s.codex).toBe("codex mcp add exuvia --url https://exuvia.example.com/mcp --bearer-token-env-var EXUVIA_API_TOKEN");
    expect(s.codexToken).toEqual({ posix: "export EXUVIA_API_TOKEN=exv_AbC-d_123", windows: "setx EXUVIA_API_TOKEN exv_AbC-d_123" });
    expect(JSON.parse(s.json)).toEqual({
      mcpServers: { exuvia: { type: "http", url: "https://exuvia.example.com/mcp", headers: { Authorization: `Bearer ${token}` } } },
    });
    expect(JSON.parse(s.antigravity.localConfig)).toEqual({
      mcpServers: { exuvia: { serverUrl: "https://exuvia.example.com/mcp", headers: { Authorization: `Bearer ${token}` } } },
    });
    expect(s.antigravity.localCommand).toBe(
      `uvx exuvia@latest setup antigravity --url https://exuvia.example.com --token ${token}`,
    );
    expect(s.antigravity.cloudSecret).toEqual({
      envVar: "EXUVIA_API_TOKEN",
      allowedHost: "exuvia.example.com",
      auth: "Bearer",
      value: token,
    });
    expect(s.antigravity.cloudCommand).toBe("uvx exuvia@latest setup antigravity --cloud --url https://exuvia.example.com");
    expect(s.antigravity.cloudTool).toBe("uvx exuvia@latest tool --url https://exuvia.example.com list_projects");
    expect(s.prompt).toContain(`Authorization: Bearer ${token}`);
    expect(s.prompt).toContain("https://exuvia.example.com/mcp");
    expect(s.prompt).toContain('http_headers_helper = "uvx exuvia@latest mcp-headers --url https://exuvia.example.com"');
    expect(s.prompt).toContain("uvx exuvia@latest setup codex --url https://exuvia.example.com");
    expect(s.prompt).toContain("remove any old `bearer_token_env_var`");
    expect(s.prompt).toContain("fully quit and relaunch Codex from an updated environment");
    expect(s.prompt).not.toContain("TOKEN_FILE");
    // A hub with no shared token still needs the person's token.
    expect(mcpSetup({ ...base, auth: false, token }).claude).toContain("Bearer exv_AbC-d_123");
  });

  describe("Claude Code cloud sessions", () => {
    const cloudJson = (headers: object) => ({
      mcpServers: { exuvia: { type: "http", url: "https://exuvia.example.com/mcp", ...headers } },
    });
    const fromEnv = { headers: { Authorization: "Bearer ${EXUVIA_API_TOKEN:-}" } };

    it("never writes the agent token into the committed .mcp.json, only into the environment variable", () => {
      const token = "exv_AbC-d_123";
      const c = mcpSetup({ ...base, auth: true, token }).claudeCloud;
      expect(c.mcpJson).not.toContain(token);
      expect(JSON.parse(c.mcpJson)).toEqual(cloudJson(fromEnv));
      expect(c.envVar).toEqual({ name: "EXUVIA_API_TOKEN", value: token });
      expect(c.command).toBe("uvx exuvia@latest setup claude --cloud --url https://exuvia.example.com");
      expect(JSON.parse(c.settings)).toEqual({ enabledMcpjsonServers: ["exuvia"] });
    });

    it("sends the hub's shared token straight to /mcp, since a cloud session has no token file", () => {
      const c = mcpSetup({ ...base, auth: true }).claudeCloud;
      expect(JSON.parse(c.mcpJson)).toEqual(cloudJson(fromEnv));
      expect(c.mcpJson).not.toContain("TOKEN_FILE");
      expect(c.envVar).toEqual({ name: "EXUVIA_API_TOKEN", value: "<hub API token>" });
    });

    it("needs no header or variable when the hub has no auth", () => {
      const c = mcpSetup({ ...base, auth: false }).claudeCloud;
      expect(JSON.parse(c.mcpJson)).toEqual(cloudJson({}));
      expect(c.envVar).toBeNull();
    });
  });

  it("says uv is needed exactly where exuvia's own command line runs", () => {
    const own = mcpSetup({ ...base, auth: true, token: "exv_AbC-d_123" });
    // Straight to the hub: nothing on the machine but the agent.
    for (const text of [own.claude, own.json, own.claudeCloud.mcpJson, own.antigravity.localConfig, own.codexHelper!.envFallback.command])
      expect(needsUv(text)).toBe(false);
    for (const text of [own.codexHelper!.command, own.antigravity.localCommand, own.antigravity.cloudCommand, own.claudeCloud.command])
      expect(needsUv(text)).toBe(true);
    // The shared token comes from a file, which only the relay reads.
    const shared = mcpSetup({ ...base, auth: true });
    for (const text of [shared.claude, shared.codex, shared.json, shared.antigravity.localConfig]) expect(needsUv(text)).toBe(true);
    const open = mcpSetup({ ...base, auth: false });
    for (const text of [open.claude, open.codex, open.json]) expect(needsUv(text)).toBe(false);
  });

  it("only takes agent tokens, which need no quoting", () => {
    expect(() => mcpSetup({ ...base, auth: true, token: "exv_a; rm -rf ~" })).toThrow();
    expect(() => mcpSetup({ ...base, auth: true, token: "s3cret" })).toThrow();
  });

  it("names token files after the hub's host", () => {
    expect(hostSlug("localhost:7420")).toBe("localhost-7420");
    expect(hostSlug("Exuvia.Example.com")).toBe("exuvia.example.com");
  });
});
