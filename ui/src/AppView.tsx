import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, radiusVars, shadowVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Divider } from "@astryxdesign/core/Divider";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { IconButton } from "@astryxdesign/core/IconButton";
import { Popover } from "@astryxdesign/core/Popover";
import { Selector } from "@astryxdesign/core/Selector";
import { Spinner } from "@astryxdesign/core/Spinner";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { useMediaQuery } from "@astryxdesign/core/hooks";
import { api, apiUrl, hubApi, HUB_PROJECT, type HubListing, type Project } from "./api";
import { ChatRequest, RequestAccess, useAccess, useChatRequest } from "./Access";
import { APP_HOST } from "./appHost";
import { appSearch, appUrl, paramsOf, projectRoot, type AppFrame } from "./appMode";
import { Brand, Mark } from "./Brand";
import type { Command } from "./commands";
import { codeGroup, DownloadMenu, viewOutputGroups } from "./Export";
import { HelpMenu } from "./Help";
import { HostHome } from "./HostLinks";
import { HUB_ORDER, HUB_PLACEHOLDER, hubCommands, LazyCommandMenu, useCommandMenuOpen } from "./hubCommands";
import { HubNav } from "./HubNav";
import { IconExpand, IconMoon, IconPlay, IconRerun, IconShare, IconSliders, IconSpark, IconSun } from "./icons";
import { SignedInAs } from "./Me";
import { appUpdateMode, pollIntervalMs } from "./appRefresh";
import { SearchField } from "./SearchField";
import { useColorMode } from "./theme/colorMode";
import { openEvents } from "./snapshot";
import { failed } from "./toast";
import { StateDot, statusOf, statusText } from "./ui/state";
import { CopyButton } from "./ui/CopyButton";
import { useMe } from "./useMe";
import type { FrameError, FrameStatus } from "./views/host";
import type { Params } from "./views/protocol";
import { busy, offersRun, projectOpener, Refreshing, runReads, useLiveRefresh, ViewFrame, ViewOpenContext, ViewPageContext, workbenchLinks, type ViewPage } from "./views/frame";
import { ParamBar, paramsState, useParamChange } from "./views/params";
import { useScreen } from "./onScreen";
import { onPageEvent, publishPageEvent } from "./pageEvents";
import { useAwake } from "./awake";

/** How long after an edit the app asks for new outputs often: it is applied after a few seconds, then what reads it runs. */
const EDITED_POLL_FOR_MS = 45_000;

const SidePanel = lazy(() => import("./AgentPanel").then((m) => ({ default: m.SidePanel })));
const ShareDialog = lazy(() => import("./ShareDialog").then((m) => ({ default: m.ShareDialog })));

/**
 * App mode (`?app=<view>`): one view without the workbench around it.
 * With `frame="hub"` (`?app=<view>&frame=hub`), the hub's top bar and left
 * navigation stay around the view so pinned apps live seamlessly inside the hub.
 */
export default function AppView(props: { view: string; frame?: AppFrame }) {
  const access = useAccess();
  const { canChat, isAppReader, access: acc } = access;
  const framed = props.frame === "hub" && !isAppReader && Boolean(HUB_PROJECT) && !APP_HOST;
  const who = useMe();
  const [hubListing, setHubListing] = useState<HubListing | null>(null);
  const [menuOpen, setMenuOpen] = useCommandMenuOpen();
  const compact = useMediaQuery("(max-width: 900px)");
  useEffect(() => {
    if (!framed) return;
    let alive = true;
    hubApi
      .projects()
      .then((l) => alive && setHubListing(l))
      .catch(() => alive && setHubListing(null));
    return () => {
      alive = false;
    };
  }, [framed]);
  const updateMode = appUpdateMode(acc);
  const canShare = !isAppReader && !!HUB_PROJECT && !!acc?.sharing && !(acc.link && !acc.user);
  const [dark, toggleTheme] = useColorMode();
  const [name, setName] = useState(props.view);
  // Null until the address's parameters are read: they need the project's declarations to be typed.
  const [overrides, setOverrides] = useState<Params | null>(null);
  const [project, setProject] = useState<Project | null>(null);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const [badAddress, setBadAddress] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const [conn, setConn] = useState(true);
  // An idle tab lets go of the stream (or pauses polling) and reloads when used again (awake.ts).
  const awake = useAwake();
  const slept = useRef(false);
  const [status, setStatus] = useState<FrameStatus>({ phase: "loading" });
  const [errors, setErrors] = useState<FrameError[]>([]);
  const [toolsOpen, setToolsOpen] = useState(false);
  const [sharing, setSharing] = useState(false);
  // The agent, where a model is set up: its chat opens beside the view for those it answers (an editor, and a viewer the owner lets chat).
  const [model, setModel] = useState<string | null>(null);
  const asksModel = canChat || (!isAppReader && !!acc?.can_request);
  const [asking, setAsking] = useState(false);
  // For a viewer the owner has not let chat, Ask opens a request to them instead.
  const chatRequest = useChatRequest(!!model);
  const [requesting, setRequesting] = useState(false);
  const asked = useRef(false);
  const corner = useRef<HTMLDivElement>(null);
  const sheet = useMediaQuery("(max-width: 1100px)");
  const onScreen = useScreen();
  useEffect(() => {
    if (!asksModel) return;
    let live = true;
    api.config().then((c) => live && setModel(c.ai_enabled ? c.model : null), () => {});
    return () => {
      live = false;
    };
  }, [asksModel]);
  const firstLoad = useRef(true);
  const etagRef = useRef<{ paramsKey: string; tag: string | null }>({ paramsKey: "", tag: null });
  const appScopeParam = isAppReader || (acc?.link && !acc.user) ? name : null;

  const pollProject = useCallback(async (params: Params, conditional: boolean): Promise<boolean> => {
    const paramsKey = JSON.stringify(params);
    const tag = conditional && etagRef.current.paramsKey === paramsKey ? etagRef.current.tag : null;
    const res = await api.projectPoll(params, tag, appScopeParam);
    etagRef.current = { paramsKey, tag: res.etag };
    setConn(true);
    if (!res.changed) return false;
    setProject(res.project);
    setLoadErr(null);
    return true;
  }, [appScopeParam]);

  // The project at our parameter set, read again on every graph or run event.
  useEffect(() => {
    let live = true;
    const params = overrides ?? {};
    const paramsKey = JSON.stringify(params);
    const tag = overrides !== null && etagRef.current.paramsKey === paramsKey ? etagRef.current.tag : null;
    api.projectPoll(params, tag, appScopeParam).then(
      (res) => {
        if (!live) return;
        etagRef.current = { paramsKey, tag: res.etag };
        setConn(true);
        if (!res.changed) return;
        const p = res.project;
        if (overrides === null) {
          const fromAddress = paramsOf(location.search, p.params);
          setOverrides(fromAddress);
          if (Object.keys(fromAddress).length) return; // read again at those values
        }
        firstLoad.current = false;
        setProject(p);
        setLoadErr(null);
      },
      (e: Error) => {
        if (!live) return;
        // The address's parameters were refused: show the view at the defaults and say why.
        if (firstLoad.current && overrides && Object.keys(overrides).length) {
          setBadAddress(e.message);
          setOverrides({});
        } else setLoadErr(e.message);
      },
    );
    return () => {
      live = false;
    };
  }, [overrides, tick, appScopeParam]);

  // Signed-in users keep a real-time SSE stream; anonymous share links avoid holding open sockets.
  useEffect(() => {
    if (updateMode !== "sse") return;
    if (!awake) {
      slept.current = true;
      return;
    }
    if (slept.current) {
      slept.current = false;
      setTick((t) => t + 1);
    }
    const es = openEvents(apiUrl("/api/events"));
    let pending: number | null = null;
    es.onopen = () => setConn(true);
    es.onerror = () => setConn(false);
    es.onmessage = (m) => {
      const e = JSON.parse(m.data);
      publishPageEvent(e);
      if ((e.type === "graph" || e.type === "run" || e.type === "hello") && pending === null)
        pending = window.setTimeout(() => {
          pending = null;
          setTick((t) => t + 1);
        }, 120);
    };
    return () => {
      es.close();
      if (pending) clearTimeout(pending);
    };
  }, [awake, updateMode]);

  // The address says what is shown, so copying it (or reloading) gives the same page.
  useEffect(() => {
    if (overrides) history.replaceState(null, "", location.pathname + appSearch(name, overrides, APP_HOST, framed ? "hub" : "full") + location.hash);
  }, [name, overrides, framed]);

  const views = project?.views ?? [];
  const view = views.find((v) => v.name === name) ?? null;
  const state = useMemo(() => paramsState(project?.params ?? []), [project]);
  const refreshing = useLiveRefresh(view, overrides);
  const viewTitle = view && (view.title || view.name);
  const { screen } = onScreen;
  useEffect(() => screen.show(view && overrides && { name: view.name, title: viewTitle!, params: overrides }), [screen, view?.name, viewTitle, overrides]);
  // The Ask button is back once the chat is closed: the focus returns to it.
  useEffect(() => {
    if (asking) asked.current = true;
    else if (asked.current) corner.current?.querySelector("button")?.focus();
  }, [asking]);

  // Somebody with only the app who fills in one of its tables: what reads it runs in a moment, and they wait to see it.
  const [edited, setEdited] = useState(0);
  useEffect(() => onPageEvent((e) => e.type === "edited" && setEdited(Date.now())), []);
  // Told that it all has run: look now, not at the next turn.
  useEffect(() => (updateMode === "poll" ? onPageEvent((e) => e.type === "caught-up" && void pollProject(overrides ?? {}, true).catch(() => {})) : undefined), [updateMode, overrides, pollProject]);
  useEffect(() => {
    if (!edited) return;
    const t = window.setTimeout(() => setEdited(0), EDITED_POLL_FOR_MS);
    return () => clearTimeout(t);
  }, [edited]);
  const waits = refreshing.length + (edited ? 1 : 0);

  // Anonymous share-link app views poll GET /api/project with ETag / 304 while awake.
  useEffect(() => {
    if (updateMode !== "poll") return;
    if (!awake) {
      slept.current = true;
      return;
    }
    let live = true;
    const check = () => {
      if (overrides === null) return;
      pollProject(overrides, true).catch(() => {
        if (live) setConn(false);
      });
    };
    if (slept.current) {
      slept.current = false;
      check();
    }
    const timer = window.setInterval(check, pollIntervalMs(waits));
    return () => {
      live = false;
      window.clearInterval(timer);
    };
  }, [awake, updateMode, overrides, waits, pollProject]);

  const refreshNow = useCallback(async () => {
    try {
      await pollProject(overrides ?? {}, true);
    } catch (e) {
      setConn(false);
      failed("Couldn't refresh the view")(e);
    }
  }, [overrides, pollProject]);

  useEffect(() => {
    if (project) document.title = `${view ? view.title || view.name : name} · ${project.name}`;
  }, [project, view, name]);

  const changeParams = useParamChange(overrides, (next, p) => {
    etagRef.current = { paramsKey: JSON.stringify(next), tag: null };
    setOverrides(next);
    setProject(p);
    setBadAddress(null);
  });

  const onStatus = useCallback((s: FrameStatus) => {
    setStatus(s);
    if ("error" in s) setErrors((es) => [...es.slice(-19), s]);
  }, []);
  useEffect(() => {
    setErrors([]);
    setStatus({ phase: "loading" });
  }, [view?.hash, name]);

  // A link to another view switches the app to it; a node or a document opens the workbench there (blocked for app-only readers).
  const opener = useMemo(() => {
    if (!project) return null;
    if (isAppReader) {
      return async (kind: string, target: string) => {
        if (kind === "view" && project.views.some((v) => v.name === target)) {
          setName(target);
          return;
        }
        throw new Error("App-scoped access cannot open the project workbench.");
      };
    }
    return projectOpener(project, { ...workbenchLinks(project), onOpenView: setName });
  }, [project, isAppReader]);
  // What the view is told of the page; its `share()` opens the Share dialog that Tools has.
  const viewPage = useMemo<ViewPage>(
    () => ({ project: project?.name ?? HUB_PROJECT ?? "", share: canShare ? () => setSharing(true) : null }),
    [project?.name, canShare],
  );

  const toRun = view ? view.outputs.filter((o) => (o.state !== "fresh" || !o.artifact_id) && !busy(o.state)).map((o) => o.node) : [];
  const workbench = projectRoot(HUB_PROJECT) + `#views/${name}`;
  const title = view ? view.title || view.name : name;
  const problem = !!badAddress || errors.length > 0 || !conn;

  const isAdmin = !!hubListing?.hub_env?.can_edit || who?.user?.role === "admin";
  const commands = (): Command[] => {
    const out: Command[] = [
      { id: "theme", label: dark ? "Light theme" : "Dark theme", group: "Actions", icon: dark ? <IconSun /> : <IconMoon />, keywords: ["theme", "dark", "light", "mode"], run: toggleTheme },
    ];
    if (HUB_PROJECT && hubListing) {
      out.push(...hubCommands(hubListing, { place: { page: "app", id: HUB_PROJECT }, isAdmin, host: who?.host }));
    }
    return out;
  };
  const wrapFramed = (inner: React.ReactNode) => {
    if (!framed || !HUB_PROJECT) return inner;
    return (
      <div {...stylex.props(styles.shell)}>
        <header {...stylex.props(styles.bar)}>
          <Brand home="/">{title}</Brand>
          <span {...stylex.props(styles.grow)} />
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
            <SignedInAs hub />
          </HStack>
        </header>
        <div {...stylex.props(styles.body)}>
          <HubNav place={{ page: "app", id: HUB_PROJECT }} listing={hubListing} />
          <div {...stylex.props(styles.stage)}>{inner}</div>
        </div>
        {menuOpen && (
          <Suspense fallback={null}>
            <LazyCommandMenu isOpen onOpenChange={setMenuOpen} commands={commands} order={HUB_ORDER} placeholder={HUB_PLACEHOLDER} />
          </Suspense>
        )}
      </div>
    );
  };

  if (!project) {
    return wrapFramed(
      <div {...stylex.props(styles.center, framed && styles.centerFramed)}>
        {loadErr ? <Banner status="error" title={loadErr} /> : <Spinner aria-label="Loading the view" />}
      </div>,
    );
  }

  if (!view || view.state === "error") {
    return wrapFramed(
      <div {...stylex.props(styles.center, framed && styles.centerFramed)}>
        <EmptyState
          icon={<Mark size={40} />}
          title={view ? `${title} can't be shown` : `No view named ${name}`}
          headingLevel={1}
          description={view ? (view.reason ?? "Its view.json needs fixing.") : "It was renamed or deleted, or the address is wrong."}
          actions={
            !isAppReader ? (
              <Button variant="primary" label="Open the workbench" href={view ? workbench : projectRoot(HUB_PROJECT) + "#views"} />
            ) : undefined
          }
        />
      </div>,
    );
  }

  const tools = (
    <VStack gap={3}>
      <VStack gap={1}>
        <HStack gap={2} vAlign="center">
          <Heading level={4} accessibilityLevel={2} maxLines={1} xstyle={styles.grow}>
            {title}
          </Heading>
          <HStack gap={1.5} vAlign="center" xstyle={styles.fixed}>
            <StateDot state={view.state} />
            <Text type="supporting" weight="medium" xstyle={statusText[statusOf(view.state)]}>
              {view.state}
            </Text>
          </HStack>
        </HStack>
        {view.state !== "ready" && view.reason && (
          <Text type="supporting" xstyle={statusText[statusOf(view.state)]}>
            {view.reason}
          </Text>
        )}
        {!conn && (
          <Text type="supporting" color="secondary">
            {updateMode === "poll" ? "Couldn't reach the project — will retry…" : "Reconnecting to the project…"}
          </Text>
        )}
      </VStack>

      {views.length > 1 && (
        <Selector
          label="View"
          size="sm"
          width="100%"
          options={views.map((v) => ({ value: v.name, label: v.title || v.name, icon: <StateDot state={v.state} /> }))}
          value={name}
          onChange={(v) => v && setName(v)}
        />
      )}

      {state.specs.length > 0 && (
        <VStack gap={1.5}>
          <Text type="supporting" color="secondary">
            Parameters
          </Text>
          <ParamBar specs={project.params} overrides={overrides ?? {}} onChange={changeParams} />
        </VStack>
      )}

      {badAddress && <Banner status="warning" title="The address's parameters were left out" description={badAddress} />}
      {errors.length > 0 && (
        <Banner
          status="error"
          title={`${errors.length} error${errors.length === 1 ? "" : "s"} from the view`}
          description={`${errors[errors.length - 1].phase}: ${errors[errors.length - 1].error}`}
        />
      )}

      {offersRun(view, access) && toRun.length > 0 && (
        <Button
          variant="primary"
          icon={<IconPlay />}
          label={`Run ${toRun.length === 1 ? toRun[0] : `${toRun.length} nodes`}`}
          tooltip="Run the read nodes that are missing or stale, for these parameters"
          clickAction={() => runReads(view, toRun, overrides ?? {}, access).then(() => undefined, failed("Couldn't start the run"))}
        />
      )}

      <Divider />
      <HStack gap={1} vAlign="center" wrap="wrap">
        <Button
          size="sm"
          icon={<IconRerun />}
          label="Refresh"
          tooltip="Check for newer data now"
          clickAction={refreshNow}
        />
        <CopyButton
          text={appUrl(location.origin, HUB_PROJECT, name, overrides ?? {})}
          label="Copy link"
          hasLabel
          tooltip="This view as an app, with these parameters"
        />
        {canShare && (
          <Button
            size="sm"
            icon={<IconShare />}
            label="Share"
            tooltip="Who can open this project, and links for people without an account"
            onClick={() => {
              setToolsOpen(false);
              setSharing(true);
            }}
          />
        )}
        <DownloadMenu
          small
          label="Download"
          align="left"
          up
          title={isAppReader ? `Download approved outputs of ${title}` : `Download what ${title} reads, or its code`}
          groups={[
            ...view.outputs.flatMap((o) => viewOutputGroups(view.name, o, state.params)),
            ...(isAppReader ? [] : [codeGroup({ view: view.name, title: "View code" })]),
          ]}
        />
        <RequestAccess aiOn={!!model} />
      </HStack>
      <HStack gap={1} vAlign="center">
        {!isAppReader && (
          <Button size="sm" variant="ghost" icon={<IconExpand />} label="Open in the workbench" tooltip="The graph, the code and every view" href={workbench} />
        )}
        <span {...stylex.props(styles.grow)} />
        <IconButton
          size="sm"
          variant="ghost"
          label={dark ? "Light theme" : "Dark theme"}
          tooltip={dark ? "Light theme" : "Dark theme"}
          icon={dark ? <IconSun /> : <IconMoon />}
          onClick={toggleTheme}
        />
      </HStack>
    </VStack>
  );

  // `data-view-phase` says how far the view got (loading, compiled, rendered or
  // an error), and `data-view-tools` marks the Tools button: the email renderer
  // (exuvia/render.py) waits on the one and leaves the other out of its picture.
  return wrapFramed(
    <div {...stylex.props(framed ? styles.appFramed : styles.app)} data-view-phase={status.phase}>
      <ViewOpenContext.Provider value={opener}>
        <div {...stylex.props(styles.view)}>
          <ViewPageContext.Provider value={viewPage}>
            <ViewFrame
              key={view.name + view.hash}
              view={view}
              actions={project.actions}
              params={state}
              dark={dark}
              hidden={false}
              refreshing={refreshing}
              onParams={changeParams}
              onStatus={onStatus}
              surface="app"
              onContext={screen.tell}
            />
          </ViewPageContext.Provider>
          {status.phase !== "loading" && refreshing.length > 0 && (
            <div {...stylex.props(styles.refreshing)}>
              <Refreshing view={view} nodes={refreshing} />
            </div>
          )}
          {status.phase === "loading" && (
            <div {...stylex.props(styles.loading)}>
              <Spinner aria-label="Loading the view" />
            </div>
          )}
          <div ref={corner} {...stylex.props(styles.tools, toolsOpen && styles.toolsOpen)} data-view-tools>
            {/* A view with a chat of its own (`ask` in its actions) needs no other. */}
            {model && (canChat || chatRequest) && !asking && !view.actions?.includes("ask") && (
              <Button
                label="Ask"
                tooltip={canChat ? `Ask the agent about ${title}` : chatRequest === "sent" ? "You asked the project's owner to let you chat with the agent" : "Chatting with the agent needs a yes from the project's owner"}
                icon={<IconSpark />}
                onClick={() => (canChat ? setAsking(true) : setRequesting(true))}
                xstyle={styles.toolsButton}
              />
            )}
            <span {...stylex.props(styles.toolsAt)}>
              <Popover label={`Tools for ${title}`} placement="above" alignment="end" width={360} isOpen={toolsOpen} onOpenChange={setToolsOpen} content={tools}>
                <IconButton
                  label="Tools"
                  tooltip="Parameters, views, download, share and the workbench"
                  icon={<IconSliders size={16} />}
                  xstyle={styles.toolsButton}
                />
              </Popover>
              {problem && (
                <span {...stylex.props(styles.dot)}>
                  {errors.length > 0 ? <Badge variant="error" label={errors.length} /> : <StatusDot variant={badAddress ? "warning" : "neutral"} label="Something to look at" />}
                </span>
              )}
            </span>
          </div>
        </div>
        {asking && model && (
          <div {...stylex.props(!sheet && styles.chat)}>
            <Suspense fallback={null}>
              <SidePanel
                enabled
                model={model}
                selected={null}
                view={onScreen.view}
                readView={onScreen.read}
                hasNodes={project.nodes.length > 0}
                onTouch={() => {}}
                onSelect={(node) => workbenchLinks(project).onOpenNode(node)}
                onCollapse={() => setAsking(false)}
                sheet={sheet}
                tab="agent"
                takeFocus
              />
            </Suspense>
          </div>
        )}
      </ViewOpenContext.Provider>
      {requesting && <ChatRequest onClose={() => setRequesting(false)} />}
      <Suspense fallback={null}>
        {sharing && HUB_PROJECT && (
          <ShareDialog project={HUB_PROJECT} name={project.name} self={acc?.user?.uid ?? null} views={views} view={name} onClose={() => setSharing(false)} />
        )}
      </Suspense>
    </div>,
  );
}

const styles = stylex.create({
  // Hub-framed app shell: same top bar + HubNav frame as Hub.tsx and AdminPage.tsx.
  shell: { display: "flex", flexDirection: "column", height: "100dvh", overflow: "hidden", backgroundColor: colorVars["--color-background-body"] },
  bar: {
    display: "flex",
    alignItems: "center",
    gap: spacingVars["--spacing-2"],
    flexShrink: 0,
    minHeight: "48px",
    paddingInline: spacingVars["--spacing-4"],
    backgroundColor: colorVars["--color-background-surface"],
    borderBottomWidth: "1px",
    borderBottomStyle: "solid",
    borderBottomColor: colorVars["--color-border"],
  },
  body: { display: "flex", flexGrow: 1, minHeight: 0, overflow: "hidden" },
  stage: { position: "relative", display: "flex", flexDirection: "column", flexGrow: 1, minWidth: 0, minHeight: 0 },
  // The view has the whole window: no bars, no borders.
  app: { position: "fixed", inset: 0, display: "flex", backgroundColor: colorVars["--color-background-body"] },
  appFramed: { position: "relative", flexGrow: 1, minHeight: 0, display: "flex", backgroundColor: colorVars["--color-background-body"] },
  // The view, and what lies over it.
  view: { position: "relative", display: "flex", flexDirection: "column", flexGrow: 1, minWidth: 0, minHeight: 0 },
  // The agent's chat beside it: as wide as the workbench's to begin with.
  chat: { display: "grid", gridTemplateColumns: "minmax(0, 1fr)", gridTemplateRows: "minmax(0, 1fr)", width: "360px", flexShrink: 0, minHeight: 0 },
  center: { minHeight: "100dvh", display: "grid", placeItems: "center", padding: spacingVars["--spacing-6"] },
  centerFramed: { minHeight: 0, flexGrow: 1 },
  loading: { position: "absolute", inset: 0, display: "grid", placeItems: "center", pointerEvents: "none" },
  // Over the view's top corner while newer data is on its way: the view stays readable under it.
  refreshing: {
    position: "absolute",
    insetBlockStart: spacingVars["--spacing-3"],
    insetInlineEnd: spacingVars["--spacing-3"],
    paddingBlock: spacingVars["--spacing-1"],
    paddingInline: spacingVars["--spacing-3"],
    borderRadius: radiusVars["--radius-full"],
    backgroundColor: colorVars["--color-background-surface"],
    boxShadow: shadowVars["--shadow-med"],
  },
  // The page's controls: in a corner, quiet until they are wanted.
  tools: {
    position: "absolute",
    display: "flex",
    gap: spacingVars["--spacing-2"],
    insetBlockEnd: spacingVars["--spacing-4"],
    insetInlineEnd: spacingVars["--spacing-4"],
    opacity: { default: 0.72, ":hover": 1, ":focus-within": 1 },
    transitionProperty: "opacity",
    transitionDuration: "150ms",
  },
  toolsAt: { position: "relative" },
  toolsOpen: { opacity: 1 },
  toolsButton: { borderRadius: radiusVars["--radius-full"], boxShadow: shadowVars["--shadow-med"] },
  dot: { position: "absolute", insetBlockStart: `calc(${spacingVars["--spacing-1"]} * -1)`, insetInlineEnd: `calc(${spacingVars["--spacing-1"]} * -1)`, pointerEvents: "none" },
  grow: { flexGrow: 1, minWidth: 0 },
  fixed: { flexShrink: 0, whiteSpace: "nowrap" },
});
