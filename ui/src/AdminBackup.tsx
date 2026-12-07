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
import { adminApi, type BackupProject, type BackupStatus, type MirrorOverview } from "./api";
import { workbenchUrl } from "./HubNav";
import { IconDownload } from "./icons";
import { useNarrowSection } from "./narrowSection";
import { notifyError } from "./toast";
import { StateDot } from "./ui/state";
import { ago } from "./util";

/** How long until `at` (epoch seconds), in words: "in 4 min", "now". */
export function dueIn(at: number, now: number): string {
  const s = Math.round(at - now);
  if (s <= 30) return "now";
  if (s < 90 * 60) return `in ${Math.round(s / 60)} min`;
  return `in ${Math.round(s / 3600)} h`;
}

/** One line on where the backup stands, for the top of the panel. */
export function backupLine(st: BackupStatus, now: number): string {
  if (!st.enabled) return st.remote || st.managed ? "Switched off." : "Not set up yet.";
  if (st.running) return "Backing up now…";
  const last = st.last_ok_at ? `Last backed up ${ago(st.last_ok_at)}.` : "Not backed up yet.";
  if (st.pending && st.due_at !== null) return `${last} Changes since then are backed up ${dueIn(st.due_at, now)}.`;
  return st.last_ok_at ? `${last} Every saved change is in it.` : last;
}

/** A project's last backup as a state: success, error, or none yet. */
export function projectState(p: BackupProject): string | null {
  if (!p.included) return null;
  return p.ok === null ? null : p.ok ? "success" : "error";
}

/**
 * The admin page's Backup to git section (exuvia/backup.py): the repository the hub backs every project's code up to, each
 * project's folder and last backup, "Back up now", and the whole history as one git bundle. A hub whose host sets the
 * repository (EXUVIA_BACKUP_REMOTE) shows that, with a link to the host's own page for it.
 */
export function GitBackupPanel() {
  const [st, setSt] = useState<BackupStatus | null>(null);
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

  const show = useCallback((s: BackupStatus) => {
    if (!live.current) return;
    setSt(s);
    setRemote(s.remote ?? "");
    setBranch(s.branch);
    setErr(null);
  }, []);
  const load = useCallback(() => {
    adminApi.backup().then(show, (e: Error) => live.current && setErr(e.message));
  }, [show]);
  useEffect(() => load(), [load]);
  // While a backup is due soon or running, its outcome shows without a reload.
  useEffect(() => {
    if (!st?.enabled || !(st.running || st.pending)) return;
    const t = setInterval(load, 15_000);
    return () => clearInterval(t);
  }, [st?.enabled, st?.running, st?.pending, load]);

  const save = async (change: Parameters<typeof adminApi.configureBackup>[0]) => {
    setSaving(true);
    try {
      show(await adminApi.configureBackup(change));
      setToken("");
    } catch (e) {
      notifyError("Couldn't save the backup settings", e);
    } finally {
      setSaving(false);
    }
  };
  const runNow = async () => {
    setRunning(true);
    try {
      const out = await adminApi.runBackup();
      if (!out.ok) notifyError("The backup failed", new Error(out.error ?? "see each project below"));
    } catch (e) {
      notifyError("Couldn't back up", e);
    } finally {
      setRunning(false);
      load();
    }
  };
  const setProject = async (p: BackupProject, included: boolean) => {
    try {
      show(await adminApi.backupProject(p.id, { included }));
    } catch (e) {
      notifyError(`Couldn't change ${p.name}`, e);
    }
  };

  if (err && !st)
    return <Banner role="alert" status="error" title="Couldn't load the backup" description={err} endContent={<Button size="sm" label="Try again" onClick={load} />} />;
  if (!st)
    return (
      <Center padding={6}>
        <Spinner label="Loading…" />
      </Center>
    );

  const edited = !st.managed && (remote !== (st.remote ?? "") || branch !== st.branch || token !== "");
  const columns: TableColumn<BackupProject>[] = [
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
            {p.folder}/
          </Text>
        </VStack>
      ),
    },
    {
      key: "ok",
      header: "Last backup",
      width: proportional(1.4, { minWidth: 180 }),
      renderCell: (p) =>
        !p.included ? (
          <Text type="supporting" color="secondary">
            Left out
          </Text>
        ) : p.ok === null ? (
          <Text type="supporting" color="secondary">
            Not yet
          </Text>
        ) : (
          <HStack gap={2} vAlign="center">
            <StateDot state={projectState(p)} label={p.ok ? "Backed up" : "Failed"} />
            <Tooltip content={p.error ?? (p.attempted_at ? new Date(p.attempted_at * 1000).toLocaleString() : "")}>
              <Text type="supporting" color="secondary" maxLines={1}>
                {p.ok ? (p.attempted_at ? ago(p.attempted_at) : "Backed up") : (p.error ?? "Failed")}
              </Text>
            </Tooltip>
          </HStack>
        ),
    },
    {
      key: "included",
      header: narrow ? "" : "Backed up",
      width: pixel(narrow ? 64 : 112),
      align: "end",
      renderCell: (p) => (
        <Switch
          label={`Back up ${p.name}`}
          isLabelHidden
          value={p.included}
          isDisabled={!st.can_edit}
          onChange={(on: boolean) => void setProject(p, on)}
        />
      ),
    },
  ];

  return (
    <VStack gap={8}>
      {!st.git && <Banner status="warning" title="git isn't installed on the hub's machine" description="Install it (https://git-scm.com) and restart: backups and the download need it." />}
      {st.attention && (
        <Banner
          role="alert"
          status="error"
          title={`The last ${st.failures} backups failed`}
          description={`${st.last_error ?? "See each project below."} The hub keeps trying, less often.`}
        />
      )}
      <VStack gap={3}>
        <Heading level={2}>Where</Heading>
        <Text color="secondary">
          The hub's own backup: every project's saved code, one commit per save, each project in a folder of its own on one branch. The hub
          backs up a while after code changes, and backs a project up one last time before it is deleted.
        </Text>
        {st.managed ? (
          <VStack gap={2}>
            <Text>This hub's host sets where backups go.</Text>
            {st.manage_url && (
              <HStack>
                <Link href={st.manage_url} isExternalLink>
                  Change it on the host's page
                </Link>
              </HStack>
            )}
          </VStack>
        ) : (
          <VStack gap={4}>
            <TextInput
              label="Repository"
              type="url"
              placeholder="https://github.com/you/workflows-backup.git"
              description="Make it private: code can hold names, numbers and queries from your data."
              value={remote}
              onChange={setRemote}
              isDisabled={!st.can_edit}
            />
            <TextInput
              label="Token"
              type="password"
              isOptional
              placeholder={st.token === "saved" ? "Saved: type a new one to replace it" : st.token === "environment" ? "From EXUVIA_BACKUP_TOKEN" : ""}
              description="A GitHub fine-grained token with Contents: read and write on that one repository, or a GitLab project token. Without one the hub uses git's own (SSH keys, a credential helper)."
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
                  label={saving ? "Saving…" : st.enabled || !remote ? "Save" : "Save and back up"}
                  isDisabled={saving || (!edited && (st.enabled || !remote))}
                  onClick={() =>
                    void save({ remote, branch, ...(token ? { token } : {}), ...(st.enabled || !remote ? {} : { enabled: true }) })
                  }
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
          {(st.remote || st.managed) && (
            <Switch
              label="Back up automatically"
              value={st.enabled}
              isDisabled={!st.can_edit || saving}
              onChange={(on: boolean) => void save({ enabled: on })}
            />
          )}
          {st.enabled && <Button variant="secondary" size="sm" label={running || st.running ? "Backing up…" : "Back up now"} isDisabled={running || st.running} onClick={() => void runNow()} />}
        </HStack>
        <Text color="secondary">{backupLine(st, Date.now() / 1000)}</Text>
        {st.projects.length === 0 ? (
          <Text color="secondary">No projects yet.</Text>
        ) : (
          <Table<BackupProject> data={st.projects} columns={columns} idKey="id" density="compact" textOverflow="truncate" xstyle={styles.table} />
        )}
      </VStack>
      <VStack gap={3}>
        <Heading level={2}>Download</Heading>
        <Text color="secondary">
          Every project's history as one file, in the same folders, whether or not a repository is set up. Open it with git:{" "}
          <Code>git clone -b {st.branch} exuvia-code.bundle</Code>.
        </Text>
        <HStack>
          <Button variant="secondary" label="Download the code history" icon={<IconDownload />} href={adminApi.backupBundleUrl} />
        </HStack>
      </VStack>
      <PeopleMirrors />
      <AlertDialog
        isOpen={disconnecting}
        onOpenChange={(open) => {
          if (!open) setDisconnecting(false);
        }}
        title="Disconnect the backup?"
        description="The hub stops backing up and forgets the repository and the token. What is already in the repository stays there."
        actionLabel="Disconnect"
        actionVariant="destructive"
        onAction={() => {
          setDisconnecting(false);
          adminApi.disconnectBackup().then(show, (e: Error) => notifyError("Couldn't disconnect", e));
        }}
      />
    </VStack>
  );
}


/** Every person's own mirror (exuvia/mirrors.py), for an admin: whose, where to, how many projects, how it goes. Read-only: each person sets theirs up. */
function PeopleMirrors() {
  const [rows, setRows] = useState<MirrorOverview[] | null>(null);
  const [available, setAvailable] = useState(true);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    adminApi.mirrors().then(
      (r) => {
        setAvailable(r.available);
        setRows(r.mirrors);
      },
      (e: Error) => setErr(e.message),
    );
  }, []);
  const columns: TableColumn<MirrorOverview>[] = [
    {
      key: "name",
      header: "Person",
      width: proportional(1, { minWidth: 140 }),
      renderCell: (m) => (
        <VStack gap={0}>
          <Text maxLines={1}>{m.name}</Text>
          {m.email && (
            <Text type="supporting" color="secondary" maxLines={1}>
              {m.email}
            </Text>
          )}
        </VStack>
      ),
    },
    {
      key: "remote",
      header: "Where",
      width: proportional(1.4, { minWidth: 180 }),
      renderCell: (m) => (
        <Text type="code" color="secondary" maxLines={1}>
          {m.managed ? `the host's · ${m.branch}` : m.remote ? `${m.remote} · ${m.branch}` : "not set up"}
        </Text>
      ),
    },
    {
      key: "last_ok_at",
      header: "Last push",
      width: proportional(1, { minWidth: 140 }),
      renderCell: (m) =>
        !m.enabled ? (
          <Text type="supporting" color="secondary">
            Off
          </Text>
        ) : (
          <HStack gap={2} vAlign="center">
            <StateDot state={m.attention ? "error" : m.last_ok_at ? "success" : null} label={m.attention ? "Failing" : "Pushing"} />
            <Tooltip content={m.last_error ?? ""} isEnabled={!!m.last_error}>
              <Text type="supporting" color="secondary" maxLines={1}>
                {`${m.projects} project${m.projects === 1 ? "" : "s"}`}
                {m.last_ok_at ? ` · ${ago(m.last_ok_at)}` : " · not yet"}
              </Text>
            </Tooltip>
          </HStack>
        ),
    },
  ];
  return (
    <VStack gap={3}>
      <Heading level={2}>People's own mirrors</Heading>
      <Text color="secondary">
        {available
          ? "Besides this backup, each person can push the projects they can edit to a repository of their own, from their account menu (Mirror my code)."
          : "People's own mirrors are off on this hub (EXUVIA_MIRRORS=off)."}
      </Text>
      {err && <Banner role="alert" status="error" title="Couldn't load the mirrors" description={err} />}
      {available && rows && (rows.length === 0 ? <Text color="secondary">Nobody mirrors their code yet.</Text> : <Table<MirrorOverview> data={rows} columns={columns} idKey="name" density="compact" textOverflow="truncate" xstyle={styles.table} />)}
    </VStack>
  );
}

const styles = stylex.create({
  grow: { flexGrow: 1 },
  table: { width: "100%" },
});
