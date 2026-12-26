import { useEffect, useMemo, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { borderVars, colorVars, radiusVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { CodeBlock } from "@astryxdesign/core/CodeBlock";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { Dialog, DialogHeader } from "@astryxdesign/core/Dialog";
import { HStack } from "@astryxdesign/core/HStack";
import { IconButton } from "@astryxdesign/core/IconButton";
import { Layout, LayoutContent } from "@astryxdesign/core/Layout";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { api, type ShownRows } from "./api";
import type { Shown } from "./chat";
import { IconExpand } from "./icons";
import { DataTable, RowsChart, RowsTable, rowsSource } from "./NodeOutput";
import { rowsText, sinceText } from "./shownWords";
import { useColorMode } from "./theme/colorMode";

/** The most rows drawn at once; a longer table draws those in view. */
const DRAWN_ROWS = 200;
/** A chart's height in the chat, in px. */
const CHART_HEIGHT = 240;

/**
 * A chart or table the agent showed in its chat (exuvia/shown.py), drawn from
 * the outputs the answer was about: they are read again whenever the chat is
 * opened. Where a node has made another output since, it says so and offers
 * the current figures; where the output then is not kept any more, only those.
 */
export default function ShownBlock({ chat, shown }: { chat: string; shown: Shown }) {
  const [dark] = useColorMode();
  const [current, setCurrent] = useState(false);
  const [full, setFull] = useState(false);
  const [read, setRead] = useState<{ current: boolean; data: ShownRows | null; error: string | null } | null>(null);
  useEffect(() => {
    let live = true;
    api.shownRows(chat, shown.id, current).then(
      (data) => live && setRead({ current, data, error: null }),
      (e: Error) => live && setRead({ current, data: null, error: e.message }),
    );
    return () => {
      live = false;
    };
  }, [chat, shown.id, current]);
  // While the others are on their way, the ones before stay on screen.
  const data = read?.data ?? null;
  const gone = !!data?.gone.length && !read?.current;
  const loading = read?.current !== current;
  const hasRows = !!data && !gone && data.rows.length > 0;
  const since = data && sinceText(data, shown.at, !!read?.current);
  const count = data && !gone && (!shown.chart || !data.rows.length) ? rowsText(data) : null;
  return (
    <figure {...stylex.props(styles.block)} aria-label={shown.title} aria-busy={loading}>
      <HStack gap={2} hAlign="between" vAlign="start">
        <Text weight="medium">{shown.title}</Text>
        {hasRows && (
          <IconButton
            size="sm"
            variant="ghost"
            label="Full screen"
            tooltip={shown.chart ? "Open it full screen, with its rows and its query" : "Open it full screen, with its query"}
            icon={<IconExpand size={12} />}
            onClick={() => setFull(true)}
          />
        )}
      </HStack>
      {!read && (
        <div {...stylex.props(styles.waiting, !!shown.chart && styles.waitingChart)}>
          <Spinner size="sm" aria-label="Reading the figures" />
        </div>
      )}
      {read?.error && <Banner status="error" title={read.error} />}
      {hasRows && (shown.chart ? <Chart shown={shown} data={data} dark={dark} /> : <Table shown={shown} data={data} />)}
      {(since || count || read?.error) && (
        <HStack gap={2} hAlign="between" vAlign="center">
          <Text type="supporting" color="secondary" hasTabularNumbers>
            {[count, since].filter(Boolean).join(" · ")}
          </Text>
          {(read?.error || since) && !(read?.current && data?.gone.length) && (
            <Button
              size="sm"
              variant="ghost"
              label={current ? "Show as answered" : "Show current"}
              isLoading={loading}
              onClick={() => setCurrent(!current)}
              xstyle={styles.keep}
            />
          )}
        </HStack>
      )}
      {full && hasRows && <FullScreen shown={shown} data={data} dark={dark} onClose={() => setFull(false)} />}
    </figure>
  );
}

function Chart({ shown, data, dark, fill }: { shown: Shown; data: ShownRows; dark: boolean; fill?: boolean }) {
  // The same object while the rows are the same: a new one draws the chart again.
  const rows = useMemo(() => ({ kind: "table" as const, columns: data.columns, rows: data.rows }), [data]);
  return <RowsChart name={shown.title} chart={shown.chart} data={rows} dark={dark} height={fill ? "fill" : CHART_HEIGHT} narrow={!fill} />;
}

/** The rows, in a scroller no taller than the chat has room for, or as tall as its box (`fill`). */
function Table({ shown, data, fill }: { shown: Shown; data: ShownRows; fill?: boolean }) {
  const long = data.rows.length > DRAWN_ROWS;
  const source = useMemo(() => (long ? rowsSource(data.columns, data.rows) : null), [data, long]);
  return (
    <div {...stylex.props(styles.table, long && styles.long, fill && styles.fill)} tabIndex={0} role="region" aria-label={`${shown.title}: rows`}>
      {source ? <RowsTable columns={data.columns} source={source} resetKey={data} /> : <DataTable columns={data.columns} rows={data.rows} />}
    </div>
  );
}

/** The chart or table as large as the window, with what it was made from. */
function FullScreen({ shown, data, dark, onClose }: { shown: Shown; data: ShownRows; dark: boolean; onClose: () => void }) {
  return (
    <Dialog isOpen onOpenChange={(open) => !open && onClose()} variant="fullscreen">
      <Layout
        header={<DialogHeader title={shown.title} subtitle={rowsText(data)} onOpenChange={() => onClose()} />}
        content={
          <LayoutContent isScrollable={false}>
            <div {...stylex.props(styles.body)}>
              {shown.chart ? <Chart shown={shown} data={data} dark={dark} fill /> : <Table shown={shown} data={data} fill />}
              <VStack gap={2}>
                {shown.chart && (
                  <Collapsible chevronPosition="start" defaultIsOpen={false} trigger={<Text weight="medium">The rows</Text>}>
                    <Table shown={shown} data={data} />
                  </Collapsible>
                )}
                <Collapsible chevronPosition="start" defaultIsOpen={false} trigger={<Text weight="medium">The query</Text>}>
                  <CodeBlock code={shown.sql} language="sql" size="sm" width="100%" maxHeight={240} />
                </Collapsible>
              </VStack>
            </div>
          </LayoutContent>
        }
      />
    </Dialog>
  );
}

const styles = stylex.create({
  block: { display: "flex", flexDirection: "column", gap: spacingVars["--spacing-2"], minWidth: 0, margin: 0 },
  waiting: { display: "flex", alignItems: "center", justifyContent: "center", paddingBlock: spacingVars["--spacing-4"] },
  // As tall as the chart that comes, so the chat does not move under the reader.
  waitingChart: { height: `${CHART_HEIGHT}px`, paddingBlock: 0 },
  table: {
    display: "flex",
    flexDirection: "column",
    maxHeight: "320px",
    overflow: "auto",
    borderWidth: borderVars["--border-width"],
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    borderRadius: radiusVars["--radius-container"],
  },
  // Its rows scroll in a box of their own (RowsTable), which takes this one's height.
  long: { height: "320px", overflow: "hidden" },
  fill: { flexGrow: 1, flexShrink: 1, flexBasis: 0, minHeight: "200px", maxHeight: "none", height: "auto" },
  // Beside a line that wraps, the button keeps its whole label.
  keep: { flexShrink: 0 },
  body: { display: "flex", flexDirection: "column", gap: spacingVars["--spacing-3"], height: "100%", minHeight: 0, overflowY: "auto" },
});
