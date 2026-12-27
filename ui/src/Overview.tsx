import { lazy, Suspense, useEffect, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, radiusVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Heading } from "@astryxdesign/core/Heading";
import { IconButton } from "@astryxdesign/core/IconButton";
import { List, ListItem } from "@astryxdesign/core/List";
import { Text } from "@astryxdesign/core/Text";
import { api, type Column, type GraphNode, type RunRow } from "./api";
import { ago } from "./util";
import { IconChevronRight, MOD } from "./icons";
import { DownloadMenu, tableItems } from "./Export";
import { saveQuery } from "./download";
import { DataTable } from "./NodeOutput";
import { CopyButton } from "./ui/CopyButton";
import { StateDot } from "./ui/state";
import { useColorMode } from "./theme/colorMode";

// The query box's editor is CodeMirror, which the rest of the first screen
// (the canvas, this pane, the agent) does without: it comes on its own, into a
// box already the size and ground it will have, so nothing moves when it does.
const QueryEditor = lazy(() => import("./QueryEditor"));

/** The inspector's own control to fold it away: toward the edge it folds to. */
export function CollapseInspector({ onCollapse, down }: { onCollapse: () => void; down?: boolean }) {
  return (
    <IconButton
      variant="ghost"
      label="Collapse the inspector"
      tooltip="Collapse the inspector"
      icon={<span {...stylex.props(styles.chevron, down && styles.chevronDown)}><IconChevronRight /></span>}
      onClick={onCollapse}
    />
  );
}

/**
 * The pane with no node selected: a query over the nodes' outputs, and the
 * runs of the whole graph, newest first. On the first screen, so it is kept
 * apart from the inspector's node view (Inspector.tsx), which is fetched when
 * a node is first picked.
 */
export function Overview(props: { nodes: GraphNode[]; onSelect: (n: string) => void; onCollapse?: () => void; down?: boolean }) {
  const [dark] = useColorMode();
  const [q, setQ] = useState("");
  const firstTable = props.nodes.find((n) => n.output_kind === "table")?.name;
  useEffect(() => {
    if (!q && firstTable) setQ(`select * from ${firstTable} limit 100`);
  }, [firstTable, q]);
  const [res, setRes] = useState<{ columns: Column[]; rows: unknown[][] } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [runs, setRuns] = useState<RunRow[]>([]);
  const tick = props.nodes.map((n) => n.last_run?.id + ":" + n.last_run?.status).join();
  useEffect(() => {
    api.recentRuns().then(setRuns);
  }, [tick]);
  const exec = async () => {
    setErr(null);
    try {
      setRes(await api.query(q));
    } catch (e) {
      setErr((e as Error).message);
      setRes(null);
    }
  };
  return (
    <div {...stylex.props(styles.overview)}>
      <section {...stylex.props(styles.section)}>
        <div {...stylex.props(styles.sectionHead)}>
          <Heading level={4} accessibilityLevel={3}>
            Query outputs
          </Heading>
          {props.onCollapse && <CollapseInspector onCollapse={props.onCollapse} down={props.down} />}
        </div>
        <div
          {...stylex.props(styles.query)}
          onKeyDownCapture={(e) => {
            if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
              e.preventDefault();
              e.stopPropagation();
              exec();
            }
          }}
        >
          <Suspense fallback={<div {...stylex.props(styles.queryWait)} />}>
            <QueryEditor value={q} onChange={setQ} dark={dark} />
          </Suspense>
        </div>
        <div {...stylex.props(styles.queryRow)}>
          <Button size="sm" variant="primary" label="Run query" onClick={exec} />
          <DownloadMenu
            small
            align="left"
            label="Download"
            title="Download the query's whole result"
            disabled={!q.trim()}
            groups={[{ title: "Whole result", items: tableItems((f) => saveQuery(q, f)) }]}
          />
          <Text type="supporting" color="secondary">
            DuckDB · every table node is a view · {MOD}Enter
          </Text>
        </div>
        {err && (
          <Banner
            status="error"
            title={
              <Text type="code" wordBreak="break-word" xstyle={styles.pre}>
                {err}
              </Text>
            }
            endContent={<CopyButton text={err} label="Copy error" />}
          />
        )}
        {res && (
          <div {...stylex.props(styles.result)}>
            <DataTable columns={res.columns} rows={res.rows} />
          </div>
        )}
      </section>
      <section {...stylex.props(styles.section)}>
        <Heading level={4} accessibilityLevel={3}>
          Recent runs
        </Heading>
        {runs.length ? (
          <div {...stylex.props(styles.recent)}>
            <List density="compact" hasDividers>
              {runs.slice(0, 25).map((r) => (
                <ListItem
                  key={r.id}
                  onClick={() => props.onSelect(r.node)}
                  startContent={<StateDot state={r.status} />}
                  label={
                    <Text maxLines={1}>
                      <Text type="code" weight="medium">
                        {r.node}
                      </Text>{" "}
                      <Text color="secondary">
                        · {r.status} · {r.trigger}
                        {r.started_by ? ` · ${r.started_by}` : ""}
                        {r.authorized_by ? ` · as ${r.authorized_by}` : ""}
                      </Text>
                    </Text>
                  }
                  endContent={
                    <Text type="supporting" color="secondary" hasTabularNumbers textWrap="nowrap">
                      {ago(r.queued_at)}
                    </Text>
                  }
                />
              ))}
            </List>
          </div>
        ) : (
          <EmptyState isCompact title="No runs yet" description="Run a node and it shows here." />
        )}
      </section>
    </div>
  );
}

const styles = stylex.create({
  pre: { whiteSpace: "pre-wrap" },
  // In the overview the rows reach into the pane's padding, so their dots are on the headings' line.
  recent: { marginInline: `calc(${spacingVars["--spacing-2"]} * -1)` },
  overview: {
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-6"],
    flexGrow: 1,
    minWidth: 0,
    minHeight: 0,
    overflow: "auto",
    padding: spacingVars["--spacing-4"],
  },
  section: { display: "flex", flexDirection: "column", gap: spacingVars["--spacing-2"], minWidth: 0 },
  sectionHead: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: spacingVars["--spacing-2"] },
  chevron: { display: "block" },
  chevronDown: { transform: "rotate(90deg)" },
  // The query box: an editor a few lines tall, which its corner drags taller.
  query: {
    display: "flex",
    flexDirection: "column",
    height: "96px",
    minHeight: "64px",
    maxHeight: "50vh",
    overflow: "hidden",
    resize: "vertical",
    borderWidth: "1px",
    borderStyle: "solid",
    borderColor: { default: colorVars["--color-border-emphasized"], ":focus-within": colorVars["--color-accent"] },
    borderRadius: radiusVars["--radius-element"],
  },
  // The box while its editor is on its way: the editor's ground, filling it.
  queryWait: { flexGrow: 1, backgroundColor: "var(--exuvia-code-background)" },
  queryRow: { display: "flex", flexWrap: "wrap", alignItems: "center", gap: spacingVars["--spacing-2"] },
  result: {
    maxHeight: "340px",
    overflow: "auto",
    borderWidth: "1px",
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    borderRadius: radiusVars["--radius-element"],
  },
});
