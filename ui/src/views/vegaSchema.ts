/**
 * Views (and the agent writing them) often name Vega-Lite 5 in a spec's
 * `$schema`, while the runtime bundles Vega-Lite 6. A v5 spec draws the same
 * on 6, but vega-embed warns that the versions differ, and that warning lands
 * in the view's console, where the agent reads it as a problem. Naming the
 * version the runtime has keeps it quiet.
 */
export const VEGA_LITE_SCHEMA = "https://vega.github.io/schema/vega-lite/v6.json";

const V5 = /\/schema\/vega-lite\/v5(\.\d+)*\.json$/;

/** `spec` with a Vega-Lite 5 `$schema` named as the bundled 6; anything else as it is. */
export function onBundledVegaLite<T>(spec: T): T {
  if (!spec || typeof spec !== "object") return spec;
  const schema = (spec as { $schema?: unknown }).$schema;
  return typeof schema === "string" && V5.test(schema) ? { ...spec, $schema: VEGA_LITE_SCHEMA } : spec;
}
