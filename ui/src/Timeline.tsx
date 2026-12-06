import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, radiusVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Button } from "@astryxdesign/core/Button";
import { CheckboxInput } from "@astryxdesign/core/CheckboxInput";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Link } from "@astryxdesign/core/Link";
import { List, ListItem } from "@astryxdesign/core/List";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Text } from "@astryxdesign/core/Text";
import { Tooltip } from "@astryxdesign/core/Tooltip";
import { useMediaQuery } from "@astryxdesign/core/hooks";
import { api, HUB_PROJECT, type Post, type PostView, type Project, type ProjectView, type TimelinePage as Page } from "./api";
import { DocMarkdown, useDocs, type DocLinkHandlers } from "./Doc";
import { IconExpand, IconPost, IconWindow } from "./icons";
import { byDay, hiddenText, paramsText, timeOf, triggerText } from "./timelinePosts";
import { notifyError } from "./toast";
import { StateDot } from "./ui/state";
import { ViewFrame } from "./views/frame";
import type { FrameStatus, ViewSource } from "./views/host";

/** The filter: every node, one node (`#timeline/<node>`), or one stage's nodes. */
export type TimelineFilter = { node: string | null; stage: string | null };

const PAGE = 50;

/** The browser's note of when this project's timeline was last looked at, for the tab's count of new posts. */
const seenKey = (project: string) => `exuvia-timeline-seen:${HUB_PROJECT ?? project}`;
function readSeen(project: string): number | null {
  try {
    const v = Number(localStorage.getItem(seenKey(project)));
    return Number.isFinite(v) && v > 0 ? v : null;
  } catch {
    return null;
  }
}
function writeSeen(project: string, at: number): void {
  try {
    localStorage.setItem(seenKey(project), String(at));
  } catch {
    /* private mode: the count starts over */
  }
}

/**
 * How many posts the timeline has that this browser has not seen, for the
 * Timeline tab. Read again when a node's newest post changes (the project's
 * `posted`); a project never looked at before counts nothing it already has
 * as new, and every post after that first look.
 */
export function useNewPosts(project: Project | null, open: boolean): number {
  const latest = useMemo(() => Math.max(0, ...(project?.nodes ?? []).map((n) => n.posted?.at ?? 0)), [project]);
  const name = project?.name ?? null;
  const [count, setCount] = useState(0);
  useEffect(() => {
    if (!name) return;
    if (open) {
      if (latest) writeSeen(name, latest);
      setCount(0);
      return;
    }
    const seen = readSeen(name);
    if (seen === null) {
      // The first look: what is there is not news, and with nothing there yet the first post will be.
      writeSeen(name, latest || 1);
      return setCount(0);
    }
    if (latest <= seen) return setCount(0);
    let live = true;
    api.timeline({ limit: 100 }).then(
      (p) => live && setCount(p.posts.filter((x) => x.created_at > seen).length),
      () => {},
    );
    return () => {
      live = false;
    };
  }, [name, latest, open]);
  return count;
}

/**
 * Timeline, a mode beside Graph, Views and Docs (`#timeline`,
 * `#timeline/<node>`): what nodes published with `exuvia.post`, run by run,
 * newest first and grouped by day, each post's view shown as it was then.
 * The filters on the left pick a node or a stage, and whether posts from
 * runs someone started (by hand, the agent, the API) show too.
 */
export function TimelinePage(props: {
  project: Project;
  dark: boolean;
  filter: TimelineFilter;
  onFilter: (f: TimelineFilter) => void;
} & DocLinkHandlers) {
  const { project, filter, onFilter } = props;
  const docs = useDocs(project);
  const narrow = useMediaQuery("(max-width: 1100px)");
  const [byHand, setByHand] = useState(false);
  const [page, setPage] = useState<Page | null>(null);
  const [older, setOlder] = useState<Post[]>([]);
  const [loadingMore, setLoadingMore] = useState(false);
  // Read again when a node posts (the project's `posted` changes) or a filter does.
  const stamp = project.nodes.map((n) => `${n.name}:${n.posted?.at ?? ""}`).join();
  const ask = useMemo(
    () => ({ nodes: filter.node ? [filter.node] : undefined, stage: filter.stage, byHand }),
    [filter.node, filter.stage, byHand],
  );
  // What is shown, for a new post to land on top of it rather than replace it.
  const shown = useRef<{ ask: typeof ask; posts: Post[]; more: boolean } | null>(null);
  const [more, setMore] = useState(false);
  useEffect(() => {
    let live = true;
    api.timeline({ ...ask, limit: PAGE }).then(
      (p) => {
        if (!live) return;
        const was = shown.current;
        const last = p.posts[p.posts.length - 1];
        // Older pages already read stay, unless the new first page no longer reaches them (more new posts than a page).
        if (was && was.ask === ask && was.posts.length > PAGE && p.more && last && was.posts[0] && last.created_at <= was.posts[0].created_at) {
          setPage(p);
          setOlder(was.posts.filter((x) => x.created_at < last.created_at));
          setMore(was.more);
          return;
        }
        setPage(p);
        setOlder([]);
        setMore(p.more);
      },
      (e: Error) => live && notifyError(`Could not read the timeline: ${e.message}`),
    );
    return () => {
      live = false;
    };
  }, [ask, stamp]);
  const posts = useMemo(() => [...(page?.posts ?? []), ...older], [page, older]);
  useEffect(() => {
    shown.current = { ask, posts, more };
  }, [ask, posts, more]);
  const loadOlder = useCallback(() => {
    const last = posts[posts.length - 1];
    if (!last) return;
    setLoadingMore(true);
    api
      .timeline({ ...ask, before: last.created_at, limit: PAGE })
      .then((p) => {
        setOlder((o) => [...o, ...p.posts]);
        setMore(p.more);
      }, (e: Error) => notifyError(`Could not read older posts: ${e.message}`))
      .finally(() => setLoadingMore(false));
  }, [ask, posts]);

  const counts = page?.counts ?? null;
  // What the filters count: the posts they would show, so by hand only when those are.
  const countOf = (node: string) => (counts?.nodes[node] ?? 0) - (byHand ? 0 : counts?.nodes_by_hand?.[node] ?? 0);
  const nodes = project.nodes.filter((n) => countOf(n.name) > 0).map((n) => ({ name: n.name, count: countOf(n.name) }));
  const stages = (project.stages ?? [])
    .map((s) => ({ name: s.name, title: s.title || s.name, count: s.nodes.reduce((t, n) => t + countOf(n), 0) }))
    .filter((s) => s.count);
  const stageOf = useMemo(() => new Map((project.stages ?? []).flatMap((s) => s.nodes.map((n) => [n, s.title || s.name] as const))), [project]);
  const stateOf = useMemo(() => new Map(project.nodes.map((n) => [n.name, n.state])), [project]);
  const days = useMemo(() => byDay(posts), [posts]);
  // The newest post with a view shows it at once; the others on asking.
  const firstView = posts.find((p) => p.view && !p.view.problem)?.id ?? null;
  const hidden = byHand ? null : hiddenText(counts?.by_hand ?? 0);

  const filters = (
    <aside {...stylex.props(styles.filters, narrow && styles.filtersNarrow)} aria-label="Filter the timeline">
      <List density="compact" header={<Heading level={5} accessibilityLevel={2} color="secondary" xstyle={styles.listTitle}>Nodes</Heading>}>
        <ListItem
          isSelected={!filter.node && !filter.stage}
          onClick={() => onFilter({ node: null, stage: null })}
          label="All posts"
          endContent={<Text type="supporting" color="secondary">{counts ? counts.total - (byHand ? 0 : counts.by_hand) : ""}</Text>}
        />
        {nodes.map((n) => (
          <ListItem
            key={n.name}
            isSelected={filter.node === n.name}
            onClick={() => onFilter({ node: n.name, stage: null })}
            label={<Text type="code">{n.name}</Text>}
            endContent={<Text type="supporting" color="secondary">{n.count}</Text>}
          />
        ))}
      </List>
      {stages.length > 0 && (
        <List density="compact" header={<Heading level={5} accessibilityLevel={2} color="secondary" xstyle={styles.listTitle}>Stages</Heading>}>
          {stages.map((s) => (
            <ListItem
              key={s.name}
              isSelected={filter.stage === s.name}
              onClick={() => onFilter({ node: null, stage: s.name })}
              label={s.title}
              endContent={<Text type="supporting" color="secondary">{s.count}</Text>}
            />
          ))}
        </List>
      )}
      <div {...stylex.props(styles.byHand)}>
        <CheckboxInput
          label="Runs started by someone too"
          value={byHand}
          onChange={setByHand}
          size="sm"
          description={hidden ?? "Posts from scheduled, cascade, live and replay runs always show."}
        />
      </div>
    </aside>
  );

  return (
    <div {...stylex.props(styles.page, narrow && styles.pageNarrow)}>
      {filters}
      <section {...stylex.props(styles.scroll)} aria-label="Timeline">
        <div {...stylex.props(styles.column)}>
          <HStack gap={3} vAlign="end" xstyle={styles.head}>
            <Heading level={2}>Timeline</Heading>
            <Text type="supporting" color="secondary">
              What the nodes published, newest first. A post belongs to the run that wrote it.
            </Text>
          </HStack>
          {page === null ? (
            <div {...stylex.props(styles.center)}>
              <Spinner aria-label="Loading the timeline" />
            </div>
          ) : posts.length === 0 ? (
            <div {...stylex.props(styles.center)}>
              <EmptyState
                icon={<IconPost />}
                title={filter.node || filter.stage ? "Nothing posted here yet" : "Nothing posted yet"}
                description={
                  "A Python node posts with exuvia.post(markdown, view=\"<view>\") while it runs: a threshold crossed, a data problem worked around, a weekly summary. " +
                  "A post is kept with its run when the run succeeds, and its view is pinned to the data it showed then." +
                  (hidden ? ` ${hidden}` : "")
                }
                actions={hidden ? <Button variant="secondary" label="Show them" onClick={() => setByHand(true)} /> : undefined}
              />
            </div>
          ) : (
            days.map((d) => (
              <section key={d.key} aria-label={d.label} {...stylex.props(styles.day)}>
                <Heading level={6} accessibilityLevel={3} color="secondary">
                  {d.label}
                </Heading>
                {d.posts.map((p) => (
                  <PostRow
                    key={p.id}
                    post={p}
                    project={project}
                    docs={docs}
                    dark={props.dark}
                    stage={stageOf.get(p.node) ?? null}
                    state={stateOf.get(p.node) ?? null}
                    openView={p.id === firstView}
                    onOpenNode={props.onOpenNode}
                    onOpenView={props.onOpenView}
                    onOpenDoc={props.onOpenDoc}
                  />
                ))}
              </section>
            ))
          )}
          {more && (
            <HStack hAlign="center" xstyle={styles.more}>
              <Button variant="secondary" label="Older posts" isLoading={loadingMore} onClick={loadOlder} />
            </HStack>
          )}
        </div>
      </section>
    </div>
  );
}

/** One post: its node, when and how its run started and with which parameters, its Markdown, and its view as it was. */
function PostRow(props: {
  post: Post;
  project: Project;
  docs: ReturnType<typeof useDocs>;
  dark: boolean;
  stage: string | null;
  state: string | null;
  openView: boolean;
} & DocLinkHandlers) {
  const { post: p } = props;
  const when = new Date(p.created_at * 1000).toLocaleString();
  // Which run of the node: a replay posts once per value, all within the same minute.
  const params = paramsText(p.params);
  return (
    <article {...stylex.props(styles.post)} aria-label={`${p.node} at ${timeOf(p)}${params ? `, ${params}` : ""}`}>
      <HStack gap={2} vAlign="center" xstyle={styles.postHead}>
        <HStack gap={1.5} vAlign="center">
          <StateDot state={props.state} />
          <Link
            href={`#notebook/${p.node}`}
            tooltip={`Open ${p.node}`}
            onClick={(e) => {
              e.preventDefault();
              props.onOpenNode(p.node);
            }}
          >
            <Text type="code" weight="semibold">
              {p.node}
            </Text>
          </Link>
        </HStack>
        <Tooltip content={when}>
          <Text type="supporting" color="secondary">
            {[timeOf(p), triggerText(p.trigger), p.started_by, params, props.stage].filter(Boolean).join(" · ")}
          </Text>
        </Tooltip>
        <span {...stylex.props(styles.grow)} />
        <Tooltip content={`The run that posted this: ${p.run_id}. Its log is in ${p.node}'s Runs tab.`}>
          <Text type="code" color="secondary">
            run {p.run_id.slice(0, 6)}
          </Text>
        </Tooltip>
      </HStack>
      <DocMarkdown
        text={p.markdown}
        project={props.project}
        docs={props.docs}
        headingLevelStart={4}
        onOpenNode={props.onOpenNode}
        onOpenView={props.onOpenView}
        onOpenDoc={props.onOpenDoc}
      />
      {p.view && <PostViewBlock post={p} dark={props.dark} startOpen={props.openView} onOpenView={props.onOpenView} />}
    </article>
  );
}

/** A post's view: its title and how current its data was, and on asking the view itself, rendered from the runs and the code it was posted with. */
function PostViewBlock(props: { post: Post; dark: boolean; startOpen: boolean; onOpenView: (name: string) => void }) {
  const v = props.post.view!;
  const [open, setOpen] = useState(props.startOpen && !v.problem);
  const [full, setFull] = useState(false);
  const stale = v.not_fresh;
  const note = v.problem
    ? v.problem
    : stale.length
      ? `Shown with ${stale.join(", ")} out of date or missing at the time`
      : `${Object.keys(v.outputs).join(", ")} as they were when this was posted, and the view's code as it was`;
  return (
    <figure {...stylex.props(styles.view)}>
      <figcaption {...stylex.props(styles.viewHead)}>
        <IconWindow />
        <div {...stylex.props(styles.grow)}>
          <HStack gap={1.5} vAlign="end">
            <Text weight="semibold">{v.title}</Text>
            <Text type="supporting" color="secondary">
              as of this run
            </Text>
          </HStack>
          <HStack gap={1.5} vAlign="center">
            {stale.length > 0 && !v.problem && <StateDot state="stale" />}
            <Text type="supporting" color="secondary" maxLines={2}>
              {note}
            </Text>
          </HStack>
        </div>
        <HStack gap={1} vAlign="center">
          {!v.problem && (
            <Button size="sm" variant="secondary" label={open ? "Hide" : "Show"} onClick={() => setOpen((o) => !o)} />
          )}
          {open && (
            <Button size="sm" variant="ghost" label={full ? "Smaller" : "Taller"} icon={<IconExpand />} onClick={() => setFull((f) => !f)} />
          )}
          <Button size="sm" variant="ghost" label="Current version" onClick={() => props.onOpenView(v.name)} />
        </HStack>
      </figcaption>
      {open && <PinnedPostView post={props.post.id} dark={props.dark} tall={full} />}
    </figure>
  );
}

/** The view of a post, in its sandboxed frame, reading the runs and the files it was posted with. */
function PinnedPostView(props: { post: string; dark: boolean; tall: boolean }) {
  const [snap, setSnap] = useState<PostView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState<FrameStatus>({ phase: "loading" });
  useEffect(() => {
    let live = true;
    api.postView(props.post).then(
      (s) => live && setSnap(s),
      (e: Error) => live && setError(e.message),
    );
    return () => {
      live = false;
    };
  }, [props.post]);
  const view = useMemo<ProjectView | null>(
    () =>
      snap && {
        name: snap.name,
        path: `views/${snap.name}`,
        title: snap.title,
        description: snap.description,
        runtime: "react",
        entry: snap.entry,
        reads: snap.reads,
        docs: snap.docs ?? [],
        actions: snap.actions ?? [],
        files: snap.sources.map((s) => s.path),
        hash: snap.hash,
        parse_error: snap.problem,
        state: "ready",
        reason: null,
        outputs: snap.outputs,
        live: [],
      },
    [snap],
  );
  const source = useMemo<ViewSource | null>(
    () =>
      snap && {
        files: async () => ({
          name: snap.name,
          title: snap.title,
          entry: snap.entry,
          reads: snap.reads,
          files: Object.fromEntries(snap.sources.map((s) => [s.path, s.source])),
        }),
        data: (node, part) => api.postData(snap.post, node, part ?? undefined),
        query: (sql) => api.postQuery(snap.post, sql),
        fixed: "This view shows one moment, as it was posted: its parameters and downloads are in the view's current version.",
      },
    [snap],
  );
  const params = useMemo(() => ({ params: snap?.params ?? {}, specs: [] }), [snap]);
  const problem = error ?? ("error" in status ? status.error : null);
  return (
    <div {...stylex.props(styles.frameBox, props.tall && styles.frameTall)}>
      {problem && (
        <div {...stylex.props(styles.problem)}>
          <Text type="supporting" color="secondary" maxLines={3}>
            {problem}
          </Text>
        </div>
      )}
      {view && source && !view.parse_error ? (
        <ViewFrame
          key={view.hash}
          view={view}
          params={params}
          dark={props.dark}
          hidden={false}
          source={source}
          onParams={() => Promise.reject(new Error(source.fixed))}
          onStatus={setStatus}
        />
      ) : !error ? (
        <div {...stylex.props(styles.center)}>
          <Spinner aria-label="Loading the view" />
        </div>
      ) : null}
    </div>
  );
}

const NARROW = "@media (max-width: 1100px)";

const styles = stylex.create({
  page: {
    display: "grid",
    gridTemplateColumns: "240px minmax(0, 1fr)",
    gridTemplateRows: "minmax(0, 1fr)",
    flexGrow: 1,
    minWidth: 0,
    minHeight: 0,
  },
  pageNarrow: { gridTemplateColumns: "minmax(0, 1fr)", gridTemplateRows: "auto minmax(0, 1fr)" },
  filters: {
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-3"],
    borderInlineEndWidth: "1px",
    borderInlineEndStyle: "solid",
    borderInlineEndColor: colorVars["--color-border"],
    minHeight: 0,
    overflow: "auto",
    padding: spacingVars["--spacing-2"],
    backgroundColor: colorVars["--color-background-surface"],
  },
  filtersNarrow: {
    maxHeight: "200px",
    borderInlineEndWidth: 0,
    borderBottomWidth: "1px",
    borderBottomStyle: "solid",
    borderBottomColor: colorVars["--color-border"],
  },
  listTitle: { paddingInlineStart: spacingVars["--spacing-2"], paddingBlock: spacingVars["--spacing-0-5"] },
  byHand: {
    paddingInline: spacingVars["--spacing-2"],
    paddingTop: spacingVars["--spacing-3"],
    borderTopWidth: "1px",
    borderTopStyle: "solid",
    borderTopColor: colorVars["--color-border"],
  },
  scroll: { minWidth: 0, minHeight: 0, overflowY: "auto" },
  column: {
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-2"],
    maxWidth: "880px",
    marginInline: "auto",
    paddingBlock: spacingVars["--spacing-4"],
    paddingInline: { default: spacingVars["--spacing-6"], [NARROW]: spacingVars["--spacing-3"] },
  },
  head: { flexWrap: "wrap", paddingBottom: spacingVars["--spacing-2"] },
  center: { display: "grid", placeItems: "center", minHeight: "240px", flexGrow: 1 },
  day: { display: "flex", flexDirection: "column", paddingTop: spacingVars["--spacing-3"] },
  post: {
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-2"],
    paddingBlock: spacingVars["--spacing-3"],
    borderBottomWidth: "1px",
    borderBottomStyle: "solid",
    borderBottomColor: colorVars["--color-border"],
    minWidth: 0,
  },
  postHead: { flexWrap: "wrap", minWidth: 0 },
  grow: { flexGrow: 1, minWidth: 0 },
  view: {
    margin: 0,
    borderWidth: "1px",
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    borderRadius: radiusVars["--radius-container"],
    overflow: "hidden",
    backgroundColor: colorVars["--color-background-surface"],
  },
  viewHead: {
    display: "flex",
    flexWrap: "wrap",
    alignItems: "center",
    gap: spacingVars["--spacing-2"],
    paddingBlock: spacingVars["--spacing-2"],
    paddingInline: spacingVars["--spacing-3"],
    color: colorVars["--color-icon-secondary"],
  },
  frameBox: {
    display: "flex",
    flexDirection: "column",
    height: "420px",
    borderTopWidth: "1px",
    borderTopStyle: "solid",
    borderTopColor: colorVars["--color-border"],
  },
  frameTall: { height: "760px" },
  problem: { paddingBlock: spacingVars["--spacing-2"], paddingInline: spacingVars["--spacing-3"] },
  more: { paddingBlock: spacingVars["--spacing-4"] },
});
