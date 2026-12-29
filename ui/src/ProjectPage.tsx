import { lazy, Suspense, useEffect, useState } from "react";
import { access, HUB_PROJECT, type Access } from "./api";
import { AccessContext, accessState, NoAccess, RunConfirm } from "./Access";
import { appFrameOf, appViewOf, tableOf } from "./appMode";

// Each is its own download: a view as an app needs none of the workbench
// (its canvas, editors and inspector), and the workbench none of the app.
const loadWorkbench = () => import("./App");
const loadAppView = () => import("./AppView");
const Workbench = lazy(() => loadWorkbench().then((m) => ({ default: m.Workbench })));
const AppView = lazy(loadAppView);
const loadTableApp = () => import("./TableApp");
const TableApp = lazy(loadTableApp);

/** `?app=<view>`: that one view as an app, without the workbench (AppView.tsx). */
const appView = appViewOf(location.search);
/** `?table=<name>`: that one editable table, for whoever fills it in (TableApp.tsx). */
const tableAsked = tableOf(location.search);
/** `?frame=hub`: keep the hub top bar and left nav around the app view. */
const appFrame = appFrameOf(location.search);

/**
 * A project's page: its workbench (App.tsx), or one view as an app. On a hub
 * it first asks what this page may do there (exuvia/sharing.py): someone the
 * project isn't shared with gets a page to request access, a viewer gets the
 * workbench without what would change it, and someone given only a table to
 * fill in gets that table.
 */
export default function ProjectPage() {
  const [acc, setAcc] = useState<Access | null | undefined>(HUB_PROJECT ? undefined : null);
  useEffect(() => {
    // Fetched while the hub says what this page may do, not after (a failure shows when it renders).
    (appView ? loadAppView() : tableAsked ? loadTableApp() : loadWorkbench()).catch(() => {});
    // An older server has no /access: it shares nothing, so the page can do everything.
    if (HUB_PROJECT) access().then(setAcc).catch(() => setAcc(null));
  }, []);
  if (acc === undefined) return null;
  const given = acc?.tables ?? [];
  const reads = !acc || (acc.role !== null && acc.role !== "app_reader");
  const oneApp = acc?.role === "app_reader" && acc.app_access?.views.length === 1;
  // Without a role on the project, its address opens what they were given of it.
  const table = tableAsked ?? (reads || appView || oneApp ? null : (given[0] ?? null));
  if (table && !appView && (reads || given.includes(table)))
    return (
      <AccessContext.Provider value={accessState(acc)}>
        <RunConfirm>
          <Suspense fallback={null}>
            <TableApp key={table} table={table} />
          </Suspense>
        </RunConfirm>
      </AccessContext.Provider>
    );
  if (acc && acc.role === null)
    return <NoAccess access={acc} error={given.length ? `You can fill in ${given.join(", ")} here, and open nothing else of this project.` : undefined} />;
  if (acc && acc.role === "app_reader") {
    const allowed = acc.app_access?.views ?? [];
    const target = appView && allowed.includes(appView) ? appView : !appView && allowed.length === 1 ? allowed[0] : null;
    if (!target) {
      return (
        <NoAccess
          access={acc}
          error="Your access is limited to specific published apps. Open one of the app links shared with you."
        />
      );
    }
    return (
      <AccessContext.Provider value={accessState(acc)}>
        <Suspense fallback={null}>
          <AppView view={target} />
        </Suspense>
      </AccessContext.Provider>
    );
  }
  return (
    <AccessContext.Provider value={accessState(acc)}>
      <RunConfirm>
        <Suspense fallback={null}>{appView ? <AppView view={appView} frame={appFrame} /> : <Workbench />}</Suspense>
      </RunConfirm>
    </AccessContext.Provider>
  );
}
