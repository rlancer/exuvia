import { useEffect, useMemo, useRef, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import type { Project, ProjectView } from "./api";
import { ViewFrame } from "./views/frame";
import { paramsState } from "./views/params";
import type { FrameStatus } from "./views/host";

// How long a view that rendered stays up for an error that comes later (once
// its data has loaded), and how long one that says nothing is given.
const SETTLE_MS = 4000;
const GIVE_UP_MS = 20000;

/** A version of a view no page has rendered yet (`browser` null), and that can be rendered (App.tsx asks the same). */
const unchecked = (v: ProjectView) => !v.browser && !v.parse_error && v.state !== "error";

/**
 * Renders, out of sight, each version of a view that no page has rendered
 * yet, one at a time, so what it does reaches the server (ViewFrame reports
 * it, see `api.reportView`). A view's code runs only in a browser: without
 * this, the agent that wrote a view would not know it crashed until someone
 * opened it. Mounted in the workbench for someone who can edit; it reads
 * what the view reads at the project's parameters, and runs nothing.
 */
export default function ViewCheck({ project, dark }: { project: Project; dark: boolean }) {
  // Versions already rendered here, whatever the snapshot says yet.
  const [done, setDone] = useState<Set<string>>(() => new Set());
  const next = project.views.find((v) => unchecked(v) && !done.has(v.name + v.hash)) ?? null;
  const params = useMemo(() => paramsState(project.params), [project.params]);
  const key = next ? next.name + next.hash : null;
  const timer = useRef<number | undefined>(undefined);

  const finish = (k: string) => {
    window.clearTimeout(timer.current);
    setDone((d) => new Set(d).add(k));
  };

  useEffect(() => {
    if (!key) return;
    timer.current = window.setTimeout(() => finish(key), GIVE_UP_MS);
    return () => window.clearTimeout(timer.current);
  }, [key]);

  if (!next || !key) return null;
  const onStatus = (s: FrameStatus) => {
    if ("error" in s) finish(key);
    else if (s.phase === "rendered") {
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => finish(key), SETTLE_MS);
    }
  };
  return (
    <div {...stylex.props(styles.away)} aria-hidden>
      <ViewFrame key={key} view={next} params={params} dark={dark} hidden={false} onParams={async () => params} onStatus={onStatus} />
    </div>
  );
}

const styles = stylex.create({
  // Laid out at a window's size, so a chart measures a width, but off the page.
  away: {
    position: "fixed",
    insetInlineStart: "-10000px",
    top: 0,
    width: "1024px",
    height: "720px",
    display: "flex",
    pointerEvents: "none",
    visibility: "hidden",
  },
});
