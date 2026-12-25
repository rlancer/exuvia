import type { DataCatalog, IntegrationOffer } from "./api";

/** One table that can be browsed, whichever catalog it is in. */
export interface Dataset {
  key: string;
  /** The catalog's ID and name. */
  source: string;
  sourceName: string;
  title: string;
  description: string;
  topic: string;
  /** Where the catalog's explorer opens on it. No table while the catalog can't preview one. */
  at: { schema: string; table?: string };
  /** The variables its catalog still needs before it can be read. */
  missing: string[];
}

/** What the data sources page is narrowed to. */
export interface Find {
  typed: string;
  topic: string | null;
  /** Whether every dataset is listed, rather than the first few. */
  all: boolean;
}

export const NO_FIND: Find = { typed: "", topic: null, all: false };

/** Every dataset the catalogs name: tables, templates and example tables, those that can be read now first. */
export function datasetsOf(catalogs: DataCatalog[]): Dataset[] {
  const out: Dataset[] = [];
  for (const c of catalogs) {
    const add = (title: string, schema: string, table: string, it: { description?: string; topic?: string }) =>
      out.push({
        key: `${c.id}/${schema}/${title}`,
        source: c.id,
        sourceName: c.name,
        title,
        description: it.description ?? "",
        topic: it.topic ?? "",
        at: c.ready ? { schema, table } : { schema },
        missing: c.ready ? [] : c.missing_env,
      });
    const named = (schema: string, name: string) => (schema === "main" ? name : `${schema}.${name}`);
    for (const t of c.tables ?? []) add(named(t.schema, t.name), t.schema, t.name, t);
    for (const t of c.templates ?? []) add(`${named(t.schema, t.name)}(${Object.keys(t.params).join(", ")})`, t.schema, t.name, t);
    for (const t of c.sample_tables ?? []) {
      const dot = t.name.indexOf(".");
      if (t.schema && t.table) add(t.schema, t.schema, t.table, t);
      // As exuvia/catalogs.py splits an example table's name.
      else add(t.name, dot < 0 ? "default" : t.name.slice(0, dot), t.name.slice(dot + 1), t);
    }
  }
  return out.sort((a, b) => Number(a.missing.length > 0) - Number(b.missing.length > 0));
}

/** Whether every word typed is in one of these texts. */
export function has(typed: string, ...texts: string[]): boolean {
  const all = texts.join(" ").toLowerCase();
  return typed
    .toLowerCase()
    .split(/\s+/)
    .every((w) => all.includes(w));
}

export const findDatasets = (datasets: Dataset[], { typed, topic }: Find): Dataset[] =>
  datasets.filter((d) => (!topic || d.topic === topic) && has(typed, d.title, d.description, d.topic, d.sourceName));

export const topicsOf = (datasets: Dataset[]): string[] => [...new Set(datasets.map((d) => d.topic).filter(Boolean))].sort();

/** Where an admin sets a provider up: its install dialog on the admin page (`AdminIntegrations` opens it). */
export const setUpUrl = (offer: IntegrationOffer) => `/admin?section=integrations&install=${encodeURIComponent(offer.id)}`;
