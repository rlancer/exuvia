/**
 * What exuvia comes with, read from the manifests the package itself reads (`exuvia/plugins`, `catalog_plugins` and
 * `mcp_plugins`), so the connectors and datasets pages name the same ones the workbench does.
 */
interface Plugin {
  id: string;
  name: string;
  description: string;
}
interface Listed {
  name: string;
  description?: string;
  topic?: string;
}
export interface CatalogManifest extends Plugin {
  auth: "none" | "oauth" | "env";
  default_alias: string;
  integration_id?: string;
  setup_notes?: string;
  env_vars?: { name: string; required?: boolean; description?: string }[];
  tables?: (Listed & { schema?: string; uri: string; format: string })[];
  templates?: (Listed & { schema?: string; uri_template: string; params: Record<string, string>; format: string })[];
  sample_tables?: (Listed & { schema?: string; table?: string })[];
}
interface McpPreset {
  name: string;
  title: string;
  description: string;
}

const read = <T,>(files: Record<string, T>): T[] => Object.keys(files).sort().map((f) => files[f]);

export const catalogs = read(import.meta.glob<CatalogManifest>("../../../exuvia/catalog_plugins/*.json", { eager: true, import: "default" }));
export const plugins = read(import.meta.glob<Plugin>("../../../exuvia/plugins/*.json", { eager: true, import: "default" }));
export const mcpPresets = read(import.meta.glob<McpPreset>("../../../exuvia/mcp_plugins/*.json", { eager: true, import: "default" }));
if (!catalogs.length || !plugins.length || !mcpPresets.length) throw new Error("No manifests found in exuvia/: the site lists what they name.");
