import { useContext, useEffect, useMemo, useRef, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { borderVars, colorVars, radiusVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Dialog, DialogHeader } from "@astryxdesign/core/Dialog";
import { HStack } from "@astryxdesign/core/HStack";
import { IconButton } from "@astryxdesign/core/IconButton";
import { Layout, LayoutContent } from "@astryxdesign/core/Layout";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Text } from "@astryxdesign/core/Text";
import { api, type ViewSnapshot } from "./api";
import type { ShownView as Shown } from "./chat";
import { IconExpand, IconWindow } from "./icons";
import { SnapshotFrame, type SnapshotReads } from "./SnapshotFrame";
import { ShownSince, shownStyles, useShown } from "./ShownSince";
import { useColorMode } from "./theme/colorMode";
import { failed } from "./toast";
import { paramsText } from "./timelinePosts";
import { ViewOpenContext } from "./views/frame";
import type { FrameStatus } from "./views/host";

/** Whether the block has come near the window's view; once it has, it stays true. A chat may have many views, each a page of its own. */
function useSeen() {
  const ref = useRef<HTMLElement>(null);
  const [seen, setSeen] = useState(false);
  useEffect(() => {
    if (seen || !ref.current) return;
    const io = new IntersectionObserver((es) => es.some((e) => e.isIntersecting) && setSeen(true));
    io.observe(ref.current);
    return () => io.disconnect();
  }, [seen]);
  return [ref, seen] as const;
}

/**
 * A view the agent showed in its chat: the view itself, in its sandboxed
 * frame, at the files and the runs it had when it was shown. Edited, or with
 * another output of a node it reads, it says so and offers the current one.
 */
export function ShownView({ chat, shown }: { chat: string; shown: Shown }) {
  const [dark] = useColorMode();
  const [ref, seen] = useSeen();
  const [full, setFull] = useState(false);
  const { read, current, setCurrent, loading } = useShown(api.shownView, chat, shown.id, seen);
  const opener = useContext(ViewOpenContext);
  const { name } = shown.view;
  const snap = read?.data?.view ?? null;
  const asked = shown.asked && paramsText(shown.asked);
  const now = !!read?.current;
  // The one shown reads its own runs; the current one is the project's view.
  const reads = useMemo<SnapshotReads>(
    () =>
      now
        ? {
            data: (node, part) => api.viewData(name, node, snap?.params, part ?? undefined),
            query: (sql) => api.viewQuery(name, sql, snap?.params),
          }
        : {
            data: (node, part) => api.shownData(chat, shown.id, node, part ?? undefined),
            query: (sql) => api.shownQuery(chat, shown.id, sql),
          },
    [now, name, snap, chat, shown.id],
  );
  const frame = snap && <Frame key={now ? "now" : "then"} snap={snap} reads={reads} dark={dark} />;
  return (
    <figure ref={ref} {...stylex.props(shownStyles.block)} aria-label={shown.title} aria-busy={loading}>
      <HStack gap={2} hAlign="between" vAlign="start">
        <div>
          <Text weight="medium">{shown.title}</Text>
          {asked && (
            <Text type="supporting" color="secondary" display="block">
              {asked}
            </Text>
          )}
        </div>
        <HStack gap={0.5}>
          {opener && (
            <IconButton
              size="sm"
              variant="ghost"
              label="Open in Views"
              tooltip="Open the current version in Views"
              icon={<IconWindow />}
              onClick={() => void opener("view", name).catch(failed("Could not open the view"))}
            />
          )}
          {snap && <IconButton size="sm" variant="ghost" label="Full screen" tooltip="Open it full screen" icon={<IconExpand size={12} />} onClick={() => setFull(true)} />}
        </HStack>
      </HStack>
      {!read && (
        <div {...stylex.props(styles.box, styles.waiting)}>
          <Spinner size="sm" aria-label="Loading the view" />
        </div>
      )}
      {frame && <div {...stylex.props(styles.box)}>{frame}</div>}
      <ShownSince read={read} at={shown.at} current={current} loading={loading} onCurrent={setCurrent} />
      {full && snap && (
        <Dialog isOpen onOpenChange={(open) => !open && setFull(false)} variant="fullscreen">
          <Layout
            header={<DialogHeader title={shown.title} subtitle={asked || undefined} onOpenChange={() => setFull(false)} />}
            content={
              <LayoutContent isScrollable={false} padding={0}>
                <div {...stylex.props(styles.full)}>{frame}</div>
              </LayoutContent>
            }
          />
        </Dialog>
      )}
    </figure>
  );
}

function Frame({ snap, reads, dark }: { snap: ViewSnapshot; reads: SnapshotReads; dark: boolean }) {
  const [status, setStatus] = useState<FrameStatus>({ phase: "loading" });
  // A crash while it runs is said in the frame itself.
  const problem = snap.problem ?? ("error" in status && status.phase === "compile" ? status.error : null);
  return (
    <>
      {problem && (
        <Text type="supporting" color="secondary" maxLines={3} xstyle={styles.problem}>
          {problem}
        </Text>
      )}
      {!snap.problem && <SnapshotFrame snap={snap} reads={reads} dark={dark} surface="chat" onStatus={setStatus} />}
    </>
  );
}

const styles = stylex.create({
  // As tall as a view on a phone needs to be of use, and no taller than the chat it is in.
  box: {
    display: "flex",
    flexDirection: "column",
    height: "min(420px, 60vh)",
    overflow: "hidden",
    borderWidth: borderVars["--border-width"],
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    borderRadius: radiusVars["--radius-container"],
  },
  waiting: { alignItems: "center", justifyContent: "center" },
  problem: { paddingBlock: spacingVars["--spacing-2"], paddingInline: spacingVars["--spacing-3"] },
  full: { display: "flex", flexDirection: "column", height: "100%", minHeight: 0 },
});
