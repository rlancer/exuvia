import { useMemo } from "react";
import type { ProjectView, ViewSnapshot } from "./api";
import { ViewFrame } from "./views/frame";
import type { FrameStatus, ViewSource } from "./views/host";
import type { Surface } from "./views/protocol";

/** Where a snapshot's data comes from. Keep it the same object while it reads the same runs. */
export type SnapshotReads = Pick<ViewSource, "data" | "query">;

/**
 * A view as it was at one moment, in its sandboxed frame: a timeline post's
 * (Timeline.tsx), or one the agent showed in its chat (ShownView.tsx). Its
 * files, its parameters and the runs it reads are the snapshot's.
 */
export function SnapshotFrame({
  snap,
  reads,
  dark,
  surface,
  onStatus,
}: {
  snap: ViewSnapshot;
  reads: SnapshotReads;
  dark: boolean;
  surface: Surface;
  onStatus: (s: FrameStatus) => void;
}) {
  const view = useMemo<ProjectView>(
    () => ({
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
    }),
    [snap],
  );
  const source = useMemo<ViewSource>(
    () => ({
      ...reads,
      bundle: async () => ({
        name: snap.name,
        title: snap.title,
        entry: snap.entry,
        reads: snap.reads,
        bundle: snap.bundle ?? {
          ok: false,
          code: "",
          css: [],
          line_map: {},
          npm: {},
          error: { message: snap.problem || "This pinned view has no compiled bundle." },
        },
      }),
      fixed: "This view shows one moment: its parameters and downloads are in the view's current version.",
    }),
    [snap, reads],
  );
  const params = useMemo(() => ({ params: snap.params, specs: [] }), [snap]);
  return (
    <ViewFrame
      key={view.hash}
      view={view}
      params={params}
      dark={dark}
      hidden={false}
      source={source}
      surface={surface}
      onParams={() => Promise.reject(new Error(source.fixed))}
      onStatus={onStatus}
    />
  );
}
