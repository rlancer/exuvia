import { useCallback, useMemo, useRef, useState } from "react";
import type { AgentContext, Params } from "./views/protocol";

/** The view someone is looking at, for a question to the agent (`view` of `POST /api/agent`). */
export interface OnScreen {
  name: string;
  /** The run parameters set, beside the defaults. */
  params: Params;
  /** What the view says is chosen or shown in it (`useAgentContext`). */
  context: AgentContext | null;
}

/** Where a page showing a view says so. */
export interface Screen {
  /** The view shown, or null when none is any more. */
  show: (view: { name: string; title: string; params: Params } | null) => void;
  /** What that view says of itself. */
  tell: (context: AgentContext | null) => void;
}

/**
 * The view on screen, for the agent's chat. The page draws again for another
 * view, not for each choice made in one: those are read when a message is sent.
 */
export function useScreen() {
  const now = useRef<Omit<OnScreen, "context"> | null>(null);
  const said = useRef<AgentContext | null>(null);
  const [view, setView] = useState<{ name: string; title: string } | null>(null);
  const show = useCallback<Screen["show"]>((v) => {
    now.current = v && { name: v.name, params: v.params };
    setView((was) => (was?.name === v?.name && was?.title === v?.title ? was : v && { name: v.name, title: v.title }));
  }, []);
  // The frame of the view before says `null` as it goes, so what is said is always the one shown.
  const tell = useCallback<Screen["tell"]>((context) => void (said.current = context), []);
  const read = useCallback((): OnScreen | null => now.current && { ...now.current, context: said.current }, []);
  const screen = useMemo<Screen>(() => ({ show, tell }), [show, tell]);
  return { view, screen, read };
}
