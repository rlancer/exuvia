import { useCallback, useEffect, useRef, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { AlertDialog } from "@astryxdesign/core/AlertDialog";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Center } from "@astryxdesign/core/Center";
import { Code } from "@astryxdesign/core/Code";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Link } from "@astryxdesign/core/Link";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Switch } from "@astryxdesign/core/Switch";
import { pixel, proportional, Table, type TableColumn } from "@astryxdesign/core/Table";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Tooltip } from "@astryxdesign/core/Tooltip";
import { VStack } from "@astryxdesign/core/VStack";
import { dueIn, projectState } from "./AdminBackup";
import { mirrorApi, type MirrorProject, type MirrorStatus } from "./api";
import { workbenchUrl } from "./hubUrls";
import { IconDownload } from "./icons";
import { useNarrowSection } from "./narrowSection";
import { notifyError } from "./toast";
import { AppDialog } from "./ui/AppDialog";
import { StateDot } from "./ui/state";
import { ago } from "./util";

/** One line on where a person's mirror stands. */
export function mirrorLine(st: MirrorStatus, now: number): string {
  if (!st.enabled) return st.remote || st.managed ? "Switched off." : "Not set up yet.";
  if (st.running) return "Pushing now…";
  const last = st.last_ok_at ? `Last pushed ${ago(st.last_ok_at)}.` : "Not pushed yet.";
  if (st.pending && st.due_at !== null) return `${last} Changes since then are pushed ${dueIn(st.due_at, now)}.`;
  return st.last_ok_at ? `${last} Every saved change is in it.` : last;
}

/** The projects in the order a person reads them: theirs, then the ones they can edit, then the ones they no longer can. */
export function mirrorOrder(projects: MirrorProject[]): MirrorProject[] {
  const rank = (p: MirrorProject) => (!p.allowed ? 2 : p.owned ? 0 : 1);
  return [...projects].sort((a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name));
}

/**
 * "Mirror my code" (exuvia/mirrors.py), from the account menu: the signed-in person's own repository, branch and token,
 * and which of the projects they can edit are pushed to it, each in a folder of its own. The hub's own backup of every
 * project is the admin's (Admin → Backup to git); this one is the person's choice of where their projects go.
 */
export function MirrorDialog(props: { onClose: () => void }) {
  return (
    <AppDialog
      title="Mirror my code"
      subtitle="Your projects' saved code, pushed to a git repository of your own."
      width={760}
      onClose={props.onClose}
      footer={<Button label="Close" onClick={props.onClose} />}
    >
      <MirrorPanel />
    </AppDialog>
  );
}

function MirrorPanel() {
  const [st, setSt] = useState<MirrorStatus | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [remote, setRemote] = useState("");
  const [branch, setBranch] = useState("");
  const [token, setToken] = useState("");
  const [saving, setSaving] = useState(false);
  const [running, setRunning] = useState(false);
  const [disconnecting, setDisconnecting] = useState(false);
  const narrow = useNarrowSection();
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);

  const show = useCallback((s: MirrorStatus) => {
    if (!live.current) return;
    setSt(s);
    setRemote(s.remote ?? "");
    setBranch(s.branch);
    setErr(null);
  }, []);
  const load = useCallback(() => {
    mirrorApi.status().then(show, (e: Error) => live.current && setErr(e.message));
  }, [show]);
  useEffect(() => load(), [load]);
  // While a push is due soon or running, its outcome shows without a reload.
  useEffect(() => {
    if (!st?.enabled || !(st.running || st.pending)) return;
    const t = setInterval(load, 15_000);
    return () => clearInterval(t);
  }, [st?.enabled, st?.running, st?.pending, load]);

  const save = async (change: Parameters<typeof mirrorApi.configure>[0]) => {
    setSaving(true);
    try {
      show(await mirrorApi.configure(change));
      setToken("");
    } catch (e) {
      notifyError("Couldn't save your mirror", e);
    } finally {
      setSaving(false);
    }
  };
  const runNow = async () => {
    setRunning(true);
    try {
      const out = await mirrorApi.run();
      if (!out.ok) notifyError("The push failed", new Error(out.error ?? "see each project below"));
    } catch (e) {
      notifyError("Couldn't push", e);
    } finally {
      setRunning(false);
      load();
    }
  };
  const setProject = async (p: MirrorProject, included: boolean) => {
    try {
      show(await mirrorApi.project(p.id, { included }));
    } catch (e) {
      notifyError(`Couldn't change ${p.name}`, e);
    }
  };

  if (err && !st)
    return <Banner role="alert" status="error" title="Couldn't load your mirror" description={err} endContent={<Button size="sm" label="Try again" onClick={load} />} />;
  if (!st)
    return (
      <Center padding={6}>
        <Spinner label="Loading…" />
      </Center>
    );

  const hasToken = st.token === "saved" || token !== "";
  const ready = st.managed || (!!remote && hasToken);
  const edited = !st.managed && (remote !== (st.remote ?? "") || branch !== st.branch || token !== "");
  const columns: TableColumn<MirrorProject>[] = [
    {
      key: "name",
      header: "Project",
      width: proportional(1.2, { minWidth: 160 }),
      renderCell: (p) => (
        <VStack gap={0}>
          <Link href={workbenchUrl(p.id)} maxLines={1}>
            {p.name}
          </Link>
          <Text type="code" color="secondary" maxLines={1}>
            {p.folder}/{p.owned ? "" : p.allowed ? " · you can edit it" : " · no longer yours to edit"}
          </Text>
        </VStack>
      ),
    },
    {
      key: "ok",
      header: "Last push",
      width: proportional(1.4, { minWidth: 180 }),
      renderCell: (p) =>
        !p.included ? (
          <Text type="supporting" color="secondary">
            Left out
          </Text>
        ) : !p.allowed ? (
          <Text type="supporting" color="secondary">
            Skipped: you can't edit it now
          </Text>
        ) : p.ok === null ? (
          <Text type="supporting" color="secondary">
            Not yet
          </Text>
        ) : (
          <HStack gap={2} vAlign="center">
            <StateDot state={projectState(p)} label={p.ok ? "Pushed" : "Failed"} />
            <Tooltip content={p.error ?? (p.attempted_at ? new Date(p.attempted_at * 1000).toLocaleString() : "")}>
              <Text type="supporting" color="secondary" maxLines={1}>
                {p.ok ? (p.attempted_at ? ago(p.attempted_at) : "Pushed") : (p.error ?? "Failed")}
              </Text>
            </Tooltip>
          </HStack>
        ),
    },
    {
      key: "included",
      header: narrow ? "" : "Mirrored",
      width: pixel(narrow ? 64 : 112),
      align: "end",
      renderCell: (p) => (
        <Switch
          label={`Mirror ${p.name}`}
          isLabelHidden
          value={p.included}
          isDisabled={!st.can_edit || (!p.allowed && !p.included)}
          onChange={(on: boolean) => void setProject(p, on)}
        />
      ),
    },
  ];

  return (
    <VStack gap={8}>
      {!st.git && <Banner status="warning" title="git isn't installed on the hub's machine" description="Ask the hub's admin to install it: mirrors need it." />}
      {!st.can_edit && <Banner status="info" title="Signed in with an agent token" description="You can see your mirror and push it now; change it signed in." />}
      {st.attention && (
        <Banner
          role="alert"
          status="error"
          title={`The last ${st.failures} pushes failed`}
          description={`${st.last_error ?? "See each project below."} The hub keeps trying, less often.`}
        />
      )}
      <VStack gap={3}>
        <Heading level={2}>Where</Heading>
        <Text color="secondary">
          One commit per save, each project in a folder of its own on one branch. The hub pushes a while after code changes, and one last
          time before a project is deleted.
        </Text>
        {st.managed ? (
          <VStack gap={2}>
            <Text>This hub's host keeps the repository and its credential: your code goes to the branch {st.branch}.</Text>
            {st.manage_url && (
              <HStack>
                <Link href={st.manage_url} isExternalLink>
                  Choose the repository on the host's page
                </Link>
              </HStack>
            )}
          </VStack>
        ) : (
          <VStack gap={4}>
            <TextInput
              label="Repository"
              type="url"
              placeholder="https://github.com/you/workflows.git"
              description="An https:// URL. Make it private: code can hold names, numbers and queries from your data."
              value={remote}
              onChange={setRemote}
              isDisabled={!st.can_edit}
            />
            <TextInput
              label="Token"
              type="password"
              placeholder={st.token === "saved" ? "Saved: type a new one to replace it" : ""}
              description="One that can push to that repository only: a GitHub fine-grained token with Contents: read and write on it, or a GitLab project token. Only the hub sees it."
              value={token}
              onChange={setToken}
              autoComplete="off"
              isDisabled={!st.can_edit}
            />
            <TextInput label="Branch" value={branch} onChange={setBranch} isDisabled={!st.can_edit} width={240} />
            {st.can_edit && (
              <HStack gap={2}>
                <Button
                  variant="primary"
                  label={saving ? "Saving…" : st.enabled || !ready ? "Save" : "Save and push"}
                  isDisabled={saving || (!edited && (st.enabled || !ready))}
                  onClick={() => void save({ remote, branch, ...(token ? { token } : {}), ...(st.enabled || !ready ? {} : { enabled: true }) })}
                />
                {st.token === "saved" && <Button variant="secondary" label="Remove the token" isDisabled={saving} onClick={() => void save({ token: "" })} />}
                {(st.remote || st.token === "saved") && <Button variant="destructive" label="Disconnect" onClick={() => setDisconnecting(true)} />}
              </HStack>
            )}
          </VStack>
        )}
      </VStack>
      <VStack gap={3}>
        <HStack gap={4} vAlign="center">
          <Heading level={2} xstyle={styles.grow}>
            Projects
          </Heading>
          {(st.managed || (st.remote && st.token === "saved")) && (
            <Switch label="Mirror automatically" value={st.enabled} isDisabled={!st.can_edit || saving} onChange={(on: boolean) => void save({ enabled: on })} />
          )}
          {st.enabled && <Button variant="secondary" size="sm" label={running || st.running ? "Pushing…" : "Push now"} isDisabled={running || st.running} onClick={() => void runNow()} />}
        </HStack>
        <Text color="secondary">{mirrorLine(st, Date.now() / 1000)}</Text>
        <Text type="supporting" color="secondary">
          Projects you own are in it from the start; add any other you can edit.
        </Text>
        {st.projects.length === 0 ? (
          <Text color="secondary">No projects you can edit yet.</Text>
        ) : (
          <Table<MirrorProject> data={mirrorOrder(st.projects)} columns={columns} idKey="id" density="compact" textOverflow="truncate" xstyle={styles.table} />
        )}
      </VStack>
      <VStack gap={3}>
        <Heading level={2}>Download</Heading>
        <Text color="secondary">
          The history of every project you can edit as one file, in the same folders, whether or not a repository is set up. Open it with
          git: <Code>git clone -b {st.branch} exuvia-code.bundle</Code>.
        </Text>
        <HStack>
          <Button variant="secondary" label="Download the code history" icon={<IconDownload />} href={mirrorApi.bundleUrl} />
        </HStack>
      </VStack>
      <AlertDialog
        isOpen={disconnecting}
        onOpenChange={(open) => {
          if (!open) setDisconnecting(false);
        }}
        title="Disconnect your mirror?"
        description="The hub stops pushing your code and forgets the repository and your token. What is already in the repository stays there."
        actionLabel="Disconnect"
        actionVariant="destructive"
        onAction={() => {
          setDisconnecting(false);
          mirrorApi.disconnect().then(show, (e: Error) => notifyError("Couldn't disconnect", e));
        }}
      />
    </VStack>
  );
}

const styles = stylex.create({
  grow: { flexGrow: 1 },
  table: { width: "100%" },
});
