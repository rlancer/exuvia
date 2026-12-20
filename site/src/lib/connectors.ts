import {
  siAnthropic, siClaudecode, siCloudflare, siCursor, siDuckdb, siGooglecloudstorage,
  siDiscord, siMinio, siModelcontextprotocol, siOpenid, siOllama, siMysql, siOpenrouter, siPostgresql, siPython, siSqlite,
  type SimpleIcon,
} from "simple-icons";

type Entry = [name: string, method: string, description: string, docs: string, icon?: SimpleIcon];
const oauth = "deploying/#admin-configured-integrations-oauth-20";
export const catalog: { title: string; entries: Entry[] }[] = [
  {
    title: "Databases and lakes",
    entries: [
      ["PostgreSQL", "DuckDB extension", "Join Postgres tables with project data in SQL.", "attach", siPostgresql],
      ["PostgreSQL", "Hub connection", "Run a read-only query in Postgres with a project grant. The hub keeps the credentials.", "hub/#project-grants-for-secrets-and-databases", siPostgresql],
      ["Oracle", "Hub connection", "Grant a project access to an Oracle account and run native SQL on the database.", "hub/#grant-and-test-an-oracle-connection"],
      ["MySQL", "DuckDB extension", "Query an existing MySQL database by alias.", "attach", siMysql],
      ["SQLite", "DuckDB extension", "Attach a local database file to a SQL node.", "attach", siSqlite],
      ["DuckDB", "Built in", "Query saved outputs or attach another DuckDB file.", "attach", siDuckdb],
      ["MotherDuck", "DuckDB extension", "Use an md: connection to query a hosted database.", "attach"],
      ["DuckLake", "DuckDB extension", "Read tables from a DuckLake catalog.", "attach"],
      ["Apache Iceberg", "DuckDB extension", "Attach an Iceberg catalog by endpoint.", "attach"],
      ["Lobster", "Built in", "Configure the Iceberg lake with project secrets and attach it by name.", "attach"],
    ],
  },
  {
    title: "APIs and accounts",
    entries: [
      ["Moomoo", "Bundled plugin", "Install the read-only OAuth plugin to fetch quotes, option chains and positions.", oauth],
      ["OAuth 2.0", "Hub configuration", "Configure a provider or install a plugin so editors can connect an account per project.", oauth],
      ["REST APIs", "Python package", "Install a client library and fetch records in a Python node.", "packages", siPython],
      ["Desktop sources", "Push nodes", "Send data from a licensed terminal to the hub without moving the client.", "push-nodes"],
    ],
  },
  {
    title: "Object storage",
    entries: [
      ["Amazon S3", "Built in", "Keep outputs in your own bucket using AWS credentials.", "storage"],
      ["Cloudflare R2", "S3 compatible", "Store Parquet files at your account’s R2 endpoint.", "storage", siCloudflare],
      ["Google Cloud Storage", "S3 compatible", "Use the GCS interoperability endpoint with a service account HMAC key.", "storage", siGooglecloudstorage],
      ["MinIO", "S3 compatible", "Point output storage at your self-hosted endpoint.", "storage", siMinio],
    ],
  },
  {
    title: "AI and agents",
    entries: [
      ["Claude Code", "MCP", "Build and test projects from a local or cloud session.", "mcp", siClaudecode],
      ["Cursor", "MCP", "Run nodes and inspect data from your editor.", "mcp", siCursor],
      ["Codex", "MCP", "Give your coding agent tools to edit and verify a project.", "mcp"],
      ["Other MCP clients", "MCP", "Expose exuvia’s workbench tools through the MCP server.", "mcp", siModelcontextprotocol],
      ["Anthropic", "Model provider", "Run the built-in agent with Claude.", "agent", siAnthropic],
      ["OpenRouter", "Model provider", "Select a tool-calling model through OpenRouter.", "agent", siOpenrouter],
      ["Portkey", "Model gateway", "Route agent calls through your gateway.", "agent"],
      ["Ollama", "Model endpoint", "Use a local model that supports function calling.", "deploying/#settings", siOllama],
      ["OpenAI-compatible servers", "Model endpoint", "Point the agent at vLLM, LiteLLM or another compatible server.", "deploying/#settings"],
    ],
  },
  {
    title: "Destinations",
    entries: [
      ["PostgreSQL", "Publishing", "Keep a Postgres table up to date from changed partitions.", "publishing", siPostgresql],
      ["Apache Iceberg", "Publishing", "Publish changes to a REST catalog such as R2 Data Catalog.", "publishing"],
      ["Slack", "Incoming webhook", "Notify a channel about failed runs.", "deploying/#failure-notifications"],
      ["Discord", "Webhook", "Append /slack to the Discord webhook URL to receive failure alerts.", "deploying/#failure-notifications", siDiscord],
      ["Email", "SMTP", "Deliver a scheduled report with a chart or a screenshot.", "node-email"],
      ["Data API", "Built in", "Query across projects from another app with a scoped read-only key.", "hub/#data-api-read-only-keys-for-your-own-apps"],
    ],
  },
  {
    title: "Identity and access",
    entries: [
      ["OpenID Connect", "Hub configuration", "Sign in through an OIDC provider such as Keycloak.", "deploying/#sign-in-with-oidc", siOpenid],
      ["Kerberos", "Deployment", "Give Python clients access to services such as Hive, Impala, HDFS and SQL Server.", "deploying/#kerberos"],
      ["SSO proxy", "Hub configuration", "Use identity headers from a trusted sign-in proxy.", "deploying/#signed-in-users-from-a-proxy"],
    ],
  },
];
