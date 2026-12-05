import type { Params } from "./views/protocol";

/**
 * Where a host action leads (exuvia/hosting.py, EXUVIA_ACTIONS): its URL
 * with `{project}` as the project's id and `{params}` as the run parameters
 * in view that differ from their defaults (a JSON object), each URL-encoded.
 */
export function hostActionUrl(template: string, project: string, params: Params): string {
  return template
    .replaceAll("{project}", encodeURIComponent(project))
    .replaceAll("{params}", encodeURIComponent(JSON.stringify(params)));
}
