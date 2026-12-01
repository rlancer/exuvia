import { createContext, useContext, useEffect, useMemo, useRef, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars } from "@astryxdesign/core/theme/tokens.stylex";
import { HStack } from "@astryxdesign/core/HStack";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Text } from "@astryxdesign/core/Text";
import { Tooltip } from "@astryxdesign/core/Tooltip";
import { useAccess } from "../Access";
import { api, HUB_PROJECT, type Project, type ProjectView } from "../api";
import { projectRoot } from "../appMode";
import type { DocLinkHandlers } from "../Doc";
import { docNameOf, docPathOf } from "../docLinks";
import { format, type Route } from "../route";
import { ViewBridge, frameDocument, type FrameStatus, type ViewSource } from "./host";
import type { OpenKind, Params, ParamsState } from "./protocol";

/*
 * Where a view runs, wherever it is shown: Views mode, a view as an app
 * (AppView.tsx) and a view pinned on the canvas or in the notebook
 * (PinnedView.tsx). The sandboxed frame, the live nodes it refreshes and the
 * indicator that says so.
 */

/**
 * Live nodes (`live=True`): opening a view, or showing it at other
 * parameters, re-runs the live nodes it depends on. The view renders what is
 * stored at once and updates when the new outputs land. Returns the read
 * nodes being re-run (by that or by any other run), for the indicator and
 * the view's `useRefreshing()`; empty when nothing is on its way.
 * `params` null: not known yet, ask nothing.
 */
export function useLiveRefresh(view: ProjectView | null, params: Params | null): string[] {
  const name = view?.name ?? null;
  const live = (view?.live?.length ?? 0) > 0;
  const key = params === null ? null : JSON.stringify(params);
  // "asking": the request is out. A view: the answer came while that
  // snapshot was shown, which predates the runs; the next one shows them.
  const [waiting, setWaiting] = useState<"asking" | ProjectView | null>(null);
  const shown = useRef(view);
  shown.current = view;
  useEffect(() => {
    if (!name || !live || key === null) return;
    let on = true;
    setWaiting("asking");
    api.refreshView(name, JSON.parse(key) as Params).then(
      (r) => on && setWaiting(r.started.length ? shown.current : null),
      (e: Error) => {
        if (!on) return;
        setWaiting(null);
        console.warn(`Could not refresh the live nodes of ${name}: ${e.message}`);
      },
    );
    return () => {
      on = false;
      setWaiting(null);
    };
  }, [name, live, key]);
  useEffect(() => {
    if (waiting !== null && waiting !== "asking" && waiting !== view) setWaiting(null);
  }, [view, waiting]);
  return useMemo(() => {
    if (!view) return [];
    if (waiting === "asking" || waiting === view) return view.reads;
    return view.outputs.filter((o) => busy(o.state)).map((o) => o.node);
  }, [view, waiting]);
}

/** Opens what a view links to (`open`, `<Link>`); rejects with why when there is nothing by that name. */
export type ViewOpener = (kind: OpenKind, target: string) => Promise<void>;

/**
 * How the page around a view opens its links: the workbench switches to the
 * node, view or document, as a `[[doc:…]]` link in a document does. Where
 * nothing provides one, a link leaves for the workbench at that address.
 */
export const ViewOpenContext = createContext<ViewOpener | null>(null);

/** An opener that checks `project` has what is named, then hands it to `to`. */
export function projectOpener(project: Pick<Project, "nodes" | "views">, to: DocLinkHandlers): ViewOpener {
  return async (kind, target) => {
    if (kind === "node") {
      if (!project.nodes.some((n) => n.name === target)) throw new Error(`No node ${target} in this project.`);
      return to.onOpenNode(target);
    }
    if (kind === "view") {
      if (!(project.views ?? []).some((v) => v.name === target)) throw new Error(`No view ${target} in this project.`);
      return to.onOpenView(target);
    }
    const path = docPathOf(target);
    if (!path) throw new Error(`${target} is not a document name: README, plan or research/notes.`);
    const { docs } = await api.docs();
    if (!docs.some((d) => d.path === path)) throw new Error(`No document ${docNameOf(path)} in this project.`);
    to.onOpenDoc(path);
  };
}

/** The workbench's address for what a view links to (`#docs/plan`, `#files/nodes/prices.py`, `#views/board`). */
export function workbenchAddress(kind: OpenKind, target: string, nodeKind: "python" | "sql" = "python"): string {
  const route: Route =
    kind === "doc"
      ? { page: "docs", doc: docNameOf(docPathOf(target) ?? target) }
      : kind === "view"
        ? { page: "views", view: target }
        : { page: "file", path: `nodes/${target}.${nodeKind === "sql" ? "sql" : "py"}` };
  return projectRoot(HUB_PROJECT) + format(route);
}

/** Link handlers that leave for the workbench, on what is opened: a view shown as an app (`?app=`). */
export function workbenchLinks(project: Pick<Project, "nodes">): DocLinkHandlers {
  const go = (kind: OpenKind, target: string) => {
    const node = project.nodes.find((n) => n.name === target);
    location.assign(workbenchAddress(kind, target, node?.kind));
  };
  return { onOpenNode: (n) => go("node", n), onOpenView: (v) => go("view", v), onOpenDoc: (path) => go("doc", path) };
}

/** Without an opener: the workbench at the address, unchecked. */
const leave: ViewOpener = async (kind, target) => location.assign(workbenchAddress(kind, target));

/** A read node being re-run: its output is on its way. */
export const busy = (state: string) => state === "running" || state === "queued";

/** "Refreshing", while what a view reads is being re-run and it shows the last output. */
export function Refreshing(props: { view: ProjectView; nodes: string[]; xstyle?: stylex.StyleXStyles }) {
  if (!props.nodes.length) return null;
  const live = props.view.live ?? [];
  const tip = live.length
    ? `Showing the last output while the live data is refreshed (${live.join(", ")}); the view updates when it lands`
    : `Showing the last output while ${props.nodes.join(", ")} re-run${props.nodes.length === 1 ? "s" : ""}; the view updates when it lands`;
  return (
    <Tooltip content={tip}>
      <HStack gap={1.5} vAlign="center" xstyle={props.xstyle}>
        <Spinner size="sm" aria-label="Refreshing" />
        <Text type="supporting" color="secondary">
          Refreshing
        </Text>
      </HStack>
    </Tooltip>
  );
}

/**
 * Reports one version of a view's frame to the server (`api.reportView`):
 * that it rendered, once, and each error after it, up to a few. Never fails
 * the view: a report that does not get through is dropped.
 */
function reporter(name: string, hash: string): (s: FrameStatus) => void {
  let rendered = false;
  let errors = 0;
  return (s) => {
    if ("error" in s) {
      if (++errors > 5) return;
      api.reportView(name, { hash, phase: s.phase, error: s.error, file: s.file }).catch(() => {});
    } else if (s.phase === "rendered" && !rendered) {
      rendered = true;
      api.reportView(name, { hash, phase: "rendered" }).catch(() => {});
    }
  };
}

/** The sandboxed iframe and its bridge. Remounted when the view's files change. */
export function ViewFrame(props: {
  view: ProjectView;
  params: ParamsState;
  dark: boolean;
  /** Kept running but not shown (while the Code pane is open). */
  hidden: boolean;
  /** Read nodes being re-run, for the view's `useRefreshing()`. */
  refreshing?: string[];
  onParams: (p: Params) => Promise<ParamsState>;
  onStatus: (s: FrameStatus) => void;
  /** Files and data from elsewhere: a timeline post's view, pinned. Its renders are not reported (they are not the view's current version). */
  source?: ViewSource;
}) {
  const ref = useRef<HTMLIFrameElement>(null);
  const bridge = useRef<ViewBridge | null>(null);
  const latest = useRef(props);
  latest.current = props;
  const opener = useRef<ViewOpener>(leave);
  opener.current = useContext(ViewOpenContext) ?? leave;
  // Someone who can change the project tells the server what the view did:
  // its code runs only here, so this is how the agent learns it crashed.
  const { canEdit } = useAccess();
  const report = useRef(canEdit);
  report.current = canEdit;

  useEffect(() => {
    const p = latest.current;
    // The frame is remounted for each version of the view (its key is the hash).
    const tell = reporter(p.view.name, p.view.hash);
    const b = new ViewBridge(ref.current!, p.view, p.params, p.dark, {
      setParams: (x) => latest.current.onParams(x),
      onStatus: (s) => {
        if (report.current && !p.source) tell(s);
        latest.current.onStatus(s);
      },
      source: p.source,
      open: (kind, target) => opener.current(kind, target),
    });
    bridge.current = b;
    b.setRefreshing(p.refreshing ?? []);
    const stop = b.start();
    // Only now load the document: its bootstrap's first message must find
    // the bridge listening.
    ref.current!.srcdoc = frameDocument();
    return () => {
      stop();
      bridge.current = null;
    };
  }, []);

  useEffect(() => bridge.current?.update(props.view, props.params), [props.view, props.params]);
  useEffect(() => bridge.current?.setTheme(props.dark), [props.dark]);
  const refreshing = (props.refreshing ?? []).join();
  useEffect(() => bridge.current?.setRefreshing(refreshing ? refreshing.split(",") : []), [refreshing]);

  return (
    <iframe
      ref={ref}
      {...stylex.props(styles.frame, props.hidden && styles.hidden)}
      title={props.view.title || props.view.name}
      sandbox="allow-scripts"
      referrerPolicy="no-referrer"
      hidden={props.hidden}
    />
  );
}

const styles = stylex.create({
  frame: {
    display: "block",
    flexGrow: 1,
    minHeight: 0,
    width: "100%",
    borderWidth: 0,
    backgroundColor: colorVars["--color-background-body"],
  },
  hidden: { display: "none" },
});
