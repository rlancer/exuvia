import { useEffect, useMemo, useRef, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { api, type Project, type ProjectView, type ViewLogEntry, type ViewTask, type ViewTaskResult } from "./api";
import { ViewFrame } from "./views/frame";
import { paramsState } from "./views/params";
import type { FrameStatus, ViewBridge } from "./views/host";
import type { ConsoleMessage } from "./views/protocol";

// How long a view is given to render before its script is given up on, and
// how long the script itself may take (the server waits a little longer).
const RENDER_MS = 20000;
const SCRIPT_MS = 40000;

/** `in App.tsx:42` for an error that says where. */
const where = (s: { file?: string; line?: number }) => (s.file ? ` in ${s.file}${s.line ? `:${s.line}` : ""}` : "");

/**
 * Replays the scripts the server asks for (the agent's `interact_view`), one
 * at a time: each loads its view in a frame of its own, out of sight, waits
 * for it to render, replays the steps in it (views/script.ts) and sends back
 * what they did with what the frame wrote to its console. A view's code
 * runs only in a browser, so this page is where the agent that wrote a view
 * gets to try its controls. Mounted in the workbench for someone who can
 * edit; it reads what the view reads at the project's parameters, and a
 * script can run nothing: the view's own actions need a person's click.
 */
export default function ViewTasks({ project, dark, tasks, onDone }: { project: Project; dark: boolean; tasks: ViewTask[]; onDone: (id: string) => void }) {
  const task = tasks[0];
  if (!task) return null;
  return <Run key={task.id} task={task} project={project} dark={task.dark ?? dark} onDone={() => onDone(task.id)} />;
}

function Run({ task, project, dark, onDone }: { task: ViewTask; project: Project; dark: boolean; onDone: () => void }) {
  // The view as it is now: the page's own copy of the project may be a moment behind the write this script follows.
  const [view, setView] = useState<ProjectView | null>(null);
  const params = useMemo(() => paramsState(project.params), [project.params]);
  const bridge = useRef<ViewBridge | null>(null);
  const said = useRef<ViewLogEntry[]>([]);
  const started = useRef(performance.now());
  const state = useRef<"loading" | "running" | "done">("loading");
  const timer = useRef<number | undefined>(undefined);

  const finish = (result: Omit<ViewTaskResult, "console" | "dark">) => {
    if (state.current === "done") return;
    state.current = "done";
    window.clearTimeout(timer.current);
    api
      .finishViewTask(task.view, task.id, { ...result, console: said.current, dark })
      .catch(() => {})
      .finally(onDone);
  };
  const finishRef = useRef(finish);
  finishRef.current = finish;

  useEffect(() => {
    timer.current = window.setTimeout(() => finishRef.current({ error: `The view did not render in ${RENDER_MS / 1000} seconds.` }), RENDER_MS);
    api.view(task.view).then(setView, (e: Error) => finishRef.current({ error: `Could not load the view: ${e.message}` }));
    return () => window.clearTimeout(timer.current);
  }, [task.view]);

  // By the frame's own clock when it says (the clock the steps are timed by), else by this page's since the frame was asked for.
  const add = (e: Omit<ViewLogEntry, "ms"> & { ms?: number }) => {
    if (said.current.length < 300) said.current.push({ ...e, ms: Math.round(e.ms ?? performance.now() - started.current) });
  };
  const onConsole = (m: ConsoleMessage) => add(m);
  const onStatus = (s: FrameStatus) => {
    if ("error" in s) {
      add({ level: "error", text: s.error, file: s.file, line: s.line, phase: s.phase, ms: s.ms });
      // An error before the view is up is why there is nothing to try; one after is what a step set off.
      if (state.current === "loading") finish({ error: `The view failed with a ${s.phase} error${where(s)}: ${s.error}` });
    } else if (s.phase === "rendered" && state.current === "loading" && bridge.current) {
      state.current = "running";
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => finish({ error: `The steps did not finish in ${SCRIPT_MS / 1000} seconds.` }), SCRIPT_MS);
      void bridge.current.runScript(task.steps).then((o) => finish({ steps: o.steps, requests: o.requests }));
    }
  };

  if (!view) return null;
  return (
    <div {...stylex.props(styles.away, styles.size(task.width, task.height))} aria-hidden>
      <ViewFrame
        view={view}
        params={params}
        dark={dark}
        hidden={false}
        onParams={async () => params}
        onStatus={onStatus}
        onConsole={onConsole}
        onBridge={(b) => (bridge.current = b)}
      />
    </div>
  );
}

const styles = stylex.create({
  // In the window, so the browser keeps the frame's clock and layout going
  // (a frame off the page gets no animation frames and no resize observers),
  // but not to be seen or touched: under the page, clear, and out of the pointer's way.
  away: {
    position: "fixed",
    insetInlineStart: 0,
    top: 0,
    display: "flex",
    opacity: 0,
    zIndex: -1,
    pointerEvents: "none",
  },
  size: (width: number, height: number) => ({ width: `${width}px`, height: `${height}px` }),
});
