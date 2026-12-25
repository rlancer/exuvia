import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { DataCatalog, IntegrationOffer, InvalidCatalog, ProjectIntegration } from "./api";
import { datasetsOf, findDatasets, NO_FIND, topicsOf, type Find } from "./dataCatalog";
import { mergeDataSources, SourcesOverviewPane } from "./DataSources";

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

  it("asks for the connection, not for the variable it sets", () => {
    const status = (missing_env: string[]) =>
      mergeDataSources(
        [catalog({ id: "google_sheets", auth: "oauth", integration_id: "google_sheets", ready: false, missing_env })],
        [integration({ id: "google_sheets", env_var: "GOOGLE_SHEETS_ACCESS_TOKEN" })],
      )[0].statusLabel;
    expect(status(["GOOGLE_SHEETS_ACCESS_TOKEN"])).toBe("Not connected");
    expect(status(["GOOGLE_SHEETS_ACCESS_TOKEN", "OTHER"])).toBe("Connect OAuth · needs OTHER");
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

describe("SourcesOverviewPane", () => {
  const drawn = (invalid: InvalidCatalog[]) =>
    renderToStaticMarkup(
      createElement(SourcesOverviewPane, {
        publicSources: mergeDataSources([catalog({})], []),
        connectedSources: [],
        offers: { can_install: false, plugins: [] },
        find: NO_FIND,
        onFind: () => {},
        invalid,
        loading: false,
        canEdit: true,
        connecting: null,
        onSelect: () => {},
        onConnect: () => {},
        onInstall: () => {},
      }),
    );

  it("names each catalog file that is not valid and says why, beside the ones that are", () => {
    const html = drawn([
      { file: "catalogs/broken.json", id: "broken", error: "It is not JSON that can be read: Expecting value" },
      { file: "catalogs/public_s3.json", id: "public_s3", error: "Catalog name is required." },
    ]);
    expect(html).toContain("2 catalog files are not valid");
    for (const text of ["catalogs/broken.json", "Expecting value", "catalogs/public_s3.json", "Catalog name is required."]) {
      expect(html).toContain(text);
    }
    expect(html).toContain("Public S3 &amp; Open Data");
    expect(drawn([{ file: "catalogs/broken.json", id: "broken", error: "No." }])).toContain("A catalog file is not valid");
  });

  it("says nothing of invalid files when there are none", () => {
    const html = drawn([]);
    expect(html).toContain("Public S3 &amp; Open Data");
    expect(html).not.toContain("not valid");
  });

  it("shows Connect for an editor on a locked project while hiding Install catalog", () => {
    const html = renderToStaticMarkup(
      createElement(SourcesOverviewPane, {
        publicSources: [],
        connectedSources: mergeDataSources([], [integration({ id: "schwab", name: "Charles Schwab", connected: false })]),
        offers: { can_install: false, plugins: [] },
        find: NO_FIND,
        onFind: () => {},
        invalid: [],
        loading: false,
        canEdit: false,
        canConnect: true,
        connecting: null,
        onSelect: () => {},
        onConnect: () => {},
        onInstall: () => {},
      }),
    );
    expect(html).toContain("Charles Schwab");
    expect(html).toContain("Connect");
    expect(html).not.toContain("Install catalog");
  });
});

const OPEN = catalog({
  tables: [
    { schema: "climate", name: "stations", uri: "s3://x/a.csv", format: "csv", description: "Weather stations.", topic: "Climate" },
    { schema: "main", name: "plain", uri: "s3://x/b.csv", format: "csv" },
  ],
  templates: [{ schema: "taxi", name: "yellow", uri_template: "https://x/{month}", params: { month: "2024-01" }, format: "parquet", topic: "Transport" }],
});
const HF = catalog({ id: "huggingface", name: "Hugging Face", sample_tables: [{ name: "csv('a/b', 'c.csv')", schema: "a/b", table: "c.csv", topic: "Text" }] });
const BQ = catalog({
  id: "bigquery_public",
  name: "BigQuery Public Data",
  auth: "oauth",
  integration_id: "bigquery",
  ready: false,
  missing_env: ["BIGQUERY_BILLING_PROJECT"],
  sample_tables: [{ name: "noaa_gsod.gsod2024", description: "Daily weather.", topic: "Climate" }],
});

describe("datasetsOf", () => {
  const all = datasetsOf([BQ, OPEN, HF]);

  it("lists every table, template and example table, with where its catalog's explorer opens on it", () => {
    expect(all.map((d) => [d.source, d.title, d.at])).toEqual([
      ["public_s3", "climate.stations", { schema: "climate", table: "stations" }],
      ["public_s3", "plain", { schema: "main", table: "plain" }],
      ["public_s3", "taxi.yellow(month)", { schema: "taxi", table: "yellow" }],
      ["huggingface", "a/b", { schema: "a/b", table: "c.csv" }],
      // Not set up yet: last, and opened on its dataset, as there are no rows to show.
      ["bigquery_public", "noaa_gsod.gsod2024", { schema: "noaa_gsod" }],
    ]);
    expect(topicsOf(all)).toEqual(["Climate", "Text", "Transport"]);
  });

  it("finds by topic and by every word typed", () => {
    const titles = (find: Partial<Find>) => findDatasets(all, { ...NO_FIND, ...find }).map((d) => d.title);
    expect(titles({ typed: "weather" })).toEqual(["climate.stations", "noaa_gsod.gsod2024"]);
    expect(titles({ typed: "Weather  bigquery " })).toEqual(["noaa_gsod.gsod2024"]);
    expect(titles({ topic: "Transport" })).toEqual(["taxi.yellow(month)"]);
    expect(titles({ topic: "Transport", typed: "weather" })).toEqual([]);
  });
});

describe("the catalog", () => {
  const schwab = { id: "schwab", name: "Charles Schwab", description: "Accounts and quotes." };
  const bigquery = { id: "bigquery", name: "Google BigQuery", description: "Your own tables." };
  const drawn = (plugins: IntegrationOffer[], can_install: boolean, find: Partial<Find> = {}) => {
    const sources = mergeDataSources([OPEN, BQ], [], plugins);
    return renderToStaticMarkup(
      createElement(SourcesOverviewPane, {
        publicSources: sources.filter((s) => s.group === "public"),
        connectedSources: sources.filter((s) => s.group === "connected"),
        offers: { can_install, plugins },
        find: { ...NO_FIND, ...find },
        onFind: () => {},
        invalid: [],
        loading: false,
        canEdit: true,
        connecting: null,
        onSelect: () => {},
        onConnect: () => {},
        onInstall: () => {},
      }),
    );
  };

  it("shows a provider the hub has not set up: to an admin with the way to, to others with who to ask", () => {
    const editor = drawn([schwab], false);
    expect(editor).toContain("Charles Schwab");
    expect(editor).toContain("An admin of this hub can set it up");
    expect(editor).not.toContain("/admin");
    expect(drawn([schwab], true)).toContain("/admin?section=integrations&amp;install=schwab");
  });

  it("leaves the sign-in of a catalog to that catalog", () => {
    expect(drawn([bigquery], true)).not.toContain("Not set up yet");
    expect(mergeDataSources([BQ], [], [bigquery])[0].offer).toBe(bigquery);
  });

  it("narrows every section to what is typed", () => {
    const html = drawn([schwab], false, { typed: "weather" });
    expect(html).toContain("climate.stations");
    for (const gone of ["taxi.yellow", "Charles Schwab", "Connections &amp; OAuth"]) expect(html).not.toContain(gone);
    expect(drawn([schwab], false, { typed: "zzz" })).toContain("Nothing matches “zzz”");
  });
});
