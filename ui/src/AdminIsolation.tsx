import { useCallback, useEffect, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { AlertDialog } from "@astryxdesign/core/AlertDialog";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Link } from "@astryxdesign/core/Link";
import { List, ListItem } from "@astryxdesign/core/List";
import { Selector } from "@astryxdesign/core/Selector";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { isolationApi, type HubIsolation, type HubProject } from "./api";
import { statusText } from "./ui/state";
import { notifyError } from "./toast";

const DOCS = "https://exuvia.run/docs/isolation/";

const OTHERS: Record<HubIsolation["others"], string> = {
  executor: "Projects without a pool share the hub's executor (EXUVIA_EXECUTOR_URL).",
  nowhere: "Projects without a pool can't run nodes: the operator can set EXUVIA_EXECUTOR_URL for them.",
  server: "Every project's nodes run on this server, together.",
};

type Confirmation = { title: string; description: string; label: string; action: () => Promise<Pick<HubIsolation, "projects">> };

/**
 * The admin page's Isolation section: the worker pools the operator defined
 * (EXUVIA_EXECUTOR_POOLS), whether each can take runs now, and which project
 * must run in which (exuvia/isolation.py).
 */
export function IsolationPanel({ projects }: { projects: HubProject[] }) {
  const [data, setData] = useState<HubIsolation | null>(null);
  const [busy, setBusy] = useState(false);
  const [project, setProject] = useState<string | null>(null);
  const [pool, setPool] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<Confirmation | null>(null);
  const load = useCallback(() => {
    setBusy(true);
    isolationApi.get().then(setData, (e) => notifyError("Could not read the worker pools", e)).finally(() => setBusy(false));
  }, []);
  useEffect(() => load(), [load]);
  const apply = async (action: Confirmation["action"]) => {
    setBusy(true);
    try {
      const { projects: now } = await action();
      setData((d) => d && { ...d, projects: now });
      setProject(null);
    } catch (e) {
      notifyError("Could not change where the project runs", e);
    } finally {
      setBusy(false);
    }
  };

  if (!data) return busy ? <Text color="secondary">Asking each pool's worker…</Text> : <HStack><Button label="Try again" onClick={load} /></HStack>;
  const names = new Map(projects.map((p) => [p.id, p.name === p.id ? p.id : `${p.name} (${p.id})`]));
  const placed = Object.entries(data.projects);
  const count = (p: string) => placed.filter(([, x]) => x === p).length;
  const missing = [...new Set(placed.map(([, p]) => p).filter((p) => !data.pools.some((x) => x.name === p)))];
  return (
    <VStack gap={6}>
      {missing.length > 0 && (
        <Banner status="error" title={`This hub does not define ${missing.join(", ")}`}
          description="Projects that must run there don't run anywhere until the operator adds it to EXUVIA_EXECUTOR_POOLS." />
      )}
      <VStack gap={2}>
        <HStack hAlign="between" vAlign="center">
          <Heading level={2}>Worker pools</Heading>
          <Button size="sm" label="Refresh" isDisabled={busy} onClick={load} />
        </HStack>
        {data.pools.length ? (
          <List hasDividers>
            {data.pools.map((p) => (
              <ListItem key={p.name} label={p.name}
                description={
                  <Text type="supporting" color="secondary" xstyle={p.problem ? statusText.error : undefined}>
                    {p.problem ? `Can't take runs: ${p.problem}` : `${p.url} · ${count(p.name) || "no"} ${count(p.name) === 1 ? "project" : "projects"}`}
                  </Text>
                }
                endContent={p.problem ? undefined : <Text type="supporting">Ready</Text>} />
            ))}
          </List>
        ) : (
          <Text color="secondary">
            None yet. The operator starts a worker for each pool and names it in EXUVIA_EXECUTOR_POOLS:{" "}
            <Link href={DOCS} isExternalLink>
              how to set it up
            </Link>
            .
          </Text>
        )}
        <Text type="supporting" color="secondary">{OTHERS[data.others]}</Text>
      </VStack>
      {(data.pools.length > 0 || placed.length > 0) && (
        <VStack gap={2}>
          <Heading level={2}>Isolated projects</Heading>
          {data.pools.length > 0 && (
            <div {...stylex.props(styles.form)}>
              <div {...stylex.props(styles.pick)}>
                <Selector label="Project" hasSearch hasClear value={project} onChange={setProject}
                  options={projects.map((p) => ({ value: p.id, label: names.get(p.id) ?? p.id }))} />
              </div>
              <div {...stylex.props(styles.pick)}>
                <Selector label="Pool" hasClear value={pool} onChange={setPool} options={data.pools.map((p) => ({ value: p.name, label: p.name }))} />
              </div>
              <Button variant="primary" label="Isolate" isDisabled={busy || !project || !pool || data.projects[project] === pool}
                onClick={() => project && pool && setConfirm({
                  title: `Run ${names.get(project) ?? project} only in ${pool}?`,
                  description: "From its next run on, its nodes run in this pool or not at all. Projects in the same pool can read each other's files and secrets there.",
                  label: "Isolate",
                  action: () => isolationApi.require(project, pool),
                })} />
            </div>
          )}
          {placed.length ? (
            <List hasDividers>
              {placed.map(([id, p]) => (
                <ListItem key={id} label={names.get(id) ?? id} description={`Runs only in ${p}`}
                  endContent={<Button size="sm" label="Remove" isDisabled={busy} onClick={() => setConfirm({
                    title: `Stop isolating ${names.get(id) ?? id}?`,
                    description: data.others === "nowhere" ? "It can't run nodes until it has a pool again." : "Its nodes will run where every other project's do. What it left on the pool's workers stays there until they are recreated.",
                    label: "Remove",
                    action: () => isolationApi.release(id),
                  })} />} />
              ))}
            </List>
          ) : (
            <Text color="secondary">None yet.</Text>
          )}
        </VStack>
      )}
      {confirm && (
        <AlertDialog isOpen title={confirm.title} description={confirm.description} actionLabel={confirm.label}
          actionVariant={confirm.label === "Isolate" ? "primary" : "destructive"}
          onOpenChange={(open) => { if (!open) setConfirm(null); }}
          onAction={() => { setConfirm(null); void apply(confirm.action); }} />
      )}
    </VStack>
  );
}

const styles = stylex.create({
  form: { display: "flex", flexWrap: "wrap", alignItems: "flex-end", gap: spacingVars["--spacing-2"] },
  pick: { flexBasis: 220, flexGrow: 1 },
});
