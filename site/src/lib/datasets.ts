import { catalogs, type CatalogManifest } from "./manifests";

/** One dataset a bundled catalog names: a page of its own under /datasets/. */
export interface Dataset {
  slug: string;
  /** As SQL reads it, without the catalog's alias. */
  title: string;
  description: string;
  topic: string;
  catalog: CatalogManifest;
  /** Whether it can be read with no account. */
  open: boolean;
  format?: string;
  /** Where the files are, when the manifest says. */
  uri?: string;
  /** What a template takes, with the value each has here. */
  params: [string, string][];
  sql: string;
}

const slugOf = (text: string) => text.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");

function make(catalog: CatalogManifest, item: { description?: string; topic?: string }, title: string, call: string, more: Partial<Dataset> = {}): Dataset {
  if (!item.description || !item.topic) throw new Error(`${catalog.id}: ${title} needs a description and a topic for its page.`);
  return {
    slug: slugOf(title),
    title,
    description: item.description,
    topic: item.topic,
    catalog,
    open: catalog.auth === "none",
    params: [],
    sql: `-- attach: ${catalog.default_alias} = ${catalog.id}\n-- store: view\nselect * from ${catalog.default_alias}.${call}`,
    ...more,
  };
}

const named = (schema: string | undefined, name: string) => (!schema || schema === "main" ? name : `${schema}.${name}`);

export const datasets: Dataset[] = catalogs.flatMap((c) => [
  ...(c.tables ?? []).map((t) => make(c, t, named(t.schema, t.name), named(t.schema, t.name), { format: t.format, uri: t.uri })),
  ...(c.templates ?? []).map((t) => {
    const name = named(t.schema, t.name);
    const args = Object.values(t.params).map((v) => `'${v}'`).join(", ");
    return make(c, t, name, `${name}(${args})`, { format: t.format, uri: t.uri_template, params: Object.entries(t.params) });
  }),
  ...(c.sample_tables ?? []).map((t) => make(c, t, t.table && t.schema ? t.schema : t.name, t.name)),
]);

const slugs = new Set(datasets.map((d) => d.slug));
if (slugs.size !== datasets.length) throw new Error("Two datasets of the bundled catalogs would have the same page.");

export const topics = [...new Set(datasets.map((d) => d.topic))].sort();
