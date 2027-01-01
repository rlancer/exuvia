import type { ImageMetadata } from "astro";
import {
  siAnthropic, siClaudecode, siClickhouse, siCloudflare, siCursor, siDuckdb, siGooglebigquery, siGooglecloudstorage, siGooglesheets,
  siDiscord, siHuggingface, siMinio, siModelcontextprotocol, siOpenid, siOllama, siMysql, siOpenrouter, siPostgresql, siPython, siSqlite,
  type SimpleIcon,
} from "simple-icons";

import alpaca from "../assets/connectors/alpaca.svg";
import amazonS3 from "../assets/connectors/amazons3.svg";
import codex from "../assets/connectors/codex.svg";
import dataApi from "../assets/connectors/data-api.svg";
import desktop from "../assets/connectors/desktop.svg";
import ducklake from "../assets/connectors/ducklake.svg";
import email from "../assets/connectors/email.svg";
import iceberg from "../assets/connectors/iceberg.svg";
import kalshi from "../assets/connectors/kalshi.png";
import kerberos from "../assets/connectors/kerberos.jpg";
import lobster from "../assets/connectors/lobster.svg";
import moomoo from "../assets/connectors/moomoo.svg";
import motherduck from "../assets/connectors/motherduck.svg";
import oauth from "../assets/connectors/oauth.svg";
import openAI from "../assets/connectors/openai.svg";
import oracle from "../assets/connectors/oracle.svg";
import portkey from "../assets/connectors/portkey.png";
import publicData from "../assets/connectors/public-data.svg";
import schwab from "../assets/connectors/schwab.png";
import slack from "../assets/connectors/slack.svg";
import sso from "../assets/connectors/sso.svg";
import { catalogs, mcpPresets, plugins } from "./manifests";

export type ConnectorIcon = SimpleIcon | ImageMetadata;
/** `docs` is a docs page, or a path of the site when it starts with a slash. */
type Entry = [name: string, method: string, description: string, docs: string, icon: ConnectorIcon];
const oauthDocs = "deploying/#admin-configured-integrations-oauth-20";

/** The mark of each thing exuvia bundles, by its manifest's ID, and the name to show where the mark's own is better. */
const MARKS: Record<string, [icon: ConnectorIcon, name?: string]> = {
  bigquery_public: [siGooglebigquery, "Google BigQuery"],
  clickhouse: [siClickhouse],
  google_sheets: [siGooglesheets],
  huggingface: [siHuggingface],
  iceberg_rest: [iceberg, "Apache Iceberg"],
  kalshi: [kalshi],
  moomoo: [moomoo],
  public_s3: [publicData],
  schwab: [schwab],
};
function bundled(id: string, name: string, method: string, description: string, docs: string): Entry {
  const mark = MARKS[id];
  if (!mark) throw new Error(`exuvia bundles ${id}, which has no mark for the connectors page: add one to MARKS in src/lib/connectors.ts.`);
  return [mark[1] ?? name, method, description, docs, mark[0]];
}
const CATALOG_DOCS: Record<string, string> = { google_sheets: "data-sources/#google-sheets", public_s3: "/datasets/" };
const bundledCatalogs = catalogs.map((c) =>
  bundled(c.id, c.name, c.integration_id ? "Catalog + OAuth" : "Catalog plugin", c.description, CATALOG_DOCS[c.id] ?? "data-sources/#bundled-data-catalogs"));
const PLUGIN_DOCS: Record<string, string> = {
  schwab: "data-sources/#charles-schwab",
};
// A plugin that is a catalog's sign-in is in that catalog's entry.
const bundledPlugins = plugins
  .filter((p) => !catalogs.some((c) => c.integration_id === p.id))
  .map((p) => bundled(p.id, p.name, "OAuth plugin", p.description, PLUGIN_DOCS[p.id] ?? oauthDocs));
const bundledServers = mcpPresets.map((m) => bundled(m.name, m.title, "MCP server", m.description, "agent/#outside-mcp-servers"));
export const catalog: { title: string; entries: Entry[] }[] = [
  {
    title: "Databases and lakes",
    entries: [
      ["PostgreSQL", "DuckDB extension", "Join Postgres tables with project data in SQL.", "attach", siPostgresql],
      ["PostgreSQL", "Hub connection", "Run a read-only query in Postgres with a project grant. The hub keeps the credentials.", "hub/#project-grants-for-secrets-and-databases", siPostgresql],
      ["Oracle", "Hub connection", "Grant a project access to an Oracle account and run native SQL on the database.", "hub/#grant-and-test-an-oracle-connection", oracle],
      ["ClickHouse", "Hub connection", "Run a read-only query in ClickHouse with a project grant. The hub keeps the credentials.", "hub/#project-grants-for-secrets-and-databases", siClickhouse],
      ["MySQL", "DuckDB extension", "Query an existing MySQL database by alias.", "attach", siMysql],
      ["SQLite", "DuckDB extension", "Attach a local database file to a SQL node.", "attach", siSqlite],
      ["DuckDB", "Built in", "Query saved outputs or attach another DuckDB file.", "attach", siDuckdb],
      ["MotherDuck", "DuckDB extension", "Use an md: connection to query a hosted database.", "attach", motherduck],
      ["DuckLake", "DuckDB extension", "Read tables from a DuckLake catalog.", "attach", ducklake],
      ["Lobster", "Built in", "Configure the Iceberg lake with project secrets and attach it by name.", "attach", lobster],
      ...bundledCatalogs,
    ],
  },
  {
    title: "APIs and accounts",
    entries: [
      ["Alpaca", "Python connector", "Historical US stock, ETF and crypto bars, with the API keys Alpaca’s CLI and MCP server use.", "data-sources/#alpaca", alpaca],
      ["Kalshi", "API key", "Public market prices without a key, or your own balance, positions and fills with signed API key requests in Python.", "data-sources/#kalshi", kalshi],
      ...bundledPlugins,
      ...bundledServers,
      ["OAuth 2.0", "Hub configuration", "Configure a provider or install a plugin so editors connect accounts in Data → Connections & OAuth.", oauthDocs, oauth],
      ["REST APIs", "Python package", "Install a client library and fetch records in a Python node.", "packages", siPython],
      ["Desktop sources", "Push nodes", "Send data from a licensed terminal to the hub without moving the client.", "push-nodes", desktop],
    ],
  },
  {
    title: "Object storage",
    entries: [
      ["Amazon S3", "Built in", "Keep outputs in your own bucket using AWS credentials.", "storage", amazonS3],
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
      ["Codex", "MCP", "Give your coding agent tools to edit and verify a project.", "mcp", codex],
      ["Other MCP clients", "MCP", "Expose exuvia’s workbench tools through the MCP server.", "mcp", siModelcontextprotocol],
      ["Anthropic", "Model provider", "Run the built-in agent with Claude.", "agent", siAnthropic],
      ["OpenRouter", "Model provider", "Select a tool-calling model through OpenRouter.", "agent", siOpenrouter],
      ["Portkey", "Model gateway", "Route agent calls through your gateway.", "agent", portkey],
      ["Ollama", "Model endpoint", "Use a local model that supports function calling.", "deploying/#settings", siOllama],
      ["OpenAI-compatible servers", "Model endpoint", "Point the agent at vLLM, LiteLLM or another compatible server.", "deploying/#settings", openAI],
    ],
  },
  {
    title: "Destinations",
    entries: [
      ["PostgreSQL", "Publishing", "Keep a Postgres table up to date from changed partitions.", "publishing", siPostgresql],
      ["Apache Iceberg", "Publishing", "Publish changes to a REST catalog such as R2 Data Catalog.", "publishing", iceberg],
      ["ClickHouse", "Publishing", "Replace only the changed partitions of a ClickHouse table.", "publishing/#clickhouse", siClickhouse],
      ["Slack", "Incoming webhook", "Notify a channel about failed runs.", "deploying/#failure-notifications", slack],
      ["Discord", "Webhook", "Append /slack to the Discord webhook URL to receive failure alerts.", "deploying/#failure-notifications", siDiscord],
      ["Email", "SMTP", "Deliver a scheduled report with a chart or a screenshot.", "node-email", email],
      ["Data API", "Built in", "Query across projects from another app with a scoped read-only key.", "hub/#data-api-read-only-keys-for-your-own-apps", dataApi],
    ],
  },
  {
    title: "Identity and access",
    entries: [
      ["OpenID Connect", "Hub configuration", "Sign in through an OIDC provider such as Keycloak.", "deploying/#sign-in-with-oidc", siOpenid],
      ["Kerberos", "Deployment", "Give Python clients access to services such as Hive, Impala, HDFS and SQL Server.", "deploying/#kerberos", kerberos],
      ["SSO proxy", "Hub configuration", "Use identity headers from a trusted sign-in proxy.", "deploying/#signed-in-users-from-a-proxy", sso],
    ],
  },
];
