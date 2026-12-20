import { describe, expect, it } from "vitest";
import type { DataCatalog, ProjectIntegration } from "./api";
import { mergeDataSources } from "./DataSources";

function catalog(overrides: Partial<DataCatalog>): DataCatalog {
  return {
    id: "public_s3",
    name: "Public S3 & Open Data",
    description: "Open Parquet tables on S3",
    kind: "declarative",
    auth: "none",
    default_alias: "open",
    ready: true,
    missing_env: [],
    table_count: 3,
    attach_line: "-- attach: open = public_s3",
    example_sql: "select * from open.nyc_taxi.yellow_2024_01 limit 20",
    removable: false,
    ...overrides,
  };
}

function integration(overrides: Partial<ProjectIntegration>): ProjectIntegration {
  return {
    id: "bigquery",
    name: "Google BigQuery",
    description: "BigQuery OAuth 2.0",
    mode: "oauth",
    env_var: "BIGQUERY_ACCESS_TOKEN",
    callback_url: "https://hub.example/cb",
    connected: false,
    account: null,
    expires_at: null,
    expired: false,
    has_refresh_token: false,
    connected_at: null,
    connected_by: null,
    ...overrides,
  };
}

describe("mergeDataSources", () => {
  it("groups zero-config catalogs under public and pairs OAuth integrations with their catalog without duplicating", () => {
    const merged = mergeDataSources(
      [
        catalog({ id: "public_s3", name: "Public S3 & Open Data", auth: "none", ready: true, table_count: 4 }),
        catalog({
          id: "bigquery_public",
          name: "BigQuery Public Data",
          kind: "connector",
          auth: "oauth",
          integration_id: "bigquery",
          ready: true,
          missing_env: [],
          table_count: 0,
        }),
      ],
      [
        integration({ id: "bigquery", connected: true, account: "alice@example.com" }),
        integration({ id: "github", name: "GitHub", env_var: "GITHUB_TOKEN", connected: false }),
      ],
    );

    expect(merged.map((s) => [s.id, s.group, s.state, s.statusLabel])).toEqual([
      ["bigquery_public", "connected", "ready", "Connected as alice@example.com"],
      ["public_s3", "public", "ready", "4 datasets"],
      ["github", "connected", "none", "Not connected"],
    ]);
    // BigQuery OAuth integration is paired into bigquery_public, not duplicated.
    expect(merged.find((s) => s.id === "bigquery")).toBeUndefined();
    expect(merged.find((s) => s.id === "bigquery_public")?.integration?.id).toBe("bigquery");
  });

  it("surfaces expired or broken OAuth integrations first with error state", () => {
    const merged = mergeDataSources(
      [
        catalog({
          id: "bigquery_public",
          name: "BigQuery Public Data",
          kind: "connector",
          auth: "oauth",
          integration_id: "bigquery",
          ready: true,
        }),
      ],
      [integration({ id: "bigquery", connected: true, expired: true, needs_reconnect: true })],
    );

    expect(merged[0].state).toBe("failed");
    expect(merged[0].broken).toBe(true);
    expect(merged[0].statusLabel).toBe("Needs reconnect");
  });
});
