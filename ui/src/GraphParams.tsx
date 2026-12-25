import { useState } from "react";
import type { ISODateString } from "@astryxdesign/core/Calendar";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { DateInput } from "@astryxdesign/core/DateInput";
import { HStack } from "@astryxdesign/core/HStack";
import { Popover } from "@astryxdesign/core/Popover";
import { ProgressBar } from "@astryxdesign/core/ProgressBar";
import { Selector } from "@astryxdesign/core/Selector";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Switch } from "@astryxdesign/core/Switch";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";
import { api, type Backfill, type GraphNode, type ProjectParam } from "./api";
import { declined } from "./runGate";
import { ParamBar } from "./views/params";
import type { Params, ParamsState } from "./views/protocol";
import { IconSliders } from "./icons";
import { failed } from "./toast";
import { AppDialog } from "./ui/AppDialog";

/**
 * Parameters, in the project's bar: the run parameters the graph is shown
 * and run at (the canvas's states, Run stale, a node's Run and its data
 * follow them, see `setGraphParams` in api.ts), and, for an editor, a replay
 * of the graph over a range of one parameter's values (`POST /api/backfill`)
 * with its progress and a way to stop it. Only in a project that declares
 * parameters.
 */
export function GraphParams(props: {
  specs: ProjectParam[];
  overrides: Params;
  onChange: (patch: Params) => Promise<ParamsState>;
  canEdit: boolean;
  nodes: GraphNode[];
  backfill: Backfill | null;
  isIconOnly: boolean;
}) {
  const { specs, overrides, backfill } = props;
  const [replaying, setReplaying] = useState(false);
  const custom = Object.keys(overrides);
  const running = backfill?.state === "running";
  // The button says what is not the default; nothing to say, it says what it is.
  const label = custom.length ? custom.map((k) => `${k} ${String(overrides[k])}`).join(" · ") : "Parameters";
  return (
    <>
      <Popover
        label="Run parameters"
        width={360}
        alignment="end"
        content={
          <VStack gap={3}>
            <VStack gap={1}>
              <Text weight="medium">Run parameters</Text>
              <Text type="supporting" color="secondary">
                The graph is shown and run at these values: its states, Run stale, a node's Run and its data.
              </Text>
            </VStack>
            <ParamBar isStacked specs={specs} overrides={overrides} onChange={props.onChange} />
            {backfill && <BackfillProgress backfill={backfill} canEdit={props.canEdit} />}
            {props.canEdit && (
              <HStack>
                <Button
                  size="sm"
                  label="Replay…"
                  tooltip="Run the graph once for each value in a range: a backfill"
                  isDisabled={running}
                  onClick={() => setReplaying(true)}
                />
              </HStack>
            )}
          </VStack>
        }
      >
        <Button
          variant="secondary"
          label={label}
          icon={<IconSliders />}
          isIconOnly={props.isIconOnly}
          tooltip={custom.length ? `Shown and run at ${label}` : "The run parameters the graph is shown and run at"}
          endContent={running ? <Spinner size="sm" aria-label="Replaying" /> : undefined}
        />
      </Popover>
      {replaying && <ReplayDialog specs={specs} nodes={props.nodes} onClose={() => setReplaying(false)} />}
    </>
  );
}

/** A replay under way or just ended: how far, which values failed, and Stop. */
function BackfillProgress({ backfill: b, canEdit }: { backfill: Backfill; canEdit: boolean }) {
  const total = b.values.length;
  const running = b.state === "running";
  const ended = { done: "Replayed", cancelled: "Stopped", failed: "Failed", running: "Replaying" }[b.state];
  return (
    <VStack gap={1.5}>
      <HStack gap={2} vAlign="center">
        <Text type="supporting" weight="medium">
          {ended} {b.param}
        </Text>
        <Text type="supporting" color="secondary" hasTabularNumbers>
          {b.done} of {total}
          {running && b.current != null ? ` · now ${String(b.current)}` : ""}
        </Text>
        {running && canEdit && (
          <Button size="sm" variant="ghost" label="Stop" tooltip="Stop after the value it is on" onClick={() => api.cancelBackfill().catch(failed("Couldn't stop the replay"))} />
        )}
      </HStack>
      <ProgressBar label={`Replay of ${b.param}`} isLabelHidden value={b.done} max={Math.max(total, 1)} variant={b.failed.length || b.state === "failed" ? "error" : "accent"} />
      {b.failed.length > 0 && (
        <Text type="supporting" color="secondary">
          A run failed for {b.failed.map(String).join(", ")}
        </Text>
      )}
      {b.error && (
        <Text type="supporting" color="secondary">
          {b.error}
        </Text>
      )}
    </VStack>
  );
}

// The day here, not in UTC: in the evening west of Greenwich, UTC's date is already tomorrow's.
const daysAgo = (n: number) => {
  const d = new Date();
  d.setDate(d.getDate() - n);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};
const today = () => daysAgo(0);

/**
 * Replay the graph over one parameter's values: a date range (weekdays only
 * unless asked) or a list. Each value runs what is not fresh for it yet,
 * everything with "Run what is fresh too"; one node limits it to that node
 * and what it needs.
 */
function ReplayDialog(props: { specs: ProjectParam[]; nodes: GraphNode[]; onClose: () => void }) {
  const first = props.specs.find((p) => p.type === "date") ?? props.specs[0];
  const [param, setParam] = useState(first.name);
  const spec = props.specs.find((p) => p.name === param) ?? first;
  const isDate = spec.type === "date";
  const [start, setStart] = useState(daysAgo(14));
  const [end, setEnd] = useState(today());
  const [weekdays, setWeekdays] = useState(true);
  const [list, setList] = useState("");
  const [target, setTarget] = useState("");
  const [force, setForce] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const runnable = props.nodes;

  const submit = async () => {
    setBusy(true);
    setErr(null);
    try {
      const values = list
        .split(",")
        .map((v) => v.trim())
        .filter(Boolean);
      await api.backfill({
        param,
        ...(isDate ? { start, end, weekdays } : { values }),
        targets: target ? [target] : null,
        force,
      });
      props.onClose();
    } catch (e) {
      if (!declined(e)) setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <AppDialog
      title="Replay"
      subtitle="Run the graph once for each value, one after another"
      onClose={props.onClose}
      onSubmit={submit}
      footer={(formId) => (
        <>
          <Button variant="ghost" label="Cancel" onClick={props.onClose} />
          <Button variant="primary" type="submit" form={formId} label="Replay" isLoading={busy} isDisabled={isDate ? !start || !end : !list.trim()} />
        </>
      )}
    >
      <VStack gap={4}>
        {err && <Banner status="error" title="Couldn't start the replay" description={err} />}
        {props.specs.length > 1 && (
          <Selector label="Parameter" value={param} onChange={(v) => v && setParam(v)} options={props.specs.map((p) => ({ value: p.name, label: p.name, description: p.description || undefined }))} />
        )}
        {isDate ? (
          <>
            <HStack gap={3}>
              <DateInput label="From" format="system_date" value={start as ISODateString} onChange={(d) => setStart(d ?? "")} />
              <DateInput label="To" format="system_date" value={end as ISODateString} onChange={(d) => setEnd(d ?? "")} />
            </HStack>
            <Switch label="Weekdays only" description="Monday to Friday, as markets keep" value={weekdays} onChange={setWeekdays} />
          </>
        ) : (
          <TextInput label={`Values of ${param}`} description="Separated by commas" value={list} onChange={setList} />
        )}
        <Selector
          label="Nodes"
          value={target}
          onChange={(v) => setTarget(v ?? "")}
          options={[{ value: "", label: "Every node" }, ...runnable.map((n) => ({ value: n.name, label: n.name, description: "and what it needs" }))]}
        />
        <Switch label="Run what is fresh too" description="Otherwise each value runs only what it has no fresh output for" value={force} onChange={setForce} />
      </VStack>
    </AppDialog>
  );
}
