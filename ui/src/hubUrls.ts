/** Where the hub's pages are, for the links to them. */

export const workbenchUrl = (id: string) => `/p/${encodeURIComponent(id)}/`;
/** One editable table's own page (TableApp.tsx). */
export const tableUrl = (id: string, table: string) => `${workbenchUrl(id)}?table=${encodeURIComponent(table)}`;
/** A project's workbench from the admin page: an admin opens it with their admin access (exuvia/server.py `admin_access`). */
export const adminUrl = (id: string, hash = "") => `${workbenchUrl(id)}?admin=1${hash}`;
/** Where an admin finds a project (`q`: its id or name) among all of the hub's. */
export const adminProjects = (q?: string) => `/admin?section=projects${q ? `&q=${encodeURIComponent(q)}` : ""}`;
