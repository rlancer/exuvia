import { useEffect, useMemo, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Code } from "@astryxdesign/core/Code";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { IconButton } from "@astryxdesign/core/IconButton";
import { Link } from "@astryxdesign/core/Link";
import { List, ListItem } from "@astryxdesign/core/List";
import { pixel, proportional, Table, type TableColumn } from "@astryxdesign/core/Table";
import { Text } from "@astryxdesign/core/Text";
import { Tooltip } from "@astryxdesign/core/Tooltip";
import { VStack } from "@astryxdesign/core/VStack";
import { api, type LiveRow, type ScheduleAuthorization, type ScheduleRow, type ScheduleState } from "./api";
import { useAccess } from "./Access";
import { IconClock, IconChevronLeft } from "./icons";
import { cronWords } from "./cron";
import { useMeasuredWidth } from "./narrowSection";
import { failed } from "./toast";
import { AppDialog } from "./ui/AppDialog";
import { StateDot } from "./ui/state";
import { useMe } from "./useMe";
import { ago, until } from "./util";

/** How many fires the Upcoming list shows, across every node. */
const UPCOMING = 12;

const PAUSE_REASONS: Record<string, string> = {
  revoked: "revoked",
  user_disabled: "user disabled",
  access_lost: "edit access lost",
  policy_violation: "output visibility policy",
};

/**
 * A fire time on the project's clock: "Mon 18:00" within the coming week,
 * "Dec 3 18:00" after it. A timezone the browser doesn't know falls back to
 * the browser's own.
 */
export function fireTime(ts: number, timeZone: string | null, now = Date.now() / 1000): string {
  const soon = ts - now < 6 * 86400;
  const opts: Intl.DateTimeFormatOptions = soon
    ? { weekday: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }
    : { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" };
  let fmt: Intl.DateTimeFormat;
  try {
    fmt = new Intl.DateTimeFormat("en-US", { ...opts, timeZone: timeZone ?? undefined });
  } catch {
    fmt = new Intl.DateTimeFormat("en-US", opts);
  }
  const parts = Object.fromEntries(fmt.formatToParts(ts * 1000).map((p) => [p.type, p.value]));
  const date = soon ? parts.weekday : `${parts.month} ${parts.day}`;
  return `${date} ${parts.hour}:${parts.minute}`;
}

/** Every node's next fires, merged and soonest first. */
export function upcoming(rows: ScheduleRow[], limit = UPCOMING): { at: number; node: string; cron: string }[] {
  return rows
    .flatMap((r) => r.upcoming.map((at) => ({ at, node: r.name, cron: r.cron })))
    .sort((a, b) => a.at - b.at || a.node.localeCompare(b.node))
    .slice(0, limit);
}

/** "every open", "at most every 5m": how often a live node re-runs. */
export function liveEvery(seconds: number): string {
  if (!seconds) return "every open";
  const unit = seconds % 3600 === 0 ? [3600, "h"] : seconds % 60 === 0 ? [60, "m"] : [1, "s"];
  return `when over ${seconds / (unit[0] as number)}${unit[1]} old`;
}

/**
 * Schedule mode: when the graph runs by itself. Every node with a cron,
 * soonest first, with its next fires, its last scheduled run and what a new
 * output from it cascades to; the next fires across the project; and the
 * live nodes, which run when a view opens rather than on a clock.
 */
export function Schedule(props: {
  /** Changes on every graph or run event: read the schedule again. */
  tick: unknown;
  onOpenNode: (name: string) => void;
  /** Back to the Settings page, which this one is part of. */
  onBack: () => void;
}) {
  const { canEdit } = useAccess();
  const me = useMe()?.user ?? null;
  const [sched, setSched] = useState<ScheduleState | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [authNode, setAuthNode] = useState<string | null>(null);
  // Relative times ("in 4m") move on without an event.
  const [, setNow] = useState(0);
  useEffect(() => {
    const t = window.setInterval(() => setNow((n) => n + 1), 30_000);
    return () => window.clearInterval(t);
  }, []);
  const reload = () => {
    api.schedule().then(
      (s) => (setSched(s), setErr(null)),
      (e: Error) => setErr(e.message),
    );
  };
  useEffect(() => {
    let on = true;
    api.schedule().then(
      (s) => on && (setSched(s), setErr(null)),
      (e: Error) => on && setErr(e.message),
    );
    return () => {
      on = false;
    };
  }, [props.tick]);

  const [measure, width] = useMeasuredWidth();
  const narrow = width !== null && width < 660;
  const tz = sched?.timezone ?? null;
  const clock = tz ? `${tz} time` : "this server's local time";
  const next = useMemo(() => upcoming(sched?.nodes ?? []), [sched]);
  const showAuth = Boolean(sched?.can_authorize || sched?.nodes.some((n) => n.authorization && n.authorization.status !== "none"));
  const canSignAuthorize = Boolean(canEdit && sched?.can_authorize && me?.uid);

  const open = (name: string) => (
    <Link onClick={() => props.onOpenNode(name)} tooltip="Open it on the graph">
      {name}
    </Link>
  );
  const stateOf = (state: string | null) => <StateDot state={state} />;

  /** A node's cron: in words where it has some, and as it is written. */
  const when = (r: ScheduleRow) => (
    <VStack gap={0.5}>
      {cronWords(r.cron) && <Text type={narrow ? "supporting" : "body"} color={narrow ? "secondary" : "primary"}>{cronWords(r.cron)}</Text>}
      <Text type="code" size="sm" color={cronWords(r.cron) ? "secondary" : undefined}>
        {r.cron}
      </Text>
      {r.source === "config" && (
        <Tooltip content="Set from the workbench or the API, in exuvia.json; it wins over the node's code">
          <Text type="supporting" color="secondary">
            from exuvia.json
          </Text>
        </Tooltip>
      )}
    </VStack>
  );

  const allColumns: TableColumn<ScheduleRow>[] = [
    {
      key: "name",
      header: "Node",
      width: proportional(1.4, { minWidth: narrow ? 110 : 140 }),
      renderCell: (r) => (
        <VStack gap={0.5}>
          <HStack gap={1.5} vAlign="center">
            {stateOf(r.state)}
            {open(r.name)}
          </HStack>
          {narrow && when(r)}
        </VStack>
      ),
    },
    {
      key: "cron",
      header: "Schedule",
      width: proportional(1.2, { minWidth: 130 }),
      renderCell: when,
    },
    {
      key: "next",
      header: "Next run",
      width: proportional(1.3, { minWidth: narrow ? 90 : 140 }),
      renderCell: (r) =>
        r.parse_error ? (
          <Text type="supporting" color="secondary">
            not while its code is broken
          </Text>
        ) : r.paused ? (
          <Text type="supporting" color="secondary">
            paused
          </Text>
        ) : r.next ? (
          <Tooltip content={`Then ${r.upcoming.slice(1).map((t) => fireTime(t, tz)).join(", ")} (${clock})`}>
            <VStack gap={0.5}>
              <Text hasTabularNumbers>{fireTime(r.next, tz)}</Text>
              <Text type="supporting" color="secondary">
                {until(r.next)}
              </Text>
            </VStack>
          </Tooltip>
        ) : null,
    },
    {
      key: "last",
      header: "Last scheduled run",
      width: proportional(1.3, { minWidth: 140 }),
      renderCell: (r) => <LastRun run={r.last} none="not yet" />,
    },
    ...(showAuth
      ? [
          {
            key: "authorization",
            header: "Run identity",
            width: proportional(1.6, { minWidth: 160 }),
            renderCell: (r: ScheduleRow) => {
              const a = r.authorization;
              const status = a?.status ?? "none";
              const actionLabel = status === "paused" ? "Reauthorize" : status === "active" ? "Manage" : "Authorize";
              return (
                <HStack gap={2} vAlign="center">
                  <VStack gap={0.5}>
                    {status === "active" && a?.authorized_by ? (
                      <HStack gap={1.5} vAlign="center">
                        <StateDot state="fresh" />
                        <Text size="sm">as {a.authorized_by.name}</Text>
                      </HStack>
                    ) : status === "paused" ? (
                      <Tooltip content={a?.message ?? "Delegated identity is paused"}>
                        <HStack gap={1.5} vAlign="center">
                          <StateDot state="failed" />
                          <Text size="sm">paused · {PAUSE_REASONS[a?.reason ?? ""] ?? a?.reason ?? "needs review"}</Text>
                        </HStack>
                      </Tooltip>
                    ) : (
                      <Text type="supporting" color="secondary">
                        none
                      </Text>
                    )}
                    {a?.visibility.shared && status === "active" && (
                      <Text type="supporting" color="secondary">
                        shared outputs
                      </Text>
                    )}
                  </VStack>
                  {canSignAuthorize && !r.parse_error && (
                    <Button size="sm" variant="ghost" label={actionLabel} onClick={() => setAuthNode(r.name)} />
                  )}
                </HStack>
              );
            },
          } satisfies TableColumn<ScheduleRow>,
        ]
      : []),
    {
      key: "cascades",
      header: "Then runs",
      width: proportional(1.5, { minWidth: 120 }),
      renderCell: (r) =>
        r.cascades.length ? (
          <Tooltip content={`A new output re-runs ${r.cascades.join(", ")}`}>
            <Text type="supporting" color="secondary" maxLines={2}>
              {r.cascades.join(", ")}
            </Text>
          </Tooltip>
        ) : (
          <Text type="supporting" color="secondary">
            —
          </Text>
        ),
    },
    ...(canEdit
      ? [
          {
            key: "paused",
            header: "",
            width: pixel(narrow ? 80 : 96),
            align: "end",
            renderCell: (r: ScheduleRow) => (
              <Button
                size="sm"
                variant="ghost"
                label={r.paused ? "Resume" : "Pause"}
                tooltip={r.paused ? `Run ${r.name} on its schedule again` : `Stop running ${r.name} on its schedule, until resumed`}
                clickAction={() => api.pause(r.name, !r.paused).then(() => undefined, failed("Couldn't change the schedule"))}
              />
            ),
          } satisfies TableColumn<ScheduleRow>,
        ]
      : []),
  ];

  // What a run sets off is on the graph too: it goes first where there is little room. Then the cron goes under the
  // node's name, and the last run is left to the node's dot and its Runs tab.
  const folded = narrow ? ["cron", "last", "cascades"] : width !== null && width < 840 ? ["cascades"] : [];
  const columns = allColumns.filter((c) => !folded.includes(c.key));

  const allLiveColumns: TableColumn<LiveRow>[] = [
    {
      key: "name",
      header: "Node",
      width: proportional(1.4, { minWidth: narrow ? 110 : 140 }),
      renderCell: (r) => (
        <VStack gap={0.5}>
          <HStack gap={1.5} vAlign="center">
            {stateOf(r.state)}
            {open(r.name)}
          </HStack>
          {narrow && (
            <Text type="supporting" color="secondary" maxLines={2}>
              {r.views.length ? `for ${r.views.join(", ")}` : "no view reads it yet"}
            </Text>
          )}
        </VStack>
      ),
    },
    {
      key: "views",
      header: "Re-runs when one opens",
      width: proportional(2, { minWidth: 160 }),
      renderCell: (r) => (
        <Text type="supporting" color="secondary" maxLines={2}>
          {r.views.length ? r.views.join(", ") : "no view reads it yet"}
        </Text>
      ),
    },
    {
      key: "live",
      header: "How often",
      width: proportional(1.2, { minWidth: 120 }),
      renderCell: (r) => (
        <Text type="supporting" color="secondary">
          {liveEvery(r.live)}
        </Text>
      ),
    },
    {
      key: "last",
      header: "Last refresh",
      width: proportional(1.3, { minWidth: 140 }),
      renderCell: (r) => <LastRun run={r.last} none="not yet" />,
    },
  ];

  const liveColumns = narrow ? allLiveColumns.filter((c) => !["views", "last"].includes(c.key)) : allLiveColumns;

  const nothing = sched && sched.nodes.length === 0 && sched.live.length === 0;

  return (
    <section {...stylex.props(styles.page)}>
      <div {...stylex.props(styles.head)}>
        <IconButton variant="ghost" size="sm" label="Back to the settings" tooltip="Back to the settings" icon={<IconChevronLeft />} onClick={props.onBack} />
        <IconClock />
        <Heading level={4} accessibilityLevel={2}>
          Schedule
        </Heading>
        <Text type="supporting" color="secondary" maxLines={1} xstyle={styles.hint}>
          When the graph runs by itself. Times are {clock}.
        </Text>
        <span {...stylex.props(styles.grow)} />
      </div>
      <div ref={measure} {...stylex.props(styles.body)}>
        {err && <Banner status="error" title={`Couldn't read the schedule: ${err}`} />}
        {sched?.scheduler === "external" && (
          <Banner
            status="info"
            title="An outside scheduler runs these"
            description="EXUVIA_SCHEDULER=external: the times below are when it is due to call /api/schedule/tick."
          />
        )}
        {sched?.output_policy === "private" && sched.restricted_outputs?.has_data && (
          <Banner
            status="warning"
            title="Project sharing is locked while private delegated results exist"
            description={
              `This project holds ${sched.restricted_outputs.runs} restricted run(s)` +
              (sched.restricted_outputs.state_nodes.length ? `, ${sched.restricted_outputs.state_nodes.length} node state(s)` : "") +
              (sched.restricted_outputs.posts ? `, and ${sched.restricted_outputs.posts} post(s)` : "") +
              " produced under EXUVIA_DELEGATED_OUTPUT_POLICY=private. Clear them before sharing the project with others."
            }
            endContent={
              canEdit ? (
                <Button
                  size="sm"
                  variant="secondary"
                  label="Clear restricted outputs"
                  clickAction={() =>
                    api
                      .clearDelegatedOutputs()
                      .then(reload, failed("Couldn't clear restricted delegated outputs"))
                  }
                />
              ) : undefined
            }
          />
        )}
        {nothing ? (
          <EmptyState
            icon={<IconClock size={32} />}
            title="Nothing runs by itself yet"
            description={
              'Give a node a cron to run it on a clock: schedule="0 18 * * 1-5" in @exuvia.node, or a "-- schedule:" line in SQL. ' +
              "A node marked live=True runs when a view that reads it opens."
            }
          />
        ) : (
          sched && (
            <>
              {sched.nodes.length > 0 && (
                <VStack gap={2}>
                  <Heading level={5} accessibilityLevel={3}>
                    On a schedule
                  </Heading>
                  <Table<ScheduleRow> data={sched.nodes} columns={columns} idKey="name" density="compact" />
                </VStack>
              )}
              {next.length > 0 && (
                <VStack gap={2}>
                  <Heading level={5} accessibilityLevel={3}>
                    Coming up
                  </Heading>
                  <div {...stylex.props(styles.timeline)}>
                    {next.map((f) => (
                      <HStack key={`${f.node}@${f.at}`} gap={3} vAlign="center" xstyle={styles.fire}>
                        <Text hasTabularNumbers xstyle={styles.when}>
                          {fireTime(f.at, tz)}
                        </Text>
                        <Text type="supporting" color="secondary" xstyle={styles.until}>
                          {until(f.at)}
                        </Text>
                        {open(f.node)}
                      </HStack>
                    ))}
                  </div>
                </VStack>
              )}
              {sched.live.length > 0 && (
                <VStack gap={2}>
                  <Heading level={5} accessibilityLevel={3}>
                    Live: when a view opens
                  </Heading>
                  <Table<LiveRow> data={sched.live} columns={liveColumns} idKey="name" density="compact" />
                </VStack>
              )}
            </>
          )
        )}
      </div>
      {authNode && (
        <ScheduleAuthDialog
          node={authNode}
          meName={me?.id ?? "yourself"}
          onChanged={reload}
          onClose={() => setAuthNode(null)}
        />
      )}
    </section>
  );
}

function ScheduleAuthDialog(props: { node: string; meName: string; onChanged: () => void; onClose: () => void }) {
  const [info, setInfo] = useState<ScheduleAuthorization | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let on = true;
    api.scheduleAuth(props.node).then(
      (a) => on && (setInfo(a), setErr(null)),
      (e: Error) => on && setErr(e.message),
    );
    return () => {
      on = false;
    };
  }, [props.node]);

  const act = async (call: () => Promise<ScheduleAuthorization>) => {
    setBusy(true);
    setErr(null);
    try {
      const next = await call();
      setInfo(next);
      props.onChanged();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const primaryLabel = info?.status === "paused" ? `Reauthorize as ${props.meName}` : `Authorize as ${props.meName}`;
  const blockedByPolicy = Boolean(
    info && info.visibility.policy === "private" && (info.visibility.enforceable === false || info.visibility.shared),
  );

  return (
    <AppDialog
      title={`Schedule identity · ${props.node}`}
      subtitle="Let this scheduled node run with your identity for connected external services."
      width={540}
      onClose={props.onClose}
      footer={
        <>
          {info?.status === "active" && (
            <Button
              variant="destructive"
              label="Revoke"
              isDisabled={busy}
              onClick={() => act(() => api.revokeScheduleAuth(props.node, false))}
            />
          )}
          {info?.status === "paused" && (
            <Button
              variant="ghost"
              label="Clear delegation"
              tooltip="Remove delegated identity and return this node to an ordinary schedule"
              isDisabled={busy}
              onClick={() => act(() => api.revokeScheduleAuth(props.node, true))}
            />
          )}
          <Button variant="ghost" label="Close" onClick={props.onClose} />
          {info && (
            <Button
              variant="primary"
              label={primaryLabel}
              isDisabled={busy || blockedByPolicy}
              isLoading={busy}
              onClick={() => act(() => api.authorizeSchedule(props.node, info.current_code_hash))}
            />
          )}
        </>
      }
    >
      <VStack gap={4}>
        {err && <Banner status="error" title={err} />}
        {info && (
          <>
            {info.status === "paused" && (
              <Banner
                status="warning"
                title={`Delegated identity paused (${PAUSE_REASONS[info.reason ?? ""] ?? info.reason ?? "needs review"})`}
                description={info.message ?? undefined}
              />
            )}
            {info.status === "active" && info.authorized_by && (
              <Banner
                status="success"
                title={`Authorized as ${info.authorized_by.name}`}
                description={
                  info.authorized_at
                    ? `Approved ${ago(info.authorized_at)}. Downstream nodes and project copies never inherit this approval.`
                    : undefined
                }
              />
            )}
            <Banner
              status="warning"
              title="Approval includes future edits"
              description="Any project editor can change this node’s code, dependencies, settings or environment. Scheduled runs will still use the approved account. Only authorize projects whose editors you trust."
            />
            {blockedByPolicy && info.visibility.policy_error ? (
              <Banner
                status="error"
                title="Private delegated output policy prevents approval"
                description={info.visibility.policy_error}
              />
            ) : info.visibility.warning ? (
              <Banner status="warning" title="Saved results are shared" description={info.visibility.warning} />
            ) : (
              <VStack gap={1}>
                <Heading level={5} accessibilityLevel={4}>
                  Who can see saved results
                </Heading>
                <Text type="supporting" color="secondary">
                  {info.visibility.summary}
                </Text>
                {info.visibility.policy === "private" && (
                  <Text type="supporting" color="secondary">
                    Enforced by EXUVIA_DELEGATED_OUTPUT_POLICY=private: wider sharing of this project is blocked while private delegated runs or results exist, until you clear them.
                  </Text>
                )}
              </VStack>
            )}
            {info.changed_files.length > 0 && (
              <VStack gap={1}>
                <Heading level={5} accessibilityLevel={4}>
                  Changed since last approval
                </Heading>
                <List density="compact" hasDividers>
                  {info.changed_files.map((f) => (
                    <ListItem key={f} label={<Code>{f}</Code>} />
                  ))}
                </List>
              </VStack>
            )}
            <VStack gap={1}>
              <Heading level={5} accessibilityLevel={4}>
                Files and environment tracked for changes
              </Heading>
              <Text type="supporting" color="secondary">
                Current hash <Code>{info.current_code_hash.slice(0, 12)}</Code>
              </Text>
              <List density="compact" hasDividers>
                {info.covered_files.map((f) => (
                  <ListItem key={f} label={<Code>{f}</Code>} />
                ))}
              </List>
            </VStack>
          </>
        )}
      </VStack>
    </AppDialog>
  );
}

function LastRun(props: { run: ScheduleRow["last"]; none: string }) {
  const r = props.run;
  if (!r)
    return (
      <Text type="supporting" color="secondary">
        {props.none}
      </Text>
    );
  const at = r.finished_at ?? r.started_at ?? r.queued_at;
  const line = (
    <HStack gap={1.5} vAlign="center">
      <StateDot state={r.status} />
      <Text type="supporting" color="secondary">
        {r.status}
        {r.authorized_by ? ` · as ${r.authorized_by}` : ""} · {ago(at)}
      </Text>
    </HStack>
  );
  return r.error ? <Tooltip content={r.error}>{line}</Tooltip> : line;
}

const styles = stylex.create({
  page: { display: "flex", flexDirection: "column", minWidth: 0, minHeight: 0, backgroundColor: colorVars["--color-background-surface"] },
  head: {
    display: "flex",
    alignItems: "center",
    gap: spacingVars["--spacing-2"],
    paddingBlock: spacingVars["--spacing-2"],
    paddingInline: spacingVars["--spacing-4"],
    color: colorVars["--color-text-secondary"],
    borderBottomWidth: "1px",
    borderBottomStyle: "solid",
    borderBottomColor: colorVars["--color-border"],
  },
  hint: { display: { default: "block", "@media (max-width: 1100px)": "none" } },
  grow: { flexGrow: 1 },
  body: {
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-6"],
    padding: spacingVars["--spacing-4"],
    overflowY: "auto",
    minHeight: 0,
    flexGrow: 1,
  },
  timeline: { display: "flex", flexDirection: "column", gap: spacingVars["--spacing-1"] },
  fire: { minWidth: 0 },
  when: { flexShrink: 0, minWidth: "96px" },
  until: { flexShrink: 0, minWidth: "64px" },
});
