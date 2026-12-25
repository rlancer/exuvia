import { lazy, Suspense, useEffect, useState } from "react";
import { access, HUB_PROJECT, type Access } from "./api";
import { AccessContext, accessState, NoAccess, RunConfirm } from "./Access";
import { appFrameOf, appViewOf } from "./appMode";

// Each is its own download: a view as an app needs none of the workbench
// (its canvas, editors and inspector), and the workbench none of the app.
const loadWorkbench = () => import("./App");
const loadAppView = () => import("./AppView");
const Workbench = lazy(() => loadWorkbench().then((m) => ({ default: m.Workbench })));
const AppView = lazy(loadAppView);

/** `?app=<view>`: that one view as an app, without the workbench (AppView.tsx). */
const appView = appViewOf(location.search);
/** `?frame=hub`: keep the hub top bar and left nav around the app view. */
const appFrame = appFrameOf(location.search);

/**
 * A project's page: its workbench (App.tsx), or one view as an app. On a hub
 * it first asks what this page may do there (exuvia/sharing.py): someone the
 * project isn't shared with gets a page to request access, a viewer gets the
 * workbench without what would change it.
 */
export default function ProjectPage() {
  const [acc, setAcc] = useState<Access | null | undefined>(HUB_PROJECT ? undefined : null);
  useEffect(() => {
    // Fetched while the hub says what this page may do, not after (a failure shows when it renders).
    (appView ? loadAppView() : loadWorkbench()).catch(() => {});
    // An older server has no /access: it shares nothing, so the page can do everything.
    if (HUB_PROJECT) access().then(setAcc).catch(() => setAcc(null));
  }, []);
  if (acc === undefined) return null;
  if (acc && acc.role === null) return <NoAccess access={acc} />;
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
