import { useEffect, useState } from "react";
import { AlertDialog } from "@astryxdesign/core/AlertDialog";
import { Button } from "@astryxdesign/core/Button";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { List, ListItem } from "@astryxdesign/core/List";
import { NumberInput } from "@astryxdesign/core/NumberInput";
import { Selector } from "@astryxdesign/core/Selector";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";
import {
  resourceApi, type AdminResource, type HubProject, type InheritedVar, type ProjectResource, type ResourceKind,
} from "./api";
import { statusText } from "./ui/state";
import { notifyError } from "./toast";
import { AppDialog } from "./ui/AppDialog";
import { ValueInput } from "./ui/ValueInput";

type Sort = "secret" | "database";

const labels = { secret: "Secret", postgres: "PostgreSQL", oracle: "Oracle", clickhouse: "ClickHouse" };

/** What each kind's one-line login looks like. */
const urls: Partial<Record<ResourceKind, string>> = {
  postgres: "postgresql://user:password@host/database",
  clickhouse: "https://user:password@host:8443/database",
};

/** What a new database starts with, for its admin to change: enough for a team's dashboards, few enough for any server. */
const NEW_LIMIT = 8;

/** How many queries a database runs at once, over all projects; empty for any number. */
function LimitInput({ value, onChange, isDisabled }: {
  value: number | null;
  onChange: (value: number | null) => void;
  isDisabled?: boolean;
}) {
  return (
    <NumberInput label="Queries at once" value={value} isIntegerOnly min={1} max={1000} hasClear placeholder="No limit"
      isDisabled={isDisabled} isWheelEnabled={false}
      description="Across all projects. More wait their turn."
      onChange={onChange} />
  );
}

function useResources<T>(load: () => Promise<T[]>) {
  const [items, setItems] = useState<T[] | null>(null);
  const [busy, setBusy] = useState(false);
  async function update(action: () => Promise<T[]>, done?: () => void) {
    setBusy(true);
    try {
      setItems(await action());
      done?.();
    } catch (e) {
      notifyError("Could not update hub resources", e);
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => { void update(load); }, [load]);
  return { items, busy, update };
}

export function ProjectResources({ inherited }: { inherited: InheritedVar[] }) {
  const { items, busy, update } = useResources<ProjectResource>(resourceApi.project);
  if (!items?.length) return null;
  function usage(r: ProjectResource) {
    if (r.status === "pending") return "Waiting for a hub admin";
    if (!r.status) return labels[r.kind];
    if (r.kind !== "secret") return labels[r.kind] + " · Start a SQL node with -- connection: " + r.name;
    const variable = inherited.find((v) => v.source === "hub" && v.restricted && !v.integration && v.name === r.name);
    if (variable?.overridden) return "Overridden by the project or its group";
    if (variable && !variable.readable) return "Ask a hub admin to re-enter this secret";
    return 'Available as os.environ["' + r.name + '"]';
  }
  return (
    <VStack gap={2}>
      <Heading level={3}>Hub secrets and databases</Heading>
      <Text color="secondary" type="supporting">
        Access applies to this whole project. The hub runs database queries and keeps the credentials.
      </Text>
      <List hasDividers>
        {items.map((r) => (
          <ListItem key={r.id} label={r.name} description={<Text type="supporting">{usage(r)}</Text>}
            endContent={r.status === "granted" ? <Text type="supporting">Granted</Text> :
              <Button size="sm" label={r.status ? "Withdraw" : "Request access"} isDisabled={busy}
                onClick={() => update(() => resourceApi.request(r.id, r.status === "pending"))} />} />
        ))}
      </List>
    </VStack>
  );
}

function ResourceForm({ sort, resource, busy, save, close }: {
  sort: Sort;
  resource?: AdminResource;
  busy: boolean;
  save: (action: () => Promise<AdminResource[]>) => void;
  close: () => void;
}) {
  const [kind, setKind] = useState<ResourceKind>(resource?.kind ?? (sort === "secret" ? "secret" : "postgres"));
  const [name, setName] = useState(resource?.name ?? "");
  const [value, setValue] = useState("");
  const [user, setUser] = useState("");
  const [password, setPassword] = useState("");
  const [files, setFiles] = useState<string[]>([]);
  const [file, setFile] = useState(resource?.file ?? "");
  const [limit, setLimit] = useState<number | null>(NEW_LIMIT);
  useEffect(() => { resourceApi.files().then(setFiles, () => {}); }, []);
  const oracle = kind === "oracle";
  const sources = [...new Set([...files, ...(resource?.file ? [resource.file] : [])])];
  const fromFile = kind !== "secret" && !!file;
  return (
    <AppDialog title={resource ? "Replace " + name : "New " + sort}
      subtitle={resource ? "All existing grants use the new one from the next run." : `Project editors see ${sort === "secret" ? "its name" : "its name and type"}, and can ask for access.`}
      purpose="form" width={480} onClose={close}
      footer={<HStack gap={2}>
        <Button label="Cancel" onClick={close} />
        <Button variant="primary" label={resource ? "Replace" : "Create"} isDisabled={busy || !name.trim() || (!fromFile && (!value.trim() || (oracle && (!user.trim() || !password))))}
          onClick={() => save(() => resourceApi.save(resource?.id, {
            name: name.trim(), kind,
            ...(fromFile ? { value: "", user: "", password: "", file } : { value, user, password, file: "" }),
            ...(!resource && kind !== "secret" && { max_queries: limit }),
          }))} />
      </HStack>}>
      <VStack gap={4}>
        {!resource && <>
          {sort === "database" && <Selector label="Type" value={kind}
            options={(["postgres", "oracle", "clickhouse"] as const).map((value) => ({ value, label: labels[value] }))}
            onChange={(v) => {
              if (v && v !== kind) {
                setKind(v as ResourceKind);
                setValue(""); setUser(""); setPassword(""); setFile("");
              }
            }} />}
          <TextInput label="Name" value={name} onChange={setName} placeholder={kind === "secret" ? "SERVICE_TOKEN" : "warehouse"} />
        </>}
        {kind !== "secret" && <Text color="secondary">Use a read-only account. Editors can query everything it can read.</Text>}
        {kind !== "secret" && sources.length > 0 && <Selector label="Login" value={file}
          description={fromFile ? "The hub reads the file the operator mounted at each run, so a new login is used from the next one on." : undefined}
          options={[{ value: "", label: "Enter it here" }, ...sources.map((f) => ({ value: f, label: "Credential file " + f }))]}
          onChange={(v) => { setFile(v ?? ""); setValue(""); setUser(""); setPassword(""); }} />}
        {fromFile ? null : oracle ? <>
          <TextInput label="Oracle data source" value={value} onChange={setValue} placeholder="host:1521/service" />
          <TextInput label="User" value={user} onChange={setUser} />
          <TextInput label="Password" type="password" value={password} onChange={setPassword} />
        </> : kind === "secret" ? <ValueInput label="Secret value" value={value} onChange={setValue}
          description="Never shown again once saved. Several lines, such as a PEM key, are kept as they are." />
        : <TextInput label={labels[kind] + " URL"} type="password" value={value} onChange={setValue}
          placeholder={urls[kind]} />}
        {!resource && kind !== "secret" && <LimitInput value={limit} onChange={setLimit} />}
      </VStack>
    </AppDialog>
  );
}

function grantedTo(r: AdminResource) {
  const n = r.access.filter((a) => a.status === "granted").length;
  return n ? `granted to ${n} ${n === 1 ? "project" : "projects"}` : "not granted to any project";
}

/** A database's limit in the list, with what it is doing now. */
function queries(r: AdminResource) {
  if (r.kind === "secret") return null;
  if (r.max_queries === null) return "no limit on queries";
  const now = [r.running && `${r.running} running`, r.waiting && `${r.waiting} waiting`].filter(Boolean).join(", ");
  return `${r.max_queries} ${r.max_queries === 1 ? "query" : "queries"} at once${now && ` (${now})`}`;
}

type Confirmation = { title: string; description: string; label: string; action: () => Promise<AdminResource[]> };

/** The databases the hub queries for the projects an admin approved. */
export function AdminDatabases({ projects }: { projects: HubProject[] }) {
  return <AdminResources sort="database" projects={projects} />;
}

/** The secrets the projects an admin approved read. */
export function AdminSecrets({ projects }: { projects: HubProject[] }) {
  return <AdminResources sort="secret" projects={projects} />;
}

function AdminResources({ sort, projects }: { sort: Sort; projects: HubProject[] }) {
  const { items: all, busy, update } = useResources<AdminResource>(resourceApi.admin);
  const [editing, setEditing] = useState<AdminResource | "new" | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [project, setProject] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<Confirmation | null>(null);
  const items = all?.filter((r) => (r.kind === "secret") === (sort === "secret"));
  const active = items?.find((r) => r.id === selected);
  const projectLabel = (p: HubProject) => p.name === p.id ? p.id : p.name + " (" + p.id + ")";
  const pending = items?.flatMap((r) => r.access.filter((a) => a.status === "pending").map((a) => ({ r, ...a }))) ?? [];
  const grant = (r: AdminResource, pid: string) => setConfirm({
    title: "Grant " + r.name + " to " + pid + "?",
    description: r.kind === "secret" ? "Anyone who can edit this project can read the secret in node code." :
      "Anyone who can edit this project can query everything the database account can read.",
    label: "Grant access", action: () => resourceApi.access(r.id, pid, "grant"),
  });
  return (
    <VStack gap={4}>
      <HStack gap={2} wrap="wrap">
        <Button label={"New " + sort} variant="primary" onClick={() => setEditing("new")} />
        <Button label="Refresh" isDisabled={busy} onClick={() => update(resourceApi.admin)} />
      </HStack>
      {pending.length > 0 && <VStack gap={2}>
        <Heading level={2}>Access requests</Heading>
        <List hasDividers>
          {pending.map(({ r, project: pid }) => (
            <ListItem key={r.id + pid} label={pid} description={sort === "secret" ? r.name : r.name + " · " + labels[r.kind]}
              endContent={<HStack gap={1} wrap="wrap">
                <Button size="sm" label="Approve" isDisabled={busy} onClick={() => grant(r, pid)} />
                <Button size="sm" variant="ghost" label="Dismiss" isDisabled={busy}
                  onClick={() => update(() => resourceApi.access(r.id, pid, "dismiss"))} />
              </HStack>} />
          ))}
        </List>
      </VStack>}
      {items?.length === 0 && <Text color="secondary">{sort === "secret"
        ? "No secrets yet. For a key every project may use, set a hub variable instead."
        : "No databases yet. Add one, then approve the projects that may query it."}</Text>}
      {!!items?.length && <List hasDividers>
        {items.map((r) => (
          <ListItem key={r.id} label={r.name} description={<VStack>
              <Text type="supporting" color="secondary">
                {[r.kind !== "secret" && labels[r.kind], r.file && "credential file " + r.file, queries(r), grantedTo(r)].filter(Boolean).join(" · ")}
              </Text>
              {r.problem && <Text type="supporting" xstyle={statusText.error}>{r.problem}</Text>}
            </VStack>}
            endContent={<Button label="Manage" size="sm" onClick={() => { setSelected(r.id); setProject(null); }} />} />
        ))}
      </List>}
      {active && !editing && <AppDialog title={active.name} subtitle={active.file ? labels[active.kind] + " · credential file " + active.file : labels[active.kind]} width={520} onClose={() => setSelected(null)}
        footer={<Button label="Done" onClick={() => setSelected(null)} />}>
        <VStack gap={4}>
          {active.problem && <Text xstyle={statusText.error}>{active.problem} Its runs fail until the operator fixes the file.</Text>}
          <Selector label="Project" hasSearch hasClear value={project} onChange={setProject}
            options={projects.filter((p) => !active.access.some((a) => a.project === p.id && a.status === "granted"))
              .map((p) => ({ value: p.id, label: projectLabel(p) }))} />
          <HStack><Button variant="primary" label="Grant access" isDisabled={!project || busy} onClick={() => project && grant(active, project)} /></HStack>
          <List hasDividers>
            {active.access.filter((a) => a.status === "granted").map(({ project: pid }) => (
              <ListItem key={pid} label={pid} endContent={<Button label="Revoke" size="sm" variant="destructive" isDisabled={busy}
                onClick={() => setConfirm({ title: "Revoke access for " + pid + "?", description: "Existing outputs and runs in progress are kept.",
                  label: "Revoke", action: () => resourceApi.access(active.id, pid, "revoke") })} />} />
            ))}
          </List>
          {active.kind !== "secret" && <LimitInput value={active.max_queries} isDisabled={busy}
            onChange={(v) => { if (v !== active.max_queries) void update(() => resourceApi.limit(active.id, v)); }} />}
          <HStack gap={2} wrap="wrap">
            <Button label={active.file ? "Change login" : "Replace value"} onClick={() => setEditing(active)} />
            <Button label="Delete" variant="destructive" onClick={() => setConfirm({
              title: "Delete " + active.name + "?", description: active.file ? "This removes all grants and pending requests. The credential file stays." : "This removes the saved value, all grants and pending requests.",
              label: "Delete", action: () => resourceApi.remove(active.id),
            })} />
          </HStack>
        </VStack>
      </AppDialog>}
      {editing && <ResourceForm sort={sort} resource={editing === "new" ? undefined : editing} busy={busy}
        save={(action) => update(action, () => setEditing(null))} close={() => setEditing(null)} />}
      {confirm && <AlertDialog isOpen title={confirm.title} description={confirm.description} actionLabel={confirm.label}
        actionVariant={confirm.label === "Grant access" ? "primary" : "destructive"}
        onOpenChange={(open) => { if (!open) setConfirm(null); }}
        onAction={() => { setConfirm(null); void update(confirm.action, () => setProject(null)); }} />}
    </VStack>
  );
}
