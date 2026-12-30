import { createContext, useContext, useEffect, useMemo, useRef, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars } from "@astryxdesign/core/theme/tokens.stylex";
import { AlertDialog } from "@astryxdesign/core/AlertDialog";
import { HStack } from "@astryxdesign/core/HStack";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Text } from "@astryxdesign/core/Text";
import { Tooltip } from "@astryxdesign/core/Tooltip";
import { useToast } from "@astryxdesign/core/Toast";
import { ChatRequest, useAccess, useChatRequest, type AccessState } from "../Access";
import { useAwake } from "../awake";
import { api, HUB_PROJECT, integrationApi, streamAgent, type Project, type ProjectAction, type ProjectIntegration, type ProjectView } from "../api";
import { appUrl, projectRoot } from "../appMode";
import { appUpdateMode } from "../appRefresh";
import type { DocLinkHandlers } from "../Doc";
import { docNameOf, docPathOf } from "../docLinks";
import { runIntegrationConnect } from "../integrationRunner";
import { format, type Route } from "../route";
import { declined } from "../runGate";
import { notifyError } from "../toast";
import { copyText } from "../ui/useCopy";
import { ViewAgent } from "./agentChat";
import { ViewBridge, frameDocument, type FrameStatus, type PageActions, type ViewSource } from "./host";
import {
  ACTION_KINDS,
  type ActionKind,
  type AgentContext,
  type ActionResult,
  type ConnectResult,
  type ConsoleMessage,
  type ExternalLinkResult,
  type OpenKind,
  type Params,
  type ParamsState,
  type RunResult,
  type Surface,
  type ViewIntegration,
  type ViewSession,
} from "./protocol";
import { ViewRunTracker, cloneParams, runNotice } from "./runTracker";
import { ViewTables } from "./tables";
import { logSender, renderId } from "./viewLog";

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

/**
 * What the page around a view says about itself, for the view's
 * `useSession()` and its actions: the project's name, and how it opens its
 * Share dialog for a view (null where this person can't share: no hub, a
 * hub that doesn't share, or only a share link let them in).
 */
export interface ViewPage {
  project: string;
  share: ((view: string) => void) | null;
}

export const ViewPageContext = createContext<ViewPage | null>(null);

/** A name to show for someone signed in, never their email: a user name, else what comes before the @. */
export function displayName(user: { id: string; user: string | null; email: string | null }): string {
  return (user.user || user.email || user.id).split("@")[0] || "someone";
}

/** The parameters that differ from their defaults: what a view's app address carries. A value with no declaration (a timeline post's) is kept. */
export function overridesOf(params: ParamsState): Params {
  const out: Params = {};
  for (const [k, v] of Object.entries(params.params)) {
    const spec = params.specs.find((s) => s.name === k);
    if (!spec || JSON.stringify(v) !== JSON.stringify(spec.default ?? null)) out[k] = v;
  }
  return out;
}

/** Sanitize a hub integration for exposure to a sandboxed view (no emails, env vars, or raw error strings). */
function toViewIntegration(it: ProjectIntegration): ViewIntegration {
  const expired = Boolean(it.expired);
  const needsReconnect = Boolean(it.needs_reconnect ?? (it.connected && (expired || it.refresh_error)));
  return {
    id: it.id,
    name: it.name,
    description: it.description || "",
    connected: Boolean(it.connected),
    expired,
    needsReconnect,
  };
}

/** Why `kind` can't be done for this person on this page, or null when it can (whether the view declares it is the bridge's check). `ai`: there is a model to answer. */
export function actionUnavailable(kind: ActionKind, a: { access: AccessState; page: ViewPage | null; pinned: boolean; hub: boolean; ai?: boolean }): string | null {
  if (kind === "share") {
    if (a.page?.share) return null;
    if (!a.hub) return "Sharing is for projects on a hub: this server has no one to share with.";
    return "Sharing needs someone signed in to the hub, in a hub that shares projects.";
  }
  if (kind === "run") {
    if (a.pinned) return "This view shows one moment: run its nodes from the view's current version.";
    if (!a.access.canRunViews)
      return a.access.access?.can_request
        ? "The project's owner has not let viewers run what its views offer: ask them to, under Request access."
        : "Only an editor of the project can run its nodes: ask its owner for edit access.";
  }
  if (kind === "ask") {
    if (a.pinned) return "This view shows one moment: ask the agent in the view's current version.";
    if (!a.access.canChat)
      return a.access.access?.can_request && !a.access.isAppReader
        ? "The project's owner has not let viewers chat with the agent: ask them to, under Request access."
        : "The agent answers people who can chat with it in this project: ask its owner for access.";
    if (!a.ai) return "No model is set up on this server, so there is no agent to ask.";
  }
  if (kind === "connect") {
    if (a.pinned) return "This view shows one moment: connect integrations from the view's current version.";
    if (!a.hub) return "Integrations are for projects on a hub.";
    if (!a.access.canRun) return "Only an editor of the project can connect integrations: ask its owner for edit access.";
  }
  return null;
}

/** Whether this person may change a table's rows: an editor, or somebody given the table (exuvia/table_grants.py). */
const fills = (a: AccessState, table: string) => a.canRun || !!a.access?.tables?.includes(table);

/** Bring nodes `view` reads up to date from the page around it: as the view offers it, for a viewer (`offersRun`). */
export const runReads = (view: Pick<ProjectView, "name">, nodes: string[], overrides: Params, access: AccessState) =>
  access.canRun ? api.runWith(nodes, overrides) : api.runView(view.name, nodes, overrides);

/** Whether the page around `view` has a run button for this person: an editor's always, a viewer's where the view offers runs and the owner lets them. */
export const offersRun = (view: Pick<ProjectView, "actions">, access: AccessState): boolean =>
  access.canRun || (access.canRunViews && !!view.actions?.includes("run"));

/** What the view is told about who is looking and where (`useSession`). */
export function viewSession(a: {
  view: Pick<ProjectView, "name" | "actions">;
  access: AccessState;
  page: ViewPage | null;
  surface: Surface;
  params: ParamsState;
  /** A timeline post's view, or one shown in the agent's chat: it shows one moment and runs nothing. */
  pinned: boolean;
  hubProject: string | null;
  origin: string;
  /** There is a model to answer what the view asks. */
  ai?: boolean;
  /** Where they stand with the owner on chatting with the agent (`useChatRequest`). */
  chatRequest?: ViewSession["chatRequest"];
}): ViewSession {
  const who = a.access.access?.user ?? null;
  const declared = a.view.actions ?? [];
  const actions = Object.fromEntries(
    ACTION_KINDS.map((k) => [k, declared.includes(k) && actionUnavailable(k, { ...a, hub: !!a.hubProject }) === null]),
  ) as Record<ActionKind, boolean>;
  return {
    user: who ? { id: who.uid, name: displayName(who) } : null,
    role: a.access.role,
    link: !!a.access.access?.link,
    project: { id: a.hubProject, name: a.page?.project ?? a.hubProject ?? "" },
    hub: !!a.hubProject,
    surface: a.surface,
    address: appUrl(a.origin, a.hubProject, a.view.name, overridesOf(a.params)),
    actions,
    chatRequest: declared.includes("ask") && !a.pinned && !actions.ask ? (a.chatRequest ?? null) : null,
  };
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
 * Reports one version of a view's frame to the server: that it rendered,
 * once, and each error after it, up to a few (`api.reportView`); and its
 * console, with every error in its place among what was logged
 * (`api.logView`). Never fails the view: a report that does not get through
 * is dropped.
 */
function reporter(name: string, hash: string): { status: (s: FrameStatus) => void; console: (m: ConsoleMessage) => void; stop: () => void } {
  let rendered = false;
  let errors = 0;
  const render = renderId();
  const log = logSender((entries) => api.logView(name, { hash, render, entries }));
  return {
    status: (s) => {
      if ("error" in s) {
        log.add({ level: "error", text: s.error, file: s.file, line: s.line, phase: s.phase, ms: s.ms });
        if (++errors > 5) return;
        api.reportView(name, { hash, phase: s.phase, error: s.error, file: s.file, line: s.line }).catch(() => {});
      } else if (s.phase === "rendered" && !rendered) {
        rendered = true;
        api.reportView(name, { hash, phase: "rendered" }).catch(() => {});
      }
    },
    console: (m) => log.add(m),
    stop: () => log.flush(),
  };
}

/** For tests: render a declared `@exuvia.action(confirm=...)` template with plain-text argument values. */
export function formatActionConfirm(
  actionName: string,
  template: string | null | undefined,
  args: Record<string, unknown>,
): string {
  const entries = Object.entries(args);
  const argSummary = entries.length
    ? entries
        .map(([k, v]) => `${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`)
        .join("\n")
    : "";
  if (template && template.trim()) {
    const rendered = template.replace(/\{([a-zA-Z_][a-zA-Z0-9_]*)\}/g, (full, key: string) => {
      if (!(key in args)) return full;
      const val = args[key];
      return typeof val === "string" ? val : JSON.stringify(val);
    });
    return argSummary ? `${rendered}\n\n${argSummary}` : rendered;
  }
  return argSummary ? `Run action ${actionName} with:\n\n${argSummary}` : `Run project action ${actionName}?`;
}

/** The sandboxed iframe and its bridge. Remounted when the view's files change. */
export function ViewFrame(props: {
  view: ProjectView;
  /** Declared project actions (`actions/<name>.py`), for confirmation prompts. */
  actions?: ProjectAction[];
  params: ParamsState;
  dark: boolean;
  /** Kept running but not shown (while the Code pane is open). */
  hidden: boolean;
  /** Read nodes being re-run, for the view's `useRefreshing()`. */
  refreshing?: string[];
  onParams: (p: Params) => Promise<ParamsState>;
  onStatus: (s: FrameStatus) => void;
  /** Files and data from elsewhere: a timeline post's view, pinned, or one in the agent's chat. Its renders are not reported (they are not the view's current version). */
  source?: ViewSource;
  /** Where it is shown, for the view's `useSession()`: Views mode (the default), an app, the canvas or notebook, a timeline post, the agent's chat. */
  surface?: Surface;
  /** What the view wrote to its console. */
  onConsole?: (m: ConsoleMessage) => void;
  /** What the view tells the agent of itself (`useAgentContext`); null when it says nothing, or is gone. */
  onContext?: (context: AgentContext | null) => void;
  /** The frame's bridge once it is listening, for a script to be replayed in it (ViewTask.tsx). */
  onBridge?: (b: ViewBridge) => void;
}) {
  const ref = useRef<HTMLIFrameElement>(null);
  const bridge = useRef<ViewBridge | null>(null);
  const tracker = useRef<ViewRunTracker | null>(null);
  const latest = useRef(props);
  latest.current = props;
  const opener = useRef<ViewOpener>(leave);
  opener.current = useContext(ViewOpenContext) ?? leave;
  // Someone who can change the project tells the server what the view did:
  // its code runs only here, so this is how the agent learns it crashed.
  const access = useAccess();
  const { canEdit } = access;
  const report = useRef(canEdit);
  report.current = canEdit;
  const page = useContext(ViewPageContext);
  // Whether there is a model to answer: asked only for a view with a chat of its own, for someone who may use it or ask to.
  const [ai, setAi] = useState(false);
  const chats = !props.source && (access.canChat || !!access.access?.can_request) && !!props.view.actions?.includes("ask");
  useEffect(() => {
    if (!chats) return;
    let on = true;
    api.config().then((c) => on && setAi(c.ai_enabled), () => {});
    return () => {
      on = false;
    };
  }, [chats]);
  const chatRequest = useChatRequest(ai);
  const [requesting, setRequesting] = useState(false);
  const said = useRef<AgentContext | null>(null);
  const session = viewSession({
    view: props.view,
    access,
    page,
    surface: props.surface ?? (props.source ? "timeline" : "workbench"),
    params: props.params,
    pinned: !!props.source,
    hubProject: HUB_PROJECT,
    origin: location.origin,
    ai,
    chatRequest,
  });
  const sessionKey = JSON.stringify(session);
  const now = useRef({ session, access, page, ai });
  now.current = { session, access, page, ai };
  // Runs this view asked for, by what they run: "starting", then the id they are tracked by. They start one after
  // another, so a project that asks before each run (runGate.ts) asks about one at a time.
  const runs = useRef(new Map<string, string>());
  const lastStart = useRef<Promise<unknown>>(Promise.resolve());
  const showToast = useToast();
  // An external HTTPS citation verified by the server, awaiting trusted confirmation (#738).
  const [askedExternal, setAskedExternal] = useState<{
    url: string;
    origin: string;
    verified_from_output: boolean;
    node?: string | null;
    column?: string | null;
    answer: (r: ExternalLinkResult) => void;
  } | null>(null);
  const askedExternalRef = useRef(askedExternal);
  askedExternalRef.current = askedExternal;
  // An OAuth integration connect requested by the view, awaiting trusted confirmation on the host page.
  const [askedConnect, setAskedConnect] = useState<{
    integration: ProjectIntegration;
    answer: (r: ConnectResult) => void;
    fail: (e: Error) => void;
  } | null>(null);
  const askedConnectRef = useRef(askedConnect);
  askedConnectRef.current = askedConnect;
  // A declared project action requested by the view, awaiting trusted confirmation on the host page.
  const [askedAction, setAskedAction] = useState<{
    name: string;
    args: Record<string, unknown>;
    spec: ProjectAction | null;
    answer: (r: ActionResult) => void;
    fail: (e: Error) => void;
  } | null>(null);
  const askedActionRef = useRef(askedAction);
  askedActionRef.current = askedAction;

  // More than one row a view asks to delete, awaiting a yes.
  type AskedDelete = { table: string; rows: number; answer: Promise<boolean>; say: (yes: boolean) => void };
  const [askedDelete, setAskedDelete] = useState<AskedDelete | null>(null);
  const askedDeleteRef = useRef<AskedDelete | null>(null);
  const answerDelete = (yes: boolean) => {
    askedDeleteRef.current?.say(yes);
    askedDeleteRef.current = null;
    setAskedDelete(null);
  };
  const tables = useRef<ViewTables | null>(null);

  // The view's actions, done in the page's own UI once the bridge lets one through (declared, and a click asked).
  const act = useRef<PageActions>(null!);
  act.current = {
    copyLink: async () => {
      const { address } = now.current.session;
      if (!(await copyText(address))) throw new Error(`The browser did not let the page copy its link: ${address}`);
      return address;
    },
    requestChat: () => {
      if (now.current.session.chatRequest !== "open") throw new Error("There is nothing to ask the project's owner for: useAgent().request is null.");
      setRequesting(true);
    },
    share: async () => {
      const { access: acc, page: pg } = now.current;
      const why = actionUnavailable("share", { access: acc, page: pg, pinned: !!latest.current.source, hub: !!HUB_PROJECT });
      if (why || !pg?.share) throw new Error(why ?? "Sharing isn't offered here.");
      pg.share(latest.current.view.name);
    },
    openExternal: async (req) => {
      if (askedExternalRef.current) throw new Error("The page is already confirming an external citation.");
      const verified = await api.verifyExternalLink(latest.current.view.name, {
        url: req.url,
        node: req.node,
        column: req.column,
        params: Object.keys(req.params).length ? req.params : undefined,
      });
      return new Promise<ExternalLinkResult>((resolve) => {
        let settled = false;
        const answer = (r: ExternalLinkResult) => {
          if (settled) return;
          settled = true;
          resolve(r);
        };
        setAskedExternal({
          url: verified.url,
          origin: verified.origin,
          verified_from_output: verified.verified_from_output,
          node: verified.node,
          column: verified.column,
          answer,
        });
      });
    },
    integrations: async () => {
      const why = actionUnavailable("connect", { access: now.current.access, page: now.current.page, pinned: !!latest.current.source, hub: !!HUB_PROJECT });
      if (why) return [];
      const list = await integrationApi.project();
      return list.map(toViewIntegration);
    },
    connect: async (id) => {
      const why = actionUnavailable("connect", { access: now.current.access, page: now.current.page, pinned: !!latest.current.source, hub: !!HUB_PROJECT });
      if (why) throw new Error(why);
      if (askedConnectRef.current) throw new Error("The page is already asking to connect an integration.");
      const list = await integrationApi.project();
      const target = list.find((it) => it.id === id);
      if (!target) throw new Error(`No integration ${id} is installed on this hub.`);
      return new Promise<ConnectResult>((resolve, reject) => {
        let settled = false;
        const answer = (r: ConnectResult) => {
          if (settled) return;
          settled = true;
          resolve(r);
        };
        const fail = (e: Error) => {
          if (settled) return;
          settled = true;
          reject(e);
        };
        setAskedConnect({ integration: target, answer, fail });
      });
    },
    run: ({ nodes, params, refresh, emptyReason }) => {
      const why = actionUnavailable("run", { access: now.current.access, page: now.current.page, pinned: !!latest.current.source, hub: !!HUB_PROJECT });
      if (why) return Promise.reject(new Error(why));
      if (refresh && !now.current.access.canRun) {
        const e = new Error("Running nodes again that are up to date is for editors of the project: ask its owner for edit access.");
        notifyError("Couldn't start the run", e);
        return Promise.reject(e);
      }
      const bound = cloneParams(params);
      const result = (outcome: RunResult["outcome"], p: Params = bound): RunResult => ({
        outcome,
        started: [],
        requestId: null,
        params: p,
        ...(refresh ? { refresh: true } : {}),
      });
      if (!nodes.length) return Promise.resolve(result(emptyReason ?? "already_fresh"));
      const overrides = overridesOf({ params: bound, specs: latest.current.params.specs });
      // A second click on the same button does not start the same work again while it runs.
      const key = JSON.stringify([[...nodes].sort(), overrides, refresh]);
      const earlier = runs.current.get(key);
      if (earlier === "starting" || (earlier && tracker.current?.isActive(earlier))) return Promise.resolve(result("already_running"));
      runs.current.set(key, "starting");
      const start = async (): Promise<RunResult> => {
        try {
          const res = !now.current.access.canRun
            ? await api.runView(latest.current.view.name, nodes, overrides)
            : await api.runWith(nodes, overrides, refresh ? { force: true, forceUpstream: true } : undefined);
          const submitted = cloneParams(Object.keys(res.params ?? {}).length ? res.params : bound);
          const batchId = res.batch_id;
          const plan = res.started ?? Object.keys(res.run_ids ?? {});
          if (!batchId || !plan.length) return result("already_fresh", submitted);
          const readNodes = latest.current.view.reads;
          const tracked = tracker.current?.track({ requestId: batchId, batchId, runs: res.run_ids, plan, readNodes, params: submitted, refresh });
          runs.current.set(key, batchId);
          void showToast({ body: runNotice(nodes, refresh), type: "info", isAutoHide: true, autoHideDuration: 4000 });
          return {
            ...result("started", submitted),
            started: tracked ? tracked.started : plan.filter((n) => readNodes.includes(n)),
            requestId: batchId,
          };
        } catch (e) {
          if (declined(e)) return result("declined");
          notifyError("Couldn't start the run", e);
          throw e;
        } finally {
          if (runs.current.get(key) === "starting") runs.current.delete(key);
        }
      };
      const started = lastStart.current.then(start);
      lastStart.current = started.catch(() => {});
      return started;
    },
    action: ({ name, args }) => {
      if (latest.current.source) {
        return Promise.reject(new Error("This view shows one moment: run actions from the view's current version."));
      }
      if (!now.current.access.canRun) {
        return Promise.reject(new Error("Only an editor of the project can run actions: ask its owner for edit access."));
      }
      if (askedActionRef.current) {
        return Promise.reject(new Error("The page is already asking to confirm an action this view asked for."));
      }
      const spec = (latest.current.actions ?? []).find((a) => a.name === name) ?? null;
      return new Promise<ActionResult>((resolve, reject) => {
        let settled = false;
        const answer = (r: ActionResult) => {
          if (settled) return;
          settled = true;
          resolve(r);
        };
        const fail = (e: Error) => {
          if (settled) return;
          settled = true;
          reject(e);
        };
        setAskedAction({ name, args, spec, answer, fail });
      });
    },
  };
  // An external citation, integration sign-in, or project action left unanswered when the frame goes: cancel cleanly.
  useEffect(
    () => () => {
      const ext = askedExternalRef.current;
      if (ext) {
        ext.answer({ outcome: "cancelled", url: ext.url, origin: ext.origin, verified_from_output: ext.verified_from_output });
      }
      const conn = askedConnectRef.current;
      if (conn) {
        conn.answer({ outcome: "declined", id: conn.integration.id });
      }
      const actCur = askedActionRef.current;
      if (actCur) {
        actCur.answer({ outcome: "declined", action: actCur.name });
      }
      askedDeleteRef.current?.say(false);
    },
    [],
  );

  useEffect(() => {
    const p = latest.current;
    // The frame is remounted for each version of the view (its key is the hash).
    const tell = reporter(p.view.name, p.view.hash);
    const edited = new ViewTables({
      view: p.view.name,
      params: () => {
        const set = overridesOf(latest.current.params);
        return Object.keys(set).length ? set : undefined;
      },
      canEdit: (table) => fills(now.current.access, table),
      closed: (table) =>
        now.current.access.isAppReader && !fills(now.current.access, table) ? `You can open this app, but not fill in ${table}: ask the project's owner to give it to you.` : null,
      polls: () => appUpdateMode(now.current.access.access) === "poll",
      confirmDeletes: (table, rows) => {
        const have = askedDeleteRef.current;
        if (have && have.table !== table) return Promise.resolve(false);
        let say = have?.say;
        const answer = have?.answer ?? new Promise<boolean>((resolve) => (say = resolve));
        askedDeleteRef.current = { table, rows, answer, say: say! };
        setAskedDelete(askedDeleteRef.current);
        return answer;
      },
      changed: (names) => bridge.current?.tablesChanged(names),
      lost: (table, row) => notifyError(`Not saved in ${table}: ${row}`),
    });
    tables.current = edited;
    const stay = (e: BeforeUnloadEvent) => {
      if (edited.unsaved) e.preventDefault();
    };
    window.addEventListener("beforeunload", stay);
    const agent = new ViewAgent({
      stream: streamAgent,
      cancel: (id) => api.cancelAgent(id),
      rows: (id, figure) => api.shownRows(id, figure, false),
      view: () => ({ name: latest.current.view.name, params: overridesOf(latest.current.params), context: said.current }),
      tell: (turn, news) => bridge.current?.tellAgent(turn, news),
    });
    const b = new ViewBridge(ref.current!, p.view, p.params, p.dark, {
      setParams: (x) => latest.current.onParams(x),
      onStatus: (s) => {
        if (report.current && !p.source) tell.status(s);
        latest.current.onStatus(s);
      },
      onConsole: (m) => {
        if (report.current && !p.source) tell.console(m);
        latest.current.onConsole?.(m);
      },
      onContext: (c) => {
        said.current = c;
        latest.current.onContext?.(c);
      },
      source: p.source,
      open: (kind, target) => opener.current(kind, target),
      session: now.current.session,
      act: {
        copyLink: () => act.current.copyLink(),
        share: () => act.current.share(),
        run: (req) => act.current.run(req),
        openExternal: (req) => act.current.openExternal!(req),
        integrations: () => act.current.integrations!(),
        connect: (id) => act.current.connect!(id),
        action: (req) => act.current.action!(req),
        requestChat: () => act.current.requestChat!(),
        agent: {
          ask: async (turn, text) => {
            const why = actionUnavailable("ask", { ...now.current, pinned: !!latest.current.source, hub: !!HUB_PROJECT });
            if (why) throw new Error(why);
            await agent.ask(turn, text);
          },
          stop: () => agent.stop(),
          reset: () => agent.reset(),
        },
        tables: edited,
      },
    });
    const t = new ViewRunTracker({ onUpdate: (run) => b.postRunUpdate(run) });
    bridge.current = b;
    tracker.current = t;
    p.onBridge?.(b);
    b.setRefreshing(p.refreshing ?? []);
    const stop = b.start();
    // Only now load the document: its bootstrap's first message must find
    // the bridge listening.
    ref.current!.srcdoc = frameDocument(p.dark);
    return () => {
      stop();
      agent.stop(); // nobody is left to read it
      edited.stop();
      window.removeEventListener("beforeunload", stay);
      t.stop();
      tell.stop();
      latest.current.onContext?.(null);
      bridge.current = null;
      tracker.current = null;
    };
  }, []);

  useEffect(() => bridge.current?.update(props.view, props.params), [props.view, props.params]);
  useEffect(() => bridge.current?.setTheme(props.dark), [props.dark]);
  const awake = useAwake();
  useEffect(() => void (tables.current && (tables.current.awake = awake)), [awake]);
  useEffect(() => bridge.current?.setSession(now.current.session), [sessionKey]);
  const refreshing = (props.refreshing ?? []).join();
  useEffect(() => bridge.current?.setRefreshing(refreshing ? refreshing.split(",") : []), [refreshing]);

  const title = props.view.title || props.view.name;
  return (
    <>
      <iframe
        ref={ref}
        {...stylex.props(styles.frame, props.hidden && styles.hidden)}
        title={title}
        sandbox="allow-scripts allow-forms"
        referrerPolicy="no-referrer"
        hidden={props.hidden}
      />
      {askedExternal && (
        <AlertDialog
          isOpen
          onOpenChange={(open) => {
            if (open) return;
            const cur = askedExternal;
            askedExternalRef.current = null;
            setAskedExternal(null);
            cur.answer({
              outcome: "cancelled",
              url: cur.url,
              origin: cur.origin,
              verified_from_output: cur.verified_from_output,
            });
          }}
          title={`Open external link (${askedExternal.origin})?`}
          description={
            `${askedExternal.url}\n\n` +
            (askedExternal.verified_from_output
              ? `Verified from output ${askedExternal.node}${askedExternal.column ? `.${askedExternal.column}` : ""}. `
              : "") +
            "Opens in a new tab with no referrer or credentials. Your current view selection stays open."
          }
          actionLabel="Open in new tab"
          actionVariant="primary"
          onAction={() => {
            const cur = askedExternal;
            askedExternalRef.current = null;
            setAskedExternal(null);
            window.open(cur.url, "_blank", "noopener,noreferrer");
            cur.answer({
              outcome: "opened",
              url: cur.url,
              origin: cur.origin,
              verified_from_output: cur.verified_from_output,
            });
          }}
        />
      )}
      {requesting && <ChatRequest onClose={() => setRequesting(false)} />}
      {askedConnect && (
        <AlertDialog
          isOpen
          onOpenChange={(open) => {
            if (open) return;
            const cur = askedConnect;
            askedConnectRef.current = null;
            setAskedConnect(null);
            cur.answer({ outcome: "declined", id: cur.integration.id });
          }}
          title={`${askedConnect.integration.connected ? "Reconnect" : "Connect"} ${askedConnect.integration.name}?`}
          description={`${title} wants to sign in to ${askedConnect.integration.name} for this project. Your credentials stay on the server.`}
          actionLabel={`Continue to ${askedConnect.integration.name}`}
          actionVariant="primary"
          onAction={() => {
            const cur = askedConnect;
            askedConnectRef.current = null;
            setAskedConnect(null);
            runIntegrationConnect(cur.integration).then(
              (updated) => {
                const found = updated.find((it) => it.id === cur.integration.id);
                void showToast({ body: `Connected ${cur.integration.name}`, type: "info", isAutoHide: true, autoHideDuration: 4000 });
                cur.answer({
                  outcome: "connected",
                  id: cur.integration.id,
                  integration: found ? toViewIntegration(found) : undefined,
                });
              },
              (e: Error) => {
                notifyError(`Couldn't connect ${cur.integration.name}`, e);
                cur.fail(e);
              },
            );
          }}
        />
      )}
      {askedDelete && (
        <AlertDialog
          isOpen
          onOpenChange={(open) => !open && answerDelete(false)}
          title={`Delete ${askedDelete.rows} rows?`}
          description={`${title} asks to delete ${askedDelete.rows} rows of ${askedDelete.table}. They can be put back from the table's history.`}
          actionLabel={`Delete ${askedDelete.rows} rows`}
          actionVariant="destructive"
          onAction={() => answerDelete(true)}
        />
      )}
      {askedAction && (
        <AlertDialog
          isOpen
          onOpenChange={(open) => {
            if (open) return;
            const cur = askedAction;
            askedActionRef.current = null;
            setAskedAction(null);
            cur.answer({ outcome: "declined", action: cur.name });
          }}
          title={`Confirm ${askedAction.name}`}
          description={formatActionConfirm(askedAction.name, askedAction.spec?.confirm, askedAction.args)}
          actionLabel="Confirm"
          actionVariant="primary"
          onAction={() => {
            const cur = askedAction;
            askedActionRef.current = null;
            setAskedAction(null);
            api.runAction(cur.name, cur.args).then(
              (res) => {
                cur.answer({
                  outcome: "ran",
                  action: cur.name,
                  result: res.result,
                  refreshed: res.refreshed,
                });
              },
              (e: Error) => {
                notifyError(`Action ${cur.name} failed`, e);
                cur.fail(e);
              },
            );
          }}
        />
      )}
    </>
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
