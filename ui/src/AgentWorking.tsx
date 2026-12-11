import { useEffect, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, radiusVars, shadowVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Badge } from "@astryxdesign/core/Badge";
import { HStack, VStack } from "@astryxdesign/core/Layout";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Text } from "@astryxdesign/core/Text";
import { Tooltip } from "@astryxdesign/core/Tooltip";
import type { HubWorking } from "./api";
import { busyUntil, describeCall, isBusy, latestCall, whoWorks, type AgentWork } from "./agentWork";

/*
 * While an outside agent (an MCP client) works in the project, the workbench
 * lights up, so nobody mistakes which project it is changing: a glow around
 * the whole window, a pill at its foot that says whose agent it is, the
 * project and what it is doing, and a pulsing dot beside the project's name
 * (App.tsx also flashes each node it touches and marks the tab's title).
 */

/** Whether the agent counts as busy now, kept true until LINGER_MS after its last call (agentWork.ts). */
export function useAgentBusy(work: AgentWork): boolean {
  const [now, setNow] = useState(() => Date.now());
  const until = busyUntil(work);
  useEffect(() => {
    setNow(Date.now());
    if (until === null) return;
    const t = window.setTimeout(() => setNow(Date.now()), Math.max(0, until - Date.now()) + 50);
    return () => clearTimeout(t);
  }, [until, work]);
  return isBusy(work, now);
}

/** The glow around the window and the pill at its foot, while `busy`. */
export function AgentWorking({ work, busy, project }: { work: AgentWork; busy: boolean; project: string }) {
  if (!busy) return null;
  const latest = latestCall(work);
  const going = work.active.length > 0;
  const recent = work.recent.slice(0, 5);
  return (
    <>
      <div aria-hidden {...stylex.props(styles.glow)} />
      <div role="status" aria-live="polite" data-testid="agent-working" {...stylex.props(styles.pill)}>
        <Tooltip
          content={
            recent.length ? (
              <VStack gap={0.5}>
                {recent.map((c, i) => (
                  <Text key={i} type="supporting">
                    {c.ok ? "" : "Failed: "}
                    {describeCall(c)}
                  </Text>
                ))}
              </VStack>
            ) : (
              "Its first call is under way"
            )
          }
        >
          <HStack gap={2} vAlign="center">
            <StatusDot variant="accent" label="Agent working" isPulsing />
            <VStack gap={0}>
              <Text weight="semibold" maxLines={1}>
                {whoWorks(work)} is working in {project}
              </Text>
              <Text type="supporting" color="secondary" maxLines={1}>
                {latest ? describeCall(latest) : "Working"}
                {going ? "…" : ""}
              </Text>
            </VStack>
          </HStack>
        </Tooltip>
      </div>
    </>
  );
}

/** Beside the project's name in the app bar: "Agent working" with a dot that pulses (the dot alone when `compact`). */
export function AgentBusyDot({ work, busy, compact }: { work: AgentWork; busy: boolean; compact?: boolean }) {
  if (!busy) return null;
  const latest = latestCall(work);
  const tip = `${whoWorks(work)} is working in this project over MCP${latest ? `: ${describeCall(latest)}` : ""}`;
  const dot = <StatusDot variant="accent" isPulsing label="Agent working" tooltip={compact ? tip : undefined} xstyle={styles.dot} />;
  if (compact) return dot;
  return (
    <Tooltip content={tip}>
      <Badge variant="neutral" label="Agent working" icon={dot} />
    </Tooltip>
  );
}

/** On a hub's list of projects (Hub.tsx): the project an outside agent is working in now. */
export function AgentWorkingBadge({ working }: { working: HubWorking }) {
  const who = working.by ? `${working.by}'s agent` : "An agent";
  return (
    <Tooltip content={`${who} is working in it over MCP: ${describeCall(working)}`}>
      <Badge variant="neutral" label="Agent working" icon={<StatusDot variant="accent" label="Agent working" isPulsing />} />
    </Tooltip>
  );
}

const REDUCED = "@media (prefers-reduced-motion: reduce)";
const NARROW = "@media (max-width: 1100px)";
const ACCENT = colorVars["--color-accent"];

/** The glow breathes: brighter, then softer. */
const breathe = stylex.keyframes({
  "0%": { opacity: 0.55 },
  "100%": { opacity: 1 },
});

const appear = stylex.keyframes({
  from: { opacity: 0, transform: "translate(-50%, 8px)" },
  to: { opacity: 1, transform: "translate(-50%, 0)" },
});

const styles = stylex.create({
  // Over everything, and catches nothing: the workbench works as it does under it.
  glow: {
    position: "fixed",
    inset: 0,
    zIndex: 60,
    pointerEvents: "none",
    boxShadow: `inset 0 0 0 3px ${ACCENT}, inset 0 0 64px 12px color-mix(in srgb, ${ACCENT} 55%, transparent)`,
    animationName: { default: breathe, [REDUCED]: "none" },
    animationDuration: "1.6s",
    animationTimingFunction: "ease-in-out",
    animationIterationCount: "infinite",
    animationDirection: "alternate",
  },
  // At the foot of the window, centred; above the side panel's 40px bar on a narrow one.
  pill: {
    position: "fixed",
    insetInlineStart: "50%",
    bottom: { default: spacingVars["--spacing-4"], [NARROW]: `calc(40px + ${spacingVars["--spacing-2"]})` },
    transform: "translate(-50%, 0)",
    zIndex: 61,
    maxWidth: `calc(100vw - 2 * ${spacingVars["--spacing-4"]})`,
    paddingBlock: spacingVars["--spacing-2"],
    paddingInline: spacingVars["--spacing-4"],
    borderRadius: radiusVars["--radius-full"],
    borderWidth: "1px",
    borderStyle: "solid",
    borderColor: ACCENT,
    backgroundColor: colorVars["--color-background-surface"],
    boxShadow: `${shadowVars["--shadow-med"]}, 0 0 18px color-mix(in srgb, ${ACCENT} 40%, transparent)`,
    animationName: { default: appear, [REDUCED]: "none" },
    animationDuration: "0.25s",
    animationTimingFunction: "ease-out",
  },
  dot: { flexShrink: 0 },
});
