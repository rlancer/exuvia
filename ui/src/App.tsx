import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { ReactFlowProvider } from "@xyflow/react";
import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { ButtonGroup } from "@astryxdesign/core/ButtonGroup";
import { DropdownMenu } from "@astryxdesign/core/DropdownMenu";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { IconButton } from "@astryxdesign/core/IconButton";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Text } from "@astryxdesign/core/Text";
import { useMediaQuery } from "@astryxdesign/core/hooks";
import { percent, ResizeHandle, useResizable } from "@astryxdesign/core/Resizable";
import { pixel } from "@astryxdesign/core/Resizable/utils";
import { api, apiUrl, HUB_PROJECT, hubApi, type HubListing, type HubProject, setGraphParams, type Backfill, type CodeRevision, type EnvState, type HelperFile, type ManifestPath, type PackagesState, type Project, type RunProgressSnapshot, type ViewTask } from "./api";
import { GraphParams } from "./GraphParams";
import { useParamChange } from "./views/params";
import type { Params } from "./views/protocol";
import { AdminBanner, agentAccess, sideTabFor, useAccess, ViewOnlyBanner } from "./Access";
import { Canvas } from "./Canvas";
import { Overview } from "./Overview";
import { StartPanel } from "./StartPanel";
import { keptChat, SidePanel, SideRail, type SideTab } from "./AgentPanel";
import type { PendingPrompt } from "./agentSession";
import { useScreen } from "./onScreen";
import type { OpenView } from "./Views";
import { FileTree } from "./Files";
import { useDocs, type DocLinkHandlers } from "./Doc";
import { projectOpener, ViewOpenContext, ViewPageContext, type ViewPage } from "./views/frame";
import { TimelinePage, useNewPosts, type TimelineFilter } from "./Timeline";
import type { Kind as PackageKind } from "./PackagesDialog";
import type { FileRef } from "./tree";
import { SignedInAs } from "./Me";
import { HostActions, HostHome } from "./HostLinks";
import { HelpMenu } from "./Help";
import { tagCounts } from "./projectInfo";
import { SearchField } from "./SearchField";
import { HubNav } from "./HubNav";
import { adminProjects } from "./hubUrls";
import { ProjectMenu } from "./ProjectMenu";
import { codeArchiveUrl, saveUrl } from "./download";
import { openEvents, SNAPSHOT } from "./snapshot";
import type { ProjectAction } from "./projectMenuItems";
import { useColorMode } from "./theme/colorMode";
import { Brand } from "./Brand";
import { IconChevronDown, IconChevronRight, IconRerun, IconClock, IconClose, IconCode, IconCopy, IconDisk, IconDoc, IconDownload, IconGear, IconGraph, IconKey, IconLayers, IconNotebook, IconPackage, IconPencil, IconSpark, IconTag, IconMoon, IconPlay, IconPlus, IconPost, IconShare, IconSun, IconWindow } from "./icons";
import type { Command } from "./commands";
import { hubCommands, LazyCommandMenu, RECENT_PROJECTS, useCommandMenuOpen } from "./hubCommands";
import { useMe } from "./useMe";
import { StateDot } from "./ui/state";
import { failed } from "./toast";
import { barLayout } from "./barLayout";
import { format, landing, parse, routeOf, type Landing, type Layout, type Mode, type Route } from "./route";
import { movedFrom, oneOf, usePersisted } from "./ui/usePersisted";
import { PresenceFaces } from "./PresenceFaces";
import { AgentBusyDot, AgentWorking, useAgentBusy } from "./AgentWorking";
import { holdNodeDrafts } from "./nodeDrafts";
import { NO_WORK, type AgentWork } from "./agentWork";
import { onNode, others as othersOf, SESSION_ID, type PresenceSession } from "./presence";
import { useAwake } from "./awake";
import { shareProject } from "./share";
import { dataTables } from "./dataQueries";
import { DropFiles } from "./DropFiles";
import { droppedPrompt, splitKey } from "./folders";
import type { Posted } from "./Inspector";
import { publishPageEvent } from "./pageEvents";
import { applyProgressEvent, applyRunLifecycle, resolveNodeProgress } from "./runProgress";

/** `#env` opens the Environment dialog; `#env=<NAME>` on that variable (the
 * link request_secret gives, so a person sets a secret the agent asked for, and
 * request_env's, so they approve a change the agent proposed). */
function envOf(hash: string): { name?: string } | null {
  const r = parse(hash);
  return r.page === "env" ? (r.name ? { name: r.name } : {}) : null;
}

// What is not on the first screen is fetched when it is opened: the Views
// mode, the Settings page and those under it, and the dialogs.
const Views = lazy(() => import("./Views").then((m) => ({ default: m.Views })));
const DataPage = lazy(() => import("./DataPage"));
const AddFiles = lazy(() => import("./AddFiles").then((m) => ({ default: m.AddFiles })));
const ShareDialog = lazy(() => import("./ShareDialog").then((m) => ({ default: m.ShareDialog })));
const ForkDialog = lazy(() => import("./ForkDialog").then((m) => ({ default: m.ForkDialog })));
const RenameDialog = lazy(() => import("./RenameDialog").then((m) => ({ default: m.RenameDialog })));
const DeleteDialog = lazy(() => import("./Hub").then((m) => ({ default: m.DeleteDialog })));
const ProjectGroupDialog = lazy(() => import("./GroupDialog").then((m) => ({ default: m.ProjectGroupDialog })));
const NewNodeDialog = lazy(() => import("./NewNodeDialog").then((m) => ({ default: m.NewNodeDialog })));
const PackagesDialog = lazy(() => import("./PackagesDialog").then((m) => ({ default: m.PackagesDialog })));
const ManifestDialog = lazy(() => import("./PackagesDialog").then((m) => ({ default: m.ManifestDialog })));
const EnvDialog = lazy(() => import("./EnvDialog").then((m) => ({ default: m.EnvDialog })));
const Storage = lazy(() => import("./Storage").then((m) => ({ default: m.Storage })));
const Schedule = lazy(() => import("./Schedule").then((m) => ({ default: m.Schedule })));
const ProjectSettings = lazy(() => import("./ProjectSettings").then((m) => ({ default: m.ProjectSettings })));
const Notebook = lazy(() => import("./Notebook").then((m) => ({ default: m.Notebook })));
const ViewCheck = lazy(() => import("./ViewCheck"));
const ViewTasks = lazy(() => import("./ViewTask"));
// What has an editor (CodeMirror) is fetched when first shown too: a node in
// the inspector, a helper, the documents, the code's history and its tags.
// The first screen (the canvas, the overview, the agent) has none but the
// overview's query box, which fetches its own (Overview.tsx).
const loadInspector = () => import("./Inspector");
const Inspector = lazy(() => loadInspector().then((m) => ({ default: m.Inspector })));
const HelperEditor = lazy(() => import("./HelperEditor").then((m) => ({ default: m.HelperEditor })));
const DocsPage = lazy(() => import("./DocsPage").then((m) => ({ default: m.DocsPage })));
const HistoryBrowser = lazy(() => import("./History").then((m) => ({ default: m.HistoryBrowser })));
const HistoryRail = lazy(() => import("./History").then((m) => ({ default: m.HistoryRail })));
const TagBrowser = lazy(() => import("./Tags").then((m) => ({ default: m.TagBrowser })));

const embed = new URLSearchParams(location.search).has("embed");

/** Where the address points on load (route.ts). */
const start = landing(parse(location.hash));
/** The address this page left itself at: any other was opened by the browser (Back, a link, one typed). */
let leftAt = location.href;
/**
 * Leave the address at a route; the graph's is the page's own, with no `#`.
 * Going somewhere is a step Back takes back; `inPlace` is the same place said
 * better (the notebook's cell, the view Views opened on). A page embedded in
 * another takes no steps in that page's history.
 */
const goTo = (r: Route, inPlace = false) => {
  const to = format(r) || location.pathname + location.search;
  if (new URL(to, location.href).href !== location.href) {
    if (inPlace || embed) history.replaceState(null, "", to);
    else history.pushState(null, "", to);
  }
  leftAt = location.href;
};

/** The states the project's bar counts, in its order. */
const COUNTED = ["fresh", "stale", "new", "failed", "error", "running"] as const;

/**
 * An element's width, as it is laid out now and whenever it changes. With
 * `whole`, the width of what is in it, scrolled sideways or not: the tabs'
 * own width, which stays the same when the bar makes them scroll (#430).
 */
function useWidth<T extends HTMLElement>(whole = false): [(el: T | null) => void, number] {
  const [el, setEl] = useState<T | null>(null);
  const [width, setWidth] = useState(() => window.innerWidth);
  useLayoutEffect(() => {
    if (!el) return;
    const read = () => setWidth(whole ? el.scrollWidth : el.clientWidth);
    read();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(read);
    ro.observe(el);
    // What is in it changes width (a tab's count) while it scrolls and keeps its own.
    if (whole) for (const c of el.children) ro.observe(c);
    return () => ro.disconnect();
  }, [el, whole]);
  return [setEl, width];
}

/** A narrow window, where the side panel is a sheet over the main area. */
const narrow = () => window.matchMedia("(max-width: 1100px)").matches;

const sideTabs = oneOf<SideTab>("agent", "files", "history");
const openClosed = oneOf("open", "closed");
const layouts = oneOf<Layout>("canvas", "notebook");

/** A project's workbench, inside what this page may do there (ProjectPage.tsx). */
export function Workbench() {
  const { canEdit, canRun, canChat, access: acc } = useAccess();
  const [sharing, setSharing] = useState(false);
  const [forking, setForking] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const [grouping, setGrouping] = useState(false);
  const [deleting, setDeleting] = useState(false);
  // The view whose Share dialog a view asked for (`share()` in its code), to offer its app address first.
  const [shareView, setShareView] = useState<string | null>(null);
  // Sharing is managed through the hub's API, which a share link alone doesn't open.
  const canShare = !!HUB_PROJECT && !!acc?.sharing && !(acc.link && !acc.user);
  // A copy is a project of your own: anyone who can open this one, but not someone a share link let in.
  const canFork = !!HUB_PROJECT && !!acc && acc.role !== null && !(acc.link && !acc.user);
  const [project, setProject] = useState<Project | null>(null);
  // The documents, for the Docs tab's count (and read again with every change to the project).
  const docs = useDocs(project);
  const [cfg, setCfg] = useState<{ ai_enabled: boolean; model: string; file_max_bytes?: number } | null>(null);
  const [selected, setSelected] = useState<string | null>(start.node ?? null);
  const [logs, setLogs] = useState<Record<string, string>>({});
  const [runProgress, setRunProgress] = useState<Record<string, RunProgressSnapshot>>({});
  // The "timeline" events, per node: a run's posts are kept a moment after the run is seen to finish.
  const [posted, setPosted] = useState<Record<string, Posted>>({});
  const [flash, setFlash] = useState<Record<string, number>>({});
  // What an outside agent (MCP) is doing here now (exuvia/agentwork.py): the workbench lights up while it works.
  const [agentWork, setAgentWork] = useState<AgentWork>(NO_WORK);
  const [newOpen, setNewOpen] = useState(false);
  // The agent panel: as it was left, else open where there is room beside the graph.
  const [agentKept, setAgentKept] = usePersisted("exuvia-agent", () => (window.matchMedia("(min-width: 1101px)").matches ? "open" : "closed"), openClosed);
  // A project with nothing in it shows StartPanel.tsx, not the graph, and opens with the side panel tucked away
  // unless this browser has a conversation there. It stays tucked until someone opens the panel or there is a
  // node, and what the browser keeps is left as it was. Settled once, as the project loads: one emptied later
  // (by the agent, say, about to write it anew) doesn't lose its panel.
  const blank = !!project && project.nodes.length === 0 && project.views.length === 0;
  const [tucked, setTucked] = useState<boolean | null>(null);
  if (project && tucked === null) setTucked(blank && !keptChat());
  else if (tucked && !blank) setTucked(false);
  const agentOpen = !tucked && agentKept === "open";
  const setAgentOpen = useCallback(
    (open: boolean) => {
      setTucked((t) => (open ? false : t));
      setAgentKept(open ? "open" : "closed");
      if (!open) setPendingPrompt(null);
    },
    [setAgentKept],
  );
  // The side panel's width, dragged by its edge: wide enough to read the
  // chat, never so wide that the canvas and the inspector run out of room.
  const workspaceRef = useRef<HTMLDivElement>(null);
  const side = useResizable({
    defaultSize: 340,
    minSize: 280,
    maxSize: percent(35, { max: pixel(600) }),
    containerRef: workspaceRef,
    autoSaveId: "exuvia-side-width",
  });
  // The inspector: open unless it was folded away. Picking a node on the
  // canvas leaves it folded; asking for a node (its code, from the agent,
  // from Files) opens it.
  const [inspectorKept, setInspectorKept] = usePersisted("exuvia-inspector", "open", openClosed);
  const inspectorOpen = inspectorKept === "open";
  const [conn, setConn] = useState(true);
  // An idle tab lets go of the stream and the 30 s refresh, and catches up when used again (awake.ts).
  const awake = useAwake();
  // Everyone else with the project open (presence.ts), and whether this tab has unsaved edits to the node it is on.
  const [present, setPresent] = useState<PresenceSession[]>([]);
  const [editingNode, setEditingNode] = useState(false);
  // Counts the stream's hellos: each (re)connect says again what this tab is on.
  const [hello, setHello] = useState(0);
  const [mode, setModeState] = useState<Mode>(start.mode);
  // What was shown when the settings were opened: closing them goes back to it.
  const beforeSettings = useRef<Mode>("graph");
  // Posts this browser has not seen, for the Timeline tab.
  const newPosts = useNewPosts(project, mode === "timeline");
  // The graph's layout: as the address says, else as this browser left it for the project, else the canvas.
  const [layoutPicked, setLayoutPicked] = useState<Layout | null>(start.layout ?? null);
  const [helper, setHelper] = useState<string | null>(start.helper ?? null);
  const helperRef = useRef(helper);
  helperRef.current = helper;
  // The document Docs shows (its path); null: the README, else the first.
  const [docPath, setDocPath] = useState<string | null>(start.doc ?? null);
  const docRef = useRef(docPath);
  docRef.current = docPath;
  // The table the Data tab shows (its node); null: the queries.
  const [dataTable, setDataTable] = useState<string | null>(start.table ?? null);
  const dataRef = useRef(dataTable);
  dataRef.current = dataTable;
  // The external data source the Data tab shows ("" for overview, <id> for one source); null: tables/queries.
  const [dataSource, setDataSource] = useState<string | null>(start.source ?? null);
  const sourceRef = useRef(dataSource);
  sourceRef.current = dataSource;
  // What the timeline is filtered to: a node (in the address) or a stage.
  const [timelineFilter, setTimelineFilter] = useState<TimelineFilter>({ node: start.timelineNode ?? null, stage: null });
  const timelineNodeRef = useRef(timelineFilter.node);
  timelineNodeRef.current = timelineFilter.node;
  const setMode = useCallback((m: Mode, path?: string | null) => {
    if (m === "doc" && path !== undefined) setDocPath((docRef.current = path));
    else if (m === "data" && path !== undefined) {
      setDataTable((dataRef.current = path));
      setDataSource((sourceRef.current = null));
    } else if (path && m === "helper") setHelper((helperRef.current = path));
    setModeState(m);
    // The notebook's address (with the cell picked) is kept by the effect
    // below: going to the graph from the notebook itself leaves it as it is.
    if (m === "graph" && parse(location.hash).page === "notebook") return;
    if (m === "views") return goTo({ page: "views", view: path ?? shownView.current });
    goTo(routeOf(m, helperRef.current, docRef.current, timelineNodeRef.current, dataRef.current, sourceRef.current));
  }, []);
  const openSource = useCallback((id: string | null) => {
    setDataSource((sourceRef.current = id));
    if (id !== null) setDataTable((dataRef.current = null));
    setModeState("data");
    goTo(routeOf("data", helperRef.current, docRef.current, timelineNodeRef.current, dataRef.current, sourceRef.current));
  }, []);
  /** The timeline, filtered to what it is given (every node when nothing is). */
  const openTimeline = useCallback((f: TimelineFilter = { node: null, stage: null }) => {
    timelineNodeRef.current = f.node;
    setTimelineFilter(f);
    setMode("timeline");
  }, [setMode]);
  // What the side panel's Code and History tabs opened last.
  const [viewOpen, setViewOpen] = useState<OpenView | null>(start.view ? { ...start.view, seq: 1 } : null);
  // The node to bring into view on the canvas: one asked for from anywhere but the canvas itself.
  const [bring, setBring] = useState<string | null>(start.node ?? null);
  const came = useCallback(() => setBring(null), []);
  // The view Views mode shows: what Share offers as an app first.
  const shownView = useRef<string | null>(null);
  // The view in Views mode, for the agent's chat: a question asked there is about it.
  const onScreen = useScreen();
  const [showCode, setShowCode] = useState(0);
  /** Show what an address names, as the page does when it is opened on it. */
  const openAt = useCallback((at: Landing) => {
    if (at.mode === "helper") setHelper((helperRef.current = at.helper ?? null));
    if (at.mode === "doc") setDocPath((docRef.current = at.doc ?? null));
    if (at.mode === "data") {
      setDataTable((dataRef.current = at.table ?? null));
      setDataSource((sourceRef.current = at.source ?? null));
    }
    if (at.mode === "timeline") {
      timelineNodeRef.current = at.timelineNode ?? null;
      setTimelineFilter({ node: at.timelineNode ?? null, stage: null });
    }
    if (at.view) setViewOpen((o) => ({ ...at.view!, seq: (o?.seq ?? 1) + 1 }));
    if (at.mode === "graph") {
      setLayoutPicked(at.layout ?? "canvas");
      if (at.node) {
        setSelected(at.node);
        setBring(at.node);
      }
    }
    setModeState(at.mode);
  }, []);
  const [treePath, setTreePath] = useState<string | null>(null);
  const [rev, setRev] = useState<CodeRevision | null>(null);
  // The tag open in the main area's history, in place of a revision.
  const [tag, setTag] = useState<string | null>(null);
  // Counts tags made or deleted (here or by anyone else): the Tags list is read again.
  const [tagTick, setTagTick] = useState(0);
  const [sideTabKept, setSideTab] = usePersisted<SideTab>("exuvia-side", "agent", sideTabs);
  const aiOn = !!cfg?.ai_enabled;
  const agent = agentAccess({ canEdit, canRun, canChat }, aiOn);
  // A viewer the owner doesn't let chat has no agent: the panel opens on Files. An editor on a locked project still gets its read and run tools.
  const sideTab: SideTab = sideTabFor(sideTabKept, agent.tab);
  const [dark, toggleTheme] = useColorMode();
  const [pendingPrompt, setPendingPrompt] = useState<PendingPrompt | null>(null);
  const promptSeq = useRef(0);
  const [pkgs, setPkgs] = useState<PackagesState | null>(null);
  // The Packages dialog, on the tab it opens on; and a package list open to read, for who can't change it.
  const [pkgOpen, setPkgOpen] = useState<PackageKind | null>(null);
  const [manifestOpen, setManifestOpen] = useState<ManifestPath | null>(null);
  // The Environment dialog: closed (null), or open, on a variable when a link named one.
  const [envOpen, setEnvOpen] = useState<{ name?: string } | null>(() => envOf(location.hash));
  // The project's variables and the requests to set one (the agent's request_secret), for the Settings page.
  const [env, setEnv] = useState<EnvState | null>(null);
  const refreshEnv = useCallback(() => api.env().then(setEnv).catch(() => {}), []);
  useEffect(() => {
    if (envOf(location.hash)) goTo({ page: "graph" }, true);
    // An address opened in the page as it is: Back and Forward, a link to a part of it, one typed over it.
    const onAddress = () => {
      if (location.href === leftAt) return;
      const e = envOf(location.hash);
      if (e) {
        // A dialog over the page, which stays where it was.
        setEnvOpen(e);
        history.replaceState(null, "", leftAt);
        return;
      }
      leftAt = location.href;
      openAt(landing(parse(location.hash)));
    };
    window.addEventListener("popstate", onAddress);
    window.addEventListener("hashchange", onAddress);
    return () => {
      window.removeEventListener("popstate", onAddress);
      window.removeEventListener("hashchange", onAddress);
    };
  }, [openAt]);
  // The view shown is in the address, so a reload, a copied link and Back come to it: a view picked is a step, the one Views opened on isn't.
  const viewShown = useCallback((v: string | null) => {
    shownView.current = v;
    const at = parse(location.hash);
    if (v && at.page === "views" && at.view !== v) goTo({ page: "views", view: v }, true);
  }, []);
  // Nodes to re-run once the packages installed for them are ready.
  const [rerun, setRerun] = useState<string[]>([]);
  const refreshPkgs = useCallback(() => api.packages().then(setPkgs).catch(() => {}), []);
  // The list may have changed on disk, which sends no event (`uv add` in a terminal): read it again as the dialog opens.
  useEffect(() => {
    if (pkgOpen) void refreshPkgs();
  }, [pkgOpen, refreshPkgs]);

  // The run parameters the graph is shown and run at, where not their defaults (GraphParams.tsx).
  const [graphOverrides, setGraphOverrides] = useState<Params>({});
  const overridesRef = useRef<Params>({});
  // Each snapshot shares with the one before what did not change (share.ts): a node that didn't change is the
  // object it was, so its card and its notebook cell are not drawn again for another node's run.
  const takeProject = useCallback((p: Project) => setProject((prev) => shareProject(prev, p)), []);
  // Until the first answer (or a failure to get one) the graph and the side panel wait: which of them are shown
  // depends on whether there is anything in the project.
  const [answered, setAnswered] = useState(false);
  const refresh = useCallback(() => api.project(overridesRef.current).then(takeProject).catch(() => {}).finally(() => setAnswered(true)), [takeProject]);
  const changeGraphParams = useParamChange(graphOverrides, (next, p) => {
    overridesRef.current = next;
    setGraphParams(next);
    setGraphOverrides(next);
    takeProject(p);
  });
  // A replay over a parameter's values: its progress, under Parameters.
  const [backfill, setBackfill] = useState<Backfill | null>(null);
  // Scripts the server asked this page to replay in a view, oldest first.
  const [viewTasks, setViewTasks] = useState<ViewTask[]>([]);
  const mayRun = useRef(canRun);
  mayRun.current = canRun;
  const pending = useRef<number | null>(null);
  const refreshSoon = useCallback(() => {
    if (pending.current) return;
    pending.current = window.setTimeout(() => {
      pending.current = null;
      refresh();
    }, 120);
  }, [refresh]);

  useEffect(() => {
    if (!awake) return;
    refresh();
    api.config().then(setCfg);
    api.backfillStatus().then(setBackfill).catch(() => {});
    // With this tab's session id, the stream being open is the tab being here (exuvia/presence.py).
    const es = openEvents(apiUrl(`/api/events?session=${encodeURIComponent(SESSION_ID)}`));
    es.onopen = () => setConn(true);
    es.onerror = () => setConn(false);
    es.onmessage = (m) => {
      const e = JSON.parse(m.data);
      // The agent panel follows a turn running elsewhere on this stream, not one of its own (pageEvents.ts).
      publishPageEvent(e);
      if (e.type === "graph" || e.type === "run" || e.type === "timeline" || e.type === "hello") refreshSoon();
      if (e.type === "run_progress" && typeof e.run_id === "string" && e.progress) {
        setRunProgress((p) => applyProgressEvent(p, e.run_id, e.progress));
      }
      if (e.type === "run" && e.run) {
        setRunProgress((p) => applyRunLifecycle(p, e.run));
      }
      if (e.type === "timeline" && e.node) setPosted((p) => ({ ...p, [e.node]: { n: (p[e.node]?.n ?? 0) + 1, run: e.run_id ?? null } }));
      if (e.type === "log") setLogs((l) => ({ ...l, [e.run_id]: (l[e.run_id] ?? "") + e.text }));
      if (e.type === "packages" || e.type === "hello") refreshPkgs();
      if (e.type === "env" || e.type === "hello") refreshEnv();
      if (e.type === "tags") setTagTick((n) => n + 1);
      if (e.type === "backfill") setBackfill(e.backfill ?? null);
      // A script to replay in a view (the agent's interact_view): the first page to take it runs it (ViewTask.tsx).
      if (e.type === "view_task" && mayRun.current) {
        api.claimViewTask(e.view, e.id).then(
          (task) => setViewTasks((q) => [...q, task]),
          () => {}, // another page took it, or it is no longer wanted
        );
      }
      if (e.type === "hello") {
        setRunProgress({});
        setHello((n) => n + 1);
        if (e.presence) setPresent(othersOf(e.presence));
      }
      if (e.type === "presence") setPresent(othersOf(e.sessions ?? []));
      if (e.type === "agent_work" && e.work) setAgentWork(e.work);
      if (e.type === "hello") setAgentWork(e.agent_work ?? NO_WORK);
    };
    const tick = setInterval(refreshSoon, 30_000); // keeps "next run in…" honest
    return () => {
      es.close();
      clearInterval(tick);
    };
  }, [awake, refresh, refreshSoon, refreshPkgs, refreshEnv]);

  // Say what this tab is on: the node selected, and whether it has unsaved edits to it.
  // Before the stream's first hello the server doesn't know the tab yet (a 409): the hello says it again.
  // Said again every 30 s (exuvia/presence.py HEARTBEAT_S): a tab not heard from for 90 s is taken off the list,
  // since a connection that died without closing (a laptop asleep) can leave its stream open for minutes.
  useEffect(() => {
    if (!hello || !awake) return; // an idle tab has let go of its stream: it is not here
    const say = () => api.presence(SESSION_ID, selected, editingNode && !!selected).catch(() => {});
    say();
    const beat = setInterval(say, 30_000);
    return () => clearInterval(beat);
  }, [hello, awake, selected, editingNode]);

  useEffect(() => {
    if (!rerun.length || !pkgs) return;
    if (pkgs.status === "ready" || pkgs.status === "remote") {
      rerun.forEach((name) => api.run(name).catch(failed(`Couldn't run ${name}`)));
      setRerun([]);
    } else if (pkgs.status === "failed") {
      setRerun([]);
      setPkgOpen("python");
    }
  }, [pkgs, rerun]);

  /** The Install button on a node that failed importing a missing package. */
  const installFor = async (node: string, pkg: string) => {
    setPkgs(await api.packagesEdit({ add: [pkg] }));
    setRerun((r) => (r.includes(node) ? r : [...r, node]));
  };

  const nodes = useMemo(() => {
    const raw = project?.nodes ?? [];
    if (!raw.length) return raw;
    let changed = false;
    const next = raw.map((n) => {
      if (n.state !== "running") return n;
      const p = resolveNodeProgress(n, runProgress);
      if (p === (n.progress ?? null)) return n;
      changed = true;
      return { ...n, progress: p };
    });
    return changed ? next : raw;
  }, [project, runProgress]);
  const liveProject = useMemo(() => (project && nodes !== project.nodes ? { ...project, nodes } : project), [project, nodes]);
  const layoutKey = project ? movedFrom(`exuvia-graph-layout:${project.id}`, `exuvia-graph-layout:${project.name}`) : null;
  const [layoutKept, setLayoutKept] = usePersisted<Layout | null>(layoutKey, null, layouts);
  const layout: Layout = layoutPicked ?? layoutKept ?? "canvas";
  const setLayout = useCallback(
    (l: Layout) => {
      setLayoutPicked(l);
      setLayoutKept(l);
      // One step, from the canvas to the notebook or back; the cell then picked is the effect's below.
      goTo(l === "notebook" ? { page: "notebook", node: null } : { page: "graph" });
    },
    [setLayoutKept],
  );
  // The notebook has an address, with the cell picked; the canvas keeps the plain one.
  useEffect(() => {
    if (mode !== "graph") return;
    if (layout === "notebook") goTo({ page: "notebook", node: selected }, true);
    else if (parse(location.hash).page === "notebook") goTo({ page: "graph" }, true);
  }, [mode, layout, selected]);
  const agentBusy = useAgentBusy(agentWork);
  useEffect(() => {
    // A dot in the tab's title while an outside agent works here, as on the pill and the bar.
    if (project?.name) document.title = `${agentBusy ? "● " : ""}${project.name} · exuvia`;
  }, [project?.name, agentBusy]);
  // Once the first screen is drawn, the inspector's piece is fetched while the page is idle, so a node picked shows at once.
  const loaded = !!project;
  useEffect(() => {
    if (!loaded) return;
    const get = () => void loadInspector().catch(() => {});
    if (typeof requestIdleCallback === "function") {
      const id = requestIdleCallback(get, { timeout: 3000 });
      return () => cancelIdleCallback(id);
    }
    const t = setTimeout(get, 500);
    return () => clearTimeout(t);
  }, [loaded]);
  const sel = nodes.find((n) => n.name === selected) ?? null;
  // Changes whenever any node's or view's code does: the history lists are read again.
  const codeTick = useMemo(
    () => [...nodes.map((n) => n.code_hash), ...(project?.views ?? []).map((v) => v.hash)].join(),
    [nodes, project],
  );
  useEffect(() => {
    if (project) holdNodeDrafts(new Set(nodes.map((n) => n.name)));
    if (selected && project && !nodes.some((n) => n.name === selected)) setSelected(null);
  }, [nodes, project, selected]);

  // The tables the graph builds, for the Data tab's count.
  const tableCount = useMemo(() => dataTables(nodes).length, [nodes]);
  // Files on their way in: chosen or dropped, to the folder open, else to the one asked for; `agent` when they were dropped on its panel.
  const [adding, setAdding] = useState<{ files: File[]; folder: string | null; agent: boolean; dropped: string | null; seq: number } | null>(null);
  const addSeq = useRef(0);
  const addFiles = useCallback((files: File[], folder: string | null, agent = false, dropped: string | null = null) => setAdding({ files, folder, agent, dropped, seq: ++addSeq.current }), []);
  const openName = mode === "data" && dataTable ? splitKey(dataTable).folder : null;
  const openFolder = nodes.some((n) => n.files && n.name === openName) ? openName : null;
  // Where the code is managed elsewhere, an editor adds to the folders it has (exuvia/locks.py).
  const canAddFiles = canRun && (canEdit || nodes.some((n) => n.files));
  const [draft, setDraft] = useState<PendingPrompt | null>(null);
  const counts = useMemo(() => {
    const c: Record<string, number> = {};
    nodes.forEach((n) => (c[n.state] = (c[n.state] ?? 0) + 1));
    return c;
  }, [nodes]);
  // A pushed node waits for its data, not for a run.
  const staleCount = nodes.filter((n) => !n.push && (n.state === "stale" || n.state === "new" || n.state === "failed")).length;
  // What waits for an editor on the Settings page: the agent's requests for packages and secrets, a failed install.
  const asked = canEdit ? (pkgs?.requests.length ?? 0) + (env?.requests.length ?? 0) + (env?.changes?.length ?? 0) : 0;
  const pkgsFailed = canEdit && pkgs?.status === "failed";
  const settingsWaiting = asked ? `${asked} ${asked === 1 ? "request waits" : "requests wait"} for you` : pkgsFailed ? "packages failed to install" : undefined;

  const touch = useCallback((name: string) => {
    setFlash((f) => ({ ...f, [name]: Date.now() }));
  }, []);
  // Each node an outside agent's call is on flashes as the call starts, on the canvas and in the notebook.
  const agentSeen = useRef(new Set<number>());
  useEffect(() => {
    for (const call of agentWork.active) {
      if (agentSeen.current.has(call.id)) continue;
      agentSeen.current.add(call.id);
      if (call.node && nodes.some((n) => n.name === call.node)) touch(call.node);
    }
  }, [agentWork, nodes, touch]);

  /** A file picked in the side panel's Code tab, opened where it is edited. */
  const openFile = (ref: FileRef) => {
    // A dialog over the page: the panel and what is open stay as they are.
    if (ref.kind === "packages") {
      if (canEdit) setPkgOpen(ref.path === "pyproject.toml" ? "python" : "npm");
      else setManifestOpen(ref.path);
      return;
    }
    setTreePath(ref.path);
    if (ref.kind === "node") {
      setMode("graph");
      setSelected(ref.node);
      setBring(ref.node);
      setShowCode((n) => n + 1);
      setInspectorKept("open");
    } else if (ref.kind === "view") {
      setMode("views", ref.view);
      setViewOpen((o) => ({ view: ref.view, file: ref.file, seq: (o?.seq ?? 1) + 1 }));
    } else if (ref.kind === "doc") setMode("doc", ref.path);
    else setMode("helper", ref.path);
    // The panel is a sheet over the main area there: get it out of the way.
    if (narrow()) setAgentOpen(false);
  };
  /** A revision picked in the side panel's History tab: that file's versions in the main area. */
  const openRev = (r: CodeRevision) => {
    setRev(r);
    setTag(null);
    setMode("history");
    if (narrow()) setAgentOpen(false);
  };
  /** A tag picked in the History tab's Tags list: its files beside the code now, in the main area. */
  const openTag = (name: string) => {
    setTag(name);
    setMode("history");
    if (narrow()) setAgentOpen(false);
  };
  /** The Settings page, or one of those under it: the schedule, or storage. */
  const openPage = (m: "settings" | "schedule" | "storage") => {
    if (mode !== "settings" && mode !== "schedule" && mode !== "storage") beforeSettings.current = mode;
    setMode(m);
    if (narrow()) setAgentOpen(false);
  };
  const openSide = (t: SideTab) => {
    setSideTab(t);
    setAgentOpen(true);
  };
  // The panel and its rail take each other's place: the button that was pressed goes with the one, so the other takes the focus.
  const sideFocus = useRef(false);
  useEffect(() => {
    sideFocus.current = false; // whichever came has taken it: one shown for another reason leaves the focus alone
  }, [agentOpen]);
  const railTo = (t: SideTab) => {
    sideFocus.current = true;
    openSide(t);
  };
  const collapseSide = () => {
    sideFocus.current = true;
    setAgentOpen(false);
  };
  const toGraph = () => setMode("graph");
  /** The project's settings: a gear in the app bar (in the project's bar when embedded), with what waits there beside it. */
  const waitingThere = asked ? <Badge variant="info" label={asked} /> : pkgsFailed ? <StatusDot variant="error" label="Packages failed to install" /> : null;
  const settingsButton = (
    <Button
      variant={mode === "settings" ? "secondary" : "ghost"}
      label={settingsWaiting ? `Settings: ${settingsWaiting}` : "Settings"}
      icon={<IconGear />}
      isIconOnly={!waitingThere}
      tooltip={settingsWaiting ? `The project's settings: ${settingsWaiting}` : "The project's settings: packages, environment, schedule, storage"}
      onClick={() => openPage("settings")}
    >
      {waitingThere}
    </Button>
  );
  const treeCurrent =
    mode === "graph" ? (sel?.path ?? null) : mode === "helper" ? helper : mode === "doc" ? docPath : mode === "history" ? (tag ? null : (rev?.path ?? null)) : treePath?.startsWith("views/") ? treePath : null;

  const askAI = useCallback(
    (prompt: string) => {
      const text = prompt.trim();
      if (!text) return;
      setSideTab("agent");
      setAgentOpen(true);
      setPendingPrompt({ id: ++promptSeq.current, text });
    },
    [setSideTab, setAgentOpen],
  );
  const clearPrompt = useCallback((id: number) => {
    setPendingPrompt((cur) => (cur?.id === id ? null : cur));
  }, []);

  // The bars give up their words before their controls.
  const compact = useMediaQuery("(max-width: 900px)");
  // A phone: the bar keeps its tabs' words before anything that can be told another way.
  const phone = useMediaQuery("(max-width: 560px)");
  // The project's bar shows the richest layout that fits its width (barLayout.ts).
  const [barRef, barPx] = useWidth<HTMLDivElement>();
  const [tabsRef, tabsPx] = useWidth<HTMLElement>(true);
  const countedStates = COUNTED.filter((s) => counts[s]).length;
  const fit = barLayout(barPx, {
    states: mode === "graph" ? countedStates : 0,
    buttons: canRun && canEdit && mode === "graph" && !blank,
    run: canRun && embed && mode === "graph",
    toggle: mode === "graph" && nodes.length > 0 && !phone,
    params: mode === "graph" && !!project?.params.length,
    tabs: tabsPx,
    reconnecting: !conn,
    settings: embed,
    compact,
  });
  const sheet = useMediaQuery("(max-width: 1100px)");
  /** Run stale, and Run all in its menu: in the app bar beside the settings, or the project's bar when embedded. */
  const runControls = (isIconOnly: boolean) => (
    <ButtonGroup label="Run">
      <Button
        label="Run stale"
        variant={staleCount ? "primary" : "secondary"}
        icon={<IconPlay />}
        isIconOnly={isIconOnly}
        isDisabled={!staleCount}
        tooltip={staleCount ? "Run every stale, new, or failed node" : "Every node is up to date"}
        endContent={staleCount ? <Badge label={staleCount} /> : undefined}
        onClick={() => api.runStale().catch(failed("Couldn't start the run"))}
      />
      <DropdownMenu
        alignment="end"
        menuWidth={260}
        items={[
          {
            id: "run-stale",
            label: "Run stale",
            description: staleCount ? `${staleCount} stale, new or failed` : "Every node is up to date",
            icon: <IconPlay />,
            isDisabled: !staleCount,
            onClick: () => void api.runStale().catch(failed("Couldn't start the run")),
          },
          {
            id: "run-all",
            label: "Run all",
            description: `Re-run all ${nodes.length} nodes, fresh ones too`,
            icon: <IconRerun />,
            isDisabled: !nodes.length,
            onClick: () => void api.runAll().catch(failed("Couldn't start the run")),
          },
        ]}
        renderTrigger={(trigger) => (
          <IconButton
            {...trigger}
            variant={staleCount ? "primary" : "secondary"}
            label="More ways to run"
            tooltip="Run stale or run all"
            icon={<IconChevronDown />}
          />
        )}
      />
    </ButtonGroup>
  );
  const openNode = (name: string) => {
    setMode("graph");
    setSelected(name);
    setBring(name);
    setInspectorKept("open");
  };
  /** A node's code, to change it: the node in the inspector, on its Code tab. */
  const editNode = useCallback((name: string) => {
    setSelected(name);
    setShowCode((n) => n + 1);
    setInspectorKept("open");
  }, [setInspectorKept]);
  /** A view picked on the canvas: rendered in Views mode. */
  const openView = useCallback(
    (name: string) => {
      setMode("views", name);
      setViewOpen((o) => ({ view: name, seq: (o?.seq ?? 1) + 1 }));
    },
    [setMode],
  );
  // What a view links to (`<Link to="doc:backtest">`) opens here, as a link in a document does.
  const linkTo = useRef<DocLinkHandlers>(null!);
  linkTo.current = { onOpenNode: openNode, onOpenView: openView, onOpenDoc: (path) => setMode("doc", path) };
  const viewOpener = useMemo(
    () =>
      project &&
      projectOpener(project, {
        onOpenNode: (n) => linkTo.current.onOpenNode(n),
        onOpenView: (v) => linkTo.current.onOpenView(v),
        onOpenDoc: (path) => linkTo.current.onOpenDoc(path),
      }),
    [project],
  );

  // What a view is told of the page, and its Share dialog when the view asks for it (`share()`).
  const viewPage = useMemo<ViewPage>(
    () => ({
      project: project?.name ?? HUB_PROJECT ?? "",
      share: canShare
        ? (v) => {
            setShareView(v);
            setSharing(true);
          }
        : null,
    }),
    [project?.name, canShare],
  );

  // The command menu (CommandMenu.tsx): Ctrl+K, or ⌘K on a Mac, anywhere, even while typing.
  const [menuOpen, setMenuOpen] = useCommandMenuOpen();
  // The shared helpers (lib/), read when the menu opens: the project's own list doesn't hold them.
  const [helpers, setHelpers] = useState<HelperFile[]>([]);
  useEffect(() => {
    if (menuOpen) api.helpers().then((r) => setHelpers(r.files), () => {});
  }, [menuOpen]);
  // On a hub, its other projects to switch to, read when the page loads and again when the menu opens
  // (none for someone who may not list them). The hub's nav shows the same listing.
  const [hubListing, setHubListing] = useState<HubListing | null>(null);
  const who = useMe();
  const hubAsked = useRef(false);
  // Also the hub nav's listing (HubNav), so the page asks the hub once.
  const loadHubListing = useCallback(() => {
    hubApi.projects().then(setHubListing, () => setHubListing(null));
  }, []);
  useEffect(() => {
    if (!HUB_PROJECT || (hubAsked.current && !menuOpen)) return;
    hubAsked.current = true;
    loadHubListing();
  }, [menuOpen, loadHubListing]);
  const knownTags = useMemo(() => tagCounts(hubListing?.projects ?? []).map((t) => t.tag), [hubListing]);
  // This project as the hub lists it: its group, and whether this person owns it.
  // An admin here with their admin access owns it, whatever their own listing says (which may not have it).
  const asAdmin = acc?.admin === "on";
  const listed = (HUB_PROJECT && hubListing?.projects.find((p) => p.id === HUB_PROJECT)) || null;
  const hubProject: HubProject | null =
    asAdmin && HUB_PROJECT && project
      ? { id: HUB_PROJECT, name: project.name, nodes: nodes.length, loaded: true, group: acc.group ?? null, ...listed, access: "owner" }
      : listed;
  const owner = !!hubProject && (!hubListing?.sharing || hubProject.access === "owner");
  const editsGroup = (gid: string) => (hubListing?.groups ?? []).some((g) => g.id === gid && g.access !== "viewer");
  // Its owner adds it to a group they edit; a group's editor takes it out (as on the hub's list, Hub.tsx).
  const canGroup =
    !!hubProject && (owner ? !!hubProject.group || (hubListing?.groups ?? []).some((g) => g.access !== "viewer") : !!hubProject.group && editsGroup(hubProject.group.id));
  const canDelete = owner;
  /** What the project's menu (ProjectMenu.tsx) does with an entry picked there. */
  const pickProjectAction = (a: Exclude<ProjectAction, "link">) => {
    if (a === "rename") setRenaming(true);
    else if (a === "copy") setForking(true);
    else if (a === "share") setSharing(true);
    else if (a === "group") setGrouping(true);
    else if (a === "download") saveUrl(codeArchiveUrl());
    else if (a === "settings") openPage("settings");
    else if (a === "history") openSide(a);
    else if (a === "delete") setDeleting(true);
  };
  /** What the command menu lists: what can be done here, then every node, view, document and helper, and on a hub its other projects. */
  const commands = (): Command[] => {
    const out: Command[] = [];
    const add = (c: Command | false) => c && out.push(c);
    const sideIs = (t: SideTab) => agentOpen && sideTab === t;
    if (canEdit) {
      add({ id: "new-node", label: "New node", group: "Actions", icon: <IconPlus />, keywords: ["add", "create"], run: () => setNewOpen(true) });
    }
    if (canRun) {
      add(
        staleCount > 0 && {
          id: "run-stale",
          label: "Run stale",
          group: "Actions",
          detail: `${staleCount} stale, new or failed`,
          icon: <IconPlay />,
          run: () => void api.runStale().catch(failed("Couldn't start the run")),
        },
      );
      add(
        nodes.length > 0 && {
          id: "run-all",
          label: "Run all",
          group: "Actions",
          detail: `all ${nodes.length} nodes, fresh ones too`,
          icon: <IconRerun />,
          keywords: ["rerun", "force", "everything"],
          run: () => void api.runAll().catch(failed("Couldn't start the run")),
        },
      );
      add(
        !!sel && !sel.push && {
          id: "run-selected",
          label: `Run ${sel.name}`,
          group: "Actions",
          detail: "the node picked",
          icon: <IconPlay />,
          run: () => void api.run(sel.name).catch(failed(`Couldn't run ${sel.name}`)),
        },
      );
    }
    if (canEdit) {
      add({ id: "packages", label: "Packages", group: "Actions", icon: <IconPackage />, keywords: ["install", "pip", "dependencies", "pyproject.toml", "package.json"], run: () => setPkgOpen("python") });
      add(!!project && { id: "rename", label: "Rename project", group: "Actions", icon: <IconPencil />, keywords: ["name", "title"], run: () => setRenaming(true) });
      add({ id: "environment", label: "Environment variables", group: "Actions", icon: <IconKey />, keywords: ["env", "secrets", "keys"], run: () => setEnvOpen({}) });
    }
    add(canShare && { id: "share", label: "Share", group: "Actions", icon: <IconShare />, keywords: ["access", "invite"], run: () => setSharing(true) });
    add(canFork && { id: "fork", label: "Make a copy", group: "Actions", icon: <IconCopy />, keywords: ["fork", "duplicate", "clone"], run: () => setForking(true) });
    add({ id: "download", label: "Download code", group: "Actions", icon: <IconDownload />, keywords: ["zip", "export"], run: () => saveUrl(codeArchiveUrl()) });
    add({ id: "theme", label: dark ? "Light theme" : "Dark theme", group: "Actions", icon: dark ? <IconSun /> : <IconMoon />, keywords: ["theme", "dark", "light", "mode"], run: toggleTheme });
    add(
      agentOpen
        ? { id: "side-close", label: "Hide the side panel", group: "Actions", icon: <IconClose />, run: () => setAgentOpen(false) }
        : { id: "side-open", label: "Show the side panel", group: "Actions", icon: <IconLayers />, run: () => setAgentOpen(true) },
    );
    if (nodes.length) {
      add(!(mode === "graph" && layout === "canvas") && { id: "go:canvas", label: "Graph as a canvas", group: "Go to", icon: <IconGraph />, keywords: ["graph"], run: () => { setLayout("canvas"); setMode("graph"); } });
      add(!(mode === "graph" && layout === "notebook") && { id: "go:notebook", label: "Graph as a notebook", group: "Go to", icon: <IconNotebook />, keywords: ["graph"], run: () => { setLayout("notebook"); setMode("graph"); } });
    } else add(mode !== "graph" && { id: "go:graph", label: "Graph", group: "Go to", icon: <IconGraph />, run: toGraph });
    add(mode !== "views" && { id: "go:views", label: "Views", group: "Go to", icon: <IconWindow />, run: () => setMode("views") });
    add(mode !== "data" && { id: "go:data", label: "Data", group: "Go to", icon: <IconLayers />, keywords: ["tables", "query", "sql", "outputs"], run: () => setMode("data") });
    add(!(mode === "data" && dataSource !== null) && { id: "go:sources", label: "Data sources", group: "Go to", icon: <IconLayers />, keywords: ["catalog", "public", "s3", "bigquery", "huggingface", "iceberg", "oauth", "integrations", "connect"], run: () => openSource("") });
    add(mode !== "doc" && { id: "go:docs", label: "Docs", group: "Go to", icon: <IconDoc />, keywords: ["documents", "readme"], run: () => setMode("doc") });
    add(mode !== "timeline" && { id: "go:timeline", label: "Timeline", group: "Go to", icon: <IconPost />, keywords: ["posts", "feed", "news", "exuvia.post"], run: () => openTimeline() });
    add(mode !== "history" && { id: "go:history", label: "Code history", group: "Go to", icon: <IconClock />, keywords: ["versions", "revisions", "restore"], run: () => { setTag(null); setRev(null); setMode("history"); } });
    add(mode !== "settings" && { id: "go:settings", label: "Settings", group: "Go to", icon: <IconGear />, keywords: ["packages", "environment", "preferences"], run: () => openPage("settings") });
    add(mode !== "schedule" && { id: "go:schedule", label: "Schedule", group: "Go to", icon: <IconClock />, keywords: ["cron"], run: () => openPage("schedule") });
    add(mode !== "storage" && { id: "go:storage", label: "Storage", group: "Go to", icon: <IconDisk />, keywords: ["disk", "outputs"], run: () => openPage("storage") });
    add(agent.ask && !sideIs("agent") && { id: "side:agent", label: "Agent", group: "Go to", icon: <IconSpark />, keywords: ["chat", "ai", "side panel"], run: () => openSide("agent") });
    add(!sideIs("files") && { id: "side:files", label: "Code", group: "Go to", icon: <IconCode />, keywords: ["side panel", "files"], run: () => openSide("files") });
    add(!sideIs("history") && { id: "side:history", label: "History and tags", group: "Go to", icon: <IconTag />, keywords: ["side panel"], run: () => openSide("history") });
    for (const n of nodes) {
      add({
        id: `node:${n.name}`,
        label: n.name,
        group: "Nodes",
        detail: n.description || undefined,
        keywords: [n.kind, n.path, n.stage ?? "", ...n.tags],
        state: n.state,
        run: () => openNode(n.name),
      });
    }
    for (const v of project?.views ?? []) {
      add({ id: `view:${v.name}`, label: v.title || v.name, group: "Views", detail: v.title && v.title !== v.name ? v.name : undefined, keywords: [v.name, v.description], icon: <IconWindow />, run: () => openView(v.name) });
    }
    for (const d of docs ?? []) {
      add({ id: `doc:${d.path}`, label: d.title, group: "Docs", detail: d.path, keywords: [d.name], icon: <IconDoc />, run: () => setMode("doc", d.path) });
    }
    for (const h of helpers) {
      add({ id: `lib:${h.path}`, label: h.path, group: "Helpers", detail: h.used_by.length ? `used by ${h.used_by.join(", ")}` : undefined, icon: <IconCode />, run: () => setMode("helper", h.path) });
    }
    if (HUB_PROJECT && hubListing) {
      const isAdmin = !!hubListing.hub_env?.can_edit || who?.user?.role === "admin";
      out.push(...hubCommands(hubListing, { place: { page: "project", id: HUB_PROJECT }, isAdmin, host: who?.host, recent: RECENT_PROJECTS }));
    }
    return out;
  };

  const page = (
    <div {...stylex.props(styles.app, embed && styles.appEmbed)}>
      {/* The app bar: where you are, what you do with the project as a whole, and the app's own menus. */}
      {!embed && (
        <header {...stylex.props(styles.bar, styles.appBar)}>
          {/* The project: its name and its menu (ProjectMenu.tsx), then what is done with it as a whole (Share, its settings, Run stale). */}
          <Brand
            home={HUB_PROJECT ? "/" : undefined}
            menu={
              project && (
                <ProjectMenu
                  name={project.name}
                  canEdit={canEdit}
                  onHub={!!HUB_PROJECT}
                  canShare={canShare}
                  canFork={canFork}
                  canGroup={canGroup}
                  inGroup={!!hubProject?.group}
                  canDelete={canDelete}
                  onPick={pickProjectAction}
                />
              )
            }
          >
            {project?.name ?? "…"}
          </Brand>
          <HStack gap={1} vAlign="center">
            <AgentBusyDot work={agentWork} busy={agentBusy} compact={compact} />
            <PresenceFaces others={present} most={phone ? 1 : undefined} />
            {canShare && (
              <Button
                label="Share"
                icon={<IconShare />}
                isIconOnly={compact}
                tooltip="Who can open and change this project"
                onClick={() => setSharing(true)}
              />
            )}
            {project && <HostActions project={HUB_PROJECT ?? project.id} params={graphOverrides} isIconOnly={compact} />}
            {project && settingsButton}
            {canRun && project && runControls(compact)}
          </HStack>
          <span {...stylex.props(styles.grow)} />
          {/* The app: search and commands, help, the theme, and who is signed in. */}
          <HStack gap={0.5} vAlign="center">
            <HostHome isIconOnly={compact} />
            <SearchField onOpen={() => setMenuOpen(true)} isIconOnly={compact} />
            <HelpMenu onCommands={() => setMenuOpen(true)} />
            <IconButton
              variant="ghost"
              label={dark ? "Light theme" : "Dark theme"}
              tooltip={dark ? "Light theme" : "Dark theme"}
              icon={dark ? <IconSun /> : <IconMoon />}
              onClick={toggleTheme}
            />
            <SignedInAs />
          </HStack>
        </header>
      )}
      <div {...stylex.props(styles.body)}>
        {/* On a hub, its left nav: home, admin and the other projects (HubNav.tsx). */}
        {HUB_PROJECT && !embed && <HubNav place={{ page: "project", id: HUB_PROJECT }} listing={hubListing} onChanged={loadHubListing} />}
        <div {...stylex.props(styles.content, (!canEdit || asAdmin) && styles.contentBanner)}>
          {(!canEdit || asAdmin) && (
            <div>
              <AdminBanner />
              {!canEdit && <ViewOnlyBanner aiOn={aiOn} />}
            </div>
          )}

          <div ref={workspaceRef} {...stylex.props(styles.workspace, !agentOpen && styles.workspaceRail, agentOpen && !sheet && sized.side(side.size))}>
            <div {...stylex.props(styles.main)}>
              {/* The project's bar: its two faces, what the graph is doing, and New node. */}
              <div ref={barRef} {...stylex.props(styles.bar, styles.workBar)}>
                <TabList ref={tabsRef} role="tablist" value={mode === "views" || mode === "graph" || mode === "data" || mode === "doc" || mode === "timeline" ? mode : ""} onChange={(v) => (v === "timeline" ? openTimeline(timelineFilter) : setMode(v as Mode))} xstyle={[styles.modes, (phone || fit.tabsScroll) && styles.modesScroll]}>
                  <Tab value="graph" label="Graph" />
                  <Tab value="views" label="Views" endContent={project?.views.length && !phone ? <Badge label={project.views.length} /> : undefined} />
                  <Tab value="data" label="Data" endContent={tableCount && !phone ? <Badge label={tableCount} /> : undefined} />
                  <Tab value="doc" label="Docs" endContent={docs?.length && !phone ? <Badge label={docs.length} /> : undefined} />
                  <Tab value="timeline" label="Timeline" endContent={newPosts && !phone ? <Badge variant="info" label={`${newPosts} new`} /> : undefined} />
                </TabList>
                {/* Two ways to read the same graph: drawn, or top to bottom as a notebook. On a phone (or a bar with no room), one button that switches. */}
                {mode === "graph" && nodes.length > 0 &&
                  (phone || fit.toggleOne ? (
                    <IconButton
                      variant="ghost"
                      label={layout === "notebook" ? "Show as a canvas" : "Show as a notebook"}
                      tooltip={layout === "notebook" ? "Show the graph as a canvas" : "Show the graph as a notebook"}
                      icon={layout === "notebook" ? <IconGraph /> : <IconNotebook />}
                      onClick={() => setLayout(layout === "notebook" ? "canvas" : "notebook")}
                    />
                  ) : (
                    <SegmentedControl size="sm" value={layout} onChange={(v) => setLayout(v as Layout)} label="Show the graph as">
                      <SegmentedControlItem value="canvas" label="Canvas" icon={<IconGraph />} isLabelHidden={!fit.toggleLabels} />
                      <SegmentedControlItem value="notebook" label="Notebook" icon={<IconNotebook />} isLabelHidden={!fit.toggleLabels} />
                    </SegmentedControl>
                  ))}
                <span {...stylex.props(styles.grow)} />
                {!conn && <Badge variant="error" label="Reconnecting…" xstyle={styles.counts} />}
                {/* The graph's own state and actions: with the graph, not with the views. */}
                {mode === "graph" && (<>
                {fit.counts && !phone && (
                <HStack gap={3} vAlign="center" xstyle={styles.counts}>
                  {COUNTED.map((s) =>
                    counts[s] ? (
                      <HStack key={s} gap={1.5} vAlign="center">
                        <StateDot state={s} />
                        <Text type="supporting" color="secondary" hasTabularNumbers>
                          {counts[s]} {s}
                        </Text>
                      </HStack>
                    ) : null,
                  )}
                </HStack>
                )}
                {project && project.params.length > 0 && (
                  <GraphParams
                    specs={project.params}
                    overrides={graphOverrides}
                    onChange={changeGraphParams}
                    canEdit={canRun}
                    nodes={nodes}
                    backfill={backfill}
                    isIconOnly={!fit.buttonLabels}
                  />
                )}
                {canRun && (canEdit || embed) && (
                  <HStack gap={1} vAlign="center">
                    {canEdit && !blank && <Button label="New node" icon={<IconPlus />} isIconOnly={!fit.buttonLabels} tooltip="Add a node to the graph" onClick={() => setNewOpen(true)} />}
                    {/* Embedded there is no app bar, so Run stale stays with the graph. */}
                    {embed && runControls(!fit.buttonLabels)}
                  </HStack>
                )}
                </>)}
                {embed && project && settingsButton}
              </div>

              {mode === "timeline" && project ? (
                <TimelinePage
                  project={project}
                  dark={dark}
                  filter={timelineFilter}
                  onFilter={openTimeline}
                  onOpenNode={openNode}
                  onOpenView={openView}
                  onOpenDoc={(path) => setMode("doc", path)}
                />
              ) : mode === "data" && project ? (
                <Suspense fallback={<div {...stylex.props(styles.wide)} />}>
                  <DataPage
                    project={project}
                    dark={dark}
                    table={dataTable}
                    source={dataSource}
                    envRefreshKey={env}
                    canEdit={canEdit}
                    canConnect={canRun}
                    canPrompt={agent.filter}
                    onAskAI={askAI}
                    onTable={(t) => {
                      // One made a moment ago is not in the graph this page has: read again first, or it is shown as missing.
                      if (t && !nodes.some((n) => n.name === splitKey(t).folder)) void refresh().then(() => setMode("data", t));
                      else setMode("data", t);
                    }}
                    onSource={openSource}
                    onEnvironment={(name) => setEnvOpen(name ? { name } : {})}
                    onEnvChanged={() => void refreshEnv()}
                    onOpenNode={openNode}
                    onAddFiles={addFiles}
                    canAddFiles={canAddFiles}
                    canFill={canRun}
                    onNodeMade={(name) => void refresh().then(() => openNode(name))}
                  />
                </Suspense>
              ) : mode === "doc" && project ? (
                <Suspense fallback={<div {...stylex.props(styles.wide)} />}>
                  <DocsPage
                    project={project}
                    dark={dark}
                    open={docPath}
                    onPick={(path) => setMode("doc", path)}
                    onOpenNode={openNode}
                    onOpenView={openView}
                    onOpenDoc={(path) => setMode("doc", path)}
                  />
                </Suspense>
              ) : mode === "helper" && helper && project ? (
                <section {...stylex.props(styles.wide)}>
                  <Suspense fallback={null}>
                    <HelperEditor key={helper} path={helper} project={project} dark={dark} onClose={toGraph} onOpenNode={(name) => { openNode(name); setShowCode((n) => n + 1); }} />
                  </Suspense>
                </section>
              ) : mode === "history" ? (
                <section {...stylex.props(styles.wide)}>
                  <div {...stylex.props(styles.wideHead)}>
                    {tag ? <IconTag /> : <IconClock />}
                    <Heading level={4} accessibilityLevel={2}>{tag ? `Tag ${tag}` : "Code history"}</Heading>
                    <Text type="supporting" color="secondary" maxLines={1} xstyle={styles.wideHint}>
                      {tag ? "The code as tagged, beside the code now." : "Every saved version of the code. Pick one to compare it and restore it."}
                    </Text>
                    <span {...stylex.props(styles.grow)} />
                    {tag && <Button size="sm" variant="ghost" label="All history" tooltip="Every saved version of the code" onClick={() => setTag(null)} />}
                    <IconButton variant="ghost" size="sm" label="Close the history" tooltip="Close and go back to the graph" icon={<IconClose />} onClick={toGraph} />
                  </div>
                  <Suspense fallback={null}>
                  {tag ? (
                    <TagBrowser
                      key={tag}
                      name={tag}
                      tick={codeTick}
                      dark={dark}
                      onRestored={() => refresh()}
                      onDeleted={() => {
                        setTag(null);
                        setTagTick((n) => n + 1);
                      }}
                    />
                  ) : (
                    <HistoryBrowser filter={{}} tick={codeTick} dark={dark} layout="side" path={rev?.path} rev={rev?.id} deletedFilter onRestored={() => refresh()} />
                  )}
                  </Suspense>
                </section>
              ) : mode === "settings" ? (
                <Suspense fallback={<div {...stylex.props(styles.wide)} />}>
                  <ProjectSettings
                    canEdit={canEdit}
                    project={project}
                    knownTags={knownTags}
                    onDescribe={async (change) => {
                      await api.describe(change);
                      await refresh();
                      if (HUB_PROJECT) loadHubListing();
                    }}
                    pkgs={pkgs}
                    onPkgs={setPkgs}
                    env={env}
                    onEnv={setEnv}
                    nodes={nodes}
                    onPackages={() => setPkgOpen("python")}
                    onEnvironment={(name) => setEnvOpen(name ? { name } : {})}
                    onSources={(id) => openSource(id ?? "")}
                    onSchedule={() => openPage("schedule")}
                    onStorage={() => openPage("storage")}
                    onClose={() => setMode(beforeSettings.current)}
                  />
                </Suspense>
              ) : mode === "schedule" ? (
                <Suspense fallback={<div {...stylex.props(styles.wide)} />}>
                  <Schedule tick={project} onOpenNode={openNode} onBack={() => openPage("settings")} />
                </Suspense>
              ) : mode === "storage" ? (
                <Suspense fallback={<div {...stylex.props(styles.wide)} />}>
                  <Storage tick={project} onOpenNode={openNode} onBack={() => openPage("settings")} />
                </Suspense>
              ) : mode === "views" ? (
                <Suspense fallback={<div {...stylex.props(styles.wide)} />}>
                  <Views project={project} nodes={nodes} dark={dark} open={viewOpen} onOpenNode={openNode} onShown={viewShown} screen={onScreen.screen} onPick={(view) => goTo({ page: "views", view })} />
                </Suspense>
              ) : !answered ? (
                <div />
              ) : blank ? (
                <StartPanel
                  canEdit={canEdit}
                  aiOn={cfg && cfg.ai_enabled}
                  chat={agentOpen && sideTab === "agent" ? "open" : keptChat() ? "closed" : "none"}
                  onAsk={askAI}
                  onOpenAgent={() => openSide("agent")}
                  onNewNode={() => setNewOpen(true)}
                  onSources={() => openSource("")}
                  onFiles={(files) => addFiles(files, null)}
                />
              ) : (
                <div {...stylex.props(styles.graph, !agentOpen && styles.graphRail, layout === "notebook" && styles.graphNotebook, !inspectorOpen && styles.graphFolded)}>
                  <div {...stylex.props(styles.canvas)}>
                    {layout === "notebook" ? (
                      <Suspense fallback={null}>
                        {liveProject && (
                          <Notebook
                            project={liveProject}
                            selected={selected}
                            flash={flash}
                            dark={dark}
                            onSelect={setSelected}
                            onOpenView={openView}
                            onOpenDoc={(path) => setMode("doc", path)}
                            onEdit={editNode}
                            aiEnabled={aiOn}
                          />
                        )}
                      </Suspense>
                    ) : (
                      <ReactFlowProvider>
                        {liveProject && <Canvas project={liveProject} selected={selected} flash={flash} dark={dark} onSelect={setSelected} bring={bring === selected ? bring : null} onCame={came} onOpenView={openView} onOpenPosts={(node) => openTimeline({ node, stage: null })} />}
                      </ReactFlowProvider>
                    )}
                  </div>
                  {!inspectorOpen ? (
                    <section {...stylex.props(styles.pane, styles.paneFolded)} aria-label="Inspector">
                      {sheet ? (
                        <Button
                          variant="ghost"
                          label={sel ? `Inspect ${sel.name}` : "Query outputs"}
                          icon={<span {...stylex.props(styles.chevron, styles.chevronUp)}><IconChevronRight /></span>}
                          onClick={() => setInspectorKept("open")}
                        />
                      ) : (
                        <IconButton
                          variant="ghost"
                          label="Open the inspector"
                          tooltip={sel ? `Open the inspector: ${sel.name}` : "Open the inspector"}
                          icon={<span {...stylex.props(styles.chevron, styles.chevronLeft)}><IconChevronRight /></span>}
                          onClick={() => setInspectorKept("open")}
                        />
                      )}
                      {sel && <StateDot state={sel.state} label={`${sel.name}: ${sel.state}`} />}
                    </section>
                  ) : (
                  <section {...stylex.props(styles.pane)}>
                    {sel ? (
                      <Suspense fallback={null}>
                      <Inspector
                        key={sel.name}
                        node={sel}
                        nodes={nodes}
                        logs={logs}
                        runProgress={runProgress}
                        posted={posted[sel.name]}
                        dark={dark}
                        aiEnabled={aiOn}
                        onAskAI={askAI}
                        onDeleted={() => setSelected(null)}
                        onInstall={(pkg) => installFor(sel.name, pkg)}
                        installing={rerun.includes(sel.name)}
                        showCode={showCode}
                        onCollapse={() => setInspectorKept("closed")}
                        down={sheet}
                        present={onNode(present, sel.name)}
                        onEditing={setEditingNode}
                        onOpenFiles={(folder) => setMode("data", folder)}
                      />
                      </Suspense>
                    ) : (
                      <Overview nodes={nodes} onSelect={setSelected} onCollapse={() => setInspectorKept("closed")} down={sheet} />
                    )}
                  </section>
                  )}
                </div>
              )}
            </div>

            {!answered ? null : agentOpen ? (
              <div {...stylex.props(styles.side)}>
              {!sheet && <ResizeHandle resizable={side} isReversed position="overlay" pillPlacement="center" label="Resize the side panel" xstyle={styles.sideHandle} />}
              <SidePanel
                sheet={sheet}
                enabled={aiOn}
                agent={agent.tab}
                model={cfg?.model ?? ""}
                selected={sel}
                view={onScreen.view}
                readView={onScreen.read}
                hasNodes={nodes.length > 0}
                onTouch={touch}
                onSelect={openNode}
                onCollapse={collapseSide}
                takeFocus={sideFocus.current}
                tab={sideTab}
                onTab={setSideTab}
                pendingPrompt={pendingPrompt}
                onPromptTaken={clearPrompt}
                draft={draft}
                onFiles={canAddFiles ? (files) => addFiles(files, null, true) : undefined}
                files={<FileTree project={project} current={treeCurrent} onOpen={openFile} />}
                history={
                  <Suspense fallback={null}>
                  <HistoryRail
                    tick={codeTick}
                    tagTick={tagTick}
                    current={mode === "history" && !tag ? (rev?.id ?? null) : null}
                    onOpen={openRev}
                    currentTag={mode === "history" ? tag : null}
                    onOpenTag={openTag}
                  />
                  </Suspense>
                }
              />
              </div>
            ) : (
              <SideRail agent={agent.tab} bar={sheet} onOpen={railTo} takeFocus={sideFocus.current ? sideTab : null} />
            )}
          </div>
        </div>
      </div>

      <DropFiles on={canAddFiles && !!project && mode !== "views" && !adding} folder={openFolder} agent={agent.ask} onDrop={(files, toAgent, dropped) => addFiles(files, toAgent ? null : openFolder, toAgent, dropped)} />
      <Suspense fallback={null}>
        {adding && project && (
          <AddFiles
            key={adding.seq}
            files={adding.files}
            folder={adding.folder}
            dropped={adding.dropped}
            maxBytes={cfg?.file_max_bytes}
            canEdit={canEdit}
            nodes={nodes}
            canPrompt={agent.ask}
            onAskAI={askAI}
            onOpen={(key) => {
              void refresh().then(() => setMode("data", key));
            }}
            onClose={() => setAdding(null)}
            onAdded={
              adding.agent
                ? (folder, names) => {
                    void refresh();
                    openSide("agent");
                    setDraft({ id: ++promptSeq.current, text: droppedPrompt(folder, names) });
                  }
                : undefined
            }
          />
        )}
        {sharing && HUB_PROJECT && (
          <ShareDialog
            project={HUB_PROJECT}
            name={project?.name}
            self={acc?.user?.uid ?? null}
            views={project?.views}
            view={shareView ?? (mode === "views" ? (shownView.current ?? undefined) : undefined)}
            onClose={() => {
              setSharing(false);
              setShareView(null);
            }}
          />
        )}
        {renaming && project && (
          <RenameDialog
            id={project.id}
            name={project.name}
            save={async (name) => {
              await api.rename(name);
              await refresh();
            }}
            onClose={() => setRenaming(false)}
          />
        )}
        {grouping && hubProject && hubListing && (
          <ProjectGroupDialog
            project={hubProject}
            groups={hubListing.groups ?? []}
            people={!!hubListing.sharing?.people}
            onClose={() => setGrouping(false)}
            onDone={() => {
              setGrouping(false);
              loadHubListing();
            }}
          />
        )}
        {deleting && hubProject && <DeleteDialog project={hubProject} onClose={() => setDeleting(false)} onDeleted={() => location.assign(asAdmin ? adminProjects() : "/")} />}
        {forking && HUB_PROJECT && <ForkDialog project={HUB_PROJECT} name={project?.name ?? HUB_PROJECT} onClose={() => setForking(false)} />}
        {pkgOpen && <PackagesDialog state={pkgs} onChange={setPkgs} initial={pkgOpen} onClose={() => setPkgOpen(null)} />}
        {manifestOpen && <ManifestDialog path={manifestOpen} onClose={() => setManifestOpen(null)} />}
        {envOpen && (
          <EnvDialog
            key={envOpen.name ?? ""}
            initialName={envOpen.name}
            onChange={setEnv}
            onClose={() => setEnvOpen(null)}
          />
        )}
        {canRun && project && viewTasks.length > 0 && (
          <Suspense fallback={null}>
            <ViewTasks project={project} dark={dark} tasks={viewTasks} onDone={(id) => setViewTasks((q) => q.filter((t) => t.id !== id))} />
          </Suspense>
        )}
        {/* Each new version of a view is rendered out of sight once, so its errors reach the agent (ViewCheck.tsx): not in a published workbench, which has none. */}
        {canRun && !SNAPSHOT && project?.views.some((v) => !v.browser && !v.parse_error && v.state !== "error") && (
          <Suspense fallback={null}>
            <ViewCheck project={project} dark={dark} />
          </Suspense>
        )}
        {newOpen && (
          <NewNodeDialog
            nodes={nodes}
            initialDeps={selected ? [selected] : []}
            onBrowseSources={() => {
              setNewOpen(false);
              openSource("");
            }}
            onClose={() => setNewOpen(false)}
            onCreated={(name) => {
              setNewOpen(false);
              refresh().then(() => setSelected(name));
            }}
          />
        )}
      </Suspense>
      {menuOpen && (
        <Suspense fallback={null}>
          <LazyCommandMenu
            isOpen
            onOpenChange={setMenuOpen}
            commands={commands}
            onAsk={agent.ask ? askAI : undefined}
            placeholder={HUB_PROJECT ? "Go to a node, view, doc or project, or run a command" : undefined}
          />
        </Suspense>
      )}
      <AgentWorking work={agentWork} busy={agentBusy} project={project?.name ?? "this project"} />
    </div>
  );
  return (
    <ViewOpenContext.Provider value={viewOpener}>
      <ViewPageContext.Provider value={viewPage}>{page}</ViewPageContext.Provider>
    </ViewOpenContext.Provider>
  );
}

/**
 * The workbench's frame. Two bars, from the outside in: the app bar (the
 * project with Share and its settings on the left, the app on the right), then
 * the project's bar (Graph and Views, and the graph's own state and actions).
 * Under them the main area, and the side panel beside it (Agent, Files and
 * History).
 *
 *   > 1100px   main | side panel 340 (or its 40px rail), dragged by its
 *              edge from 280 to 35% of the width (at most 600)
 *              the graph: canvas | inspector (or its 40px rail), the
 *              inspector a share of what the side panel leaves
 *   <= 1100px  one column: canvas over inspector; the side panel is a bar
 *              along the bottom that opens as a sheet over them
 *   <= 900px   the app bar's buttons lose their words (`compact`)
 *   the project's bar, by its own width: Canvas | Notebook, then its
 *              buttons, lose their words, then the state counts go (`fit`)
 *   <= 560px   the tabs lose their counts and Canvas | Notebook is one
 *              button (`phone`); on the smallest phones the tabs scroll
 */
const NARROW = "@media (max-width: 1100px)";
const COMPACT = "@media (max-width: 900px)";
const PHONE = "@media (max-width: 560px)";

const styles = stylex.create({
  app: { display: "grid", gridTemplateRows: "auto minmax(0, 1fr)", height: "100dvh" },
  appEmbed: { gridTemplateRows: "minmax(0, 1fr)" },
  // Under the app bar: the hub's left nav (on a hub), beside the project.
  body: { display: "flex", minHeight: 0 },
  content: { display: "grid", gridTemplateRows: "minmax(0, 1fr)", flexGrow: 1, minWidth: 0, minHeight: 0 },
  contentBanner: { gridTemplateRows: "auto minmax(0, 1fr)" },
  bar: {
    display: "flex",
    alignItems: "center",
    gap: { default: spacingVars["--spacing-3"], [COMPACT]: spacingVars["--spacing-2"], [PHONE]: spacingVars["--spacing-1"] },
    minWidth: 0,
    paddingInline: { default: spacingVars["--spacing-4"], [COMPACT]: spacingVars["--spacing-2"], [PHONE]: spacingVars["--spacing-1"] },
    backgroundColor: colorVars["--color-background-surface"],
    borderBottomWidth: "1px",
    borderBottomStyle: "solid",
    borderBottomColor: colorVars["--color-border"],
  },
  appBar: { paddingBlock: spacingVars["--spacing-2"] },
  // The tabs sit on the bar's bottom edge, so the bar itself has no padding there.
  workBar: { paddingBlock: 0, minHeight: "40px" },
  // The tabs keep their words: what is beside them gives way first (barLayout.ts).
  modes: { alignSelf: "flex-end", flexShrink: 0 },
  // On the smallest phones they scroll rather than be cut off.
  modesScroll: { flexShrink: 1, minWidth: 0, overflowX: "auto", scrollbarWidth: "none" },
  grow: { flexGrow: 1 },
  // The state counts are on the canvas's nodes too: the last of the bar's layouts leaves them out.
  // "Reconnecting…" keeps its word too: the tabs scroll first (barLayout.ts).
  counts: { flexShrink: 0, whiteSpace: "nowrap" },
  workspace: {
    display: "grid",
    gridTemplateColumns: { default: "minmax(0, 1fr) 340px", [NARROW]: "minmax(0, 1fr)" },
    gridTemplateRows: "minmax(0, 1fr)",
    minHeight: 0,
  },
  workspaceRail: {
    gridTemplateColumns: { default: "minmax(0, 1fr) 40px", [NARROW]: "minmax(0, 1fr)" },
    gridTemplateRows: { default: "minmax(0, 1fr)", [NARROW]: "minmax(0, 1fr) 40px" },
  },
  main: { display: "grid", gridTemplateRows: "auto minmax(0, 1fr)", minWidth: 0, minHeight: 0 },
  graph: {
    display: "grid",
    gridTemplateColumns: { default: "minmax(0, 1fr) clamp(380px, 42%, 600px)", [NARROW]: "minmax(0, 1fr)" },
    gridTemplateRows: { default: "minmax(0, 1fr)", [NARROW]: "minmax(180px, 42%) minmax(0, 1fr)" },
    minHeight: 0,
  },
  // The notebook is read more than the inspector at a narrow width: it gets the larger share.
  graphNotebook: {
    gridTemplateRows: { default: "minmax(0, 1fr)", [NARROW]: "minmax(0, 3fr) minmax(0, 2fr)" },
  },
  graphRail: {
    gridTemplateColumns: { default: "minmax(0, 1fr) clamp(400px, 39%, 680px)", [NARROW]: "minmax(0, 1fr)" },
  },
  // The inspector folded: a rail beside the canvas, a bar under it on a narrow window.
  graphFolded: {
    gridTemplateColumns: { default: "minmax(0, 1fr) 40px", [NARROW]: "minmax(0, 1fr)" },
    gridTemplateRows: { default: "minmax(0, 1fr)", [NARROW]: "minmax(0, 1fr) auto" },
  },
  paneFolded: {
    flexDirection: { default: "column", [NARROW]: "row" },
    alignItems: "center",
    gap: spacingVars["--spacing-2"],
    paddingBlock: { default: spacingVars["--spacing-2"], [NARROW]: 0 },
    paddingInline: { default: 0, [NARROW]: spacingVars["--spacing-2"] },
    minHeight: { default: 0, [NARROW]: "40px" },
  },
  chevron: { display: "block" },
  chevronLeft: { transform: "rotate(180deg)" },
  chevronUp: { transform: "rotate(-90deg)" },
  // The side panel and the handle on its edge; on a narrow window the panel is a sheet and the frame steps aside.
  side: { position: "relative", display: { default: "grid", [NARROW]: "contents" }, gridTemplateColumns: "minmax(0, 1fr)", gridTemplateRows: "minmax(0, 1fr)", minWidth: 0, minHeight: 0 },
  // Astryx's overlay handle sits on its pane's end edge: this one belongs on the start edge, astride the border.
  sideHandle: { insetInlineEnd: "auto", insetInlineStart: "calc(var(--resize-handle-hit-area, 16px) / -2)" },
  canvas: { position: "relative", minWidth: 0, minHeight: 0 },
  pane: {
    display: "flex",
    flexDirection: "column",
    minWidth: 0,
    minHeight: 0,
    backgroundColor: colorVars["--color-background-surface"],
    borderColor: colorVars["--color-border"],
    borderStyle: "solid",
    borderWidth: 0,
    borderInlineStartWidth: { default: "1px", [NARROW]: 0 },
    borderTopWidth: { default: 0, [NARROW]: "1px" },
  },
  wide: { display: "flex", flexDirection: "column", minWidth: 0, minHeight: 0, backgroundColor: colorVars["--color-background-surface"] },
  wideHead: {
    display: "flex",
    alignItems: "center",
    gap: spacingVars["--spacing-2"],
    paddingBlock: spacingVars["--spacing-2"],
    paddingInline: spacingVars["--spacing-4"],
    color: colorVars["--color-text-secondary"],
    borderBottomWidth: "1px",
    borderBottomStyle: "solid",
    borderBottomColor: colorVars["--color-border"],
  },
  wideHint: { display: { default: "block", [NARROW]: "none" } },
});

// The workbench's columns as the side panel's width makes them (wide windows only: a narrow one has no column for it).
const sized = stylex.create({
  side: (width: number) => ({ gridTemplateColumns: `minmax(0, 1fr) ${width}px` }),
});
