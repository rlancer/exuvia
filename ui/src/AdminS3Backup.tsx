import { useCallback, useEffect, useRef, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Code } from "@astryxdesign/core/Code";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Spinner } from "@astryxdesign/core/Spinner";
import { pixel, proportional, Table, type TableColumn } from "@astryxdesign/core/Table";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { dueIn } from "./AdminBackup";
import { adminApi, type S3BackupFile, type S3BackupStatus } from "./api";
import { IconDownload } from "./icons";
import { useNarrowSection } from "./narrowSection";
import { notifyError } from "./toast";
import { ago, fmtBytes } from "./util";

/** How many backups the list shows before "Show all". */
const FIRST = 10;

/** One line on where the backups stand: the newest one, and when the next is made. */
export function s3BackupLine(st: S3BackupStatus, now: number): string {
  if (st.running) return "Backing up now…";
  if (st.list_error) return "The backups in the bucket can't be listed.";
  const newest = st.backups[0];
  const last = newest ? `Last backed up ${ago(newest.at)}.` : "Not backed up yet.";
  // The loop looks again at `next_at`; with an error behind it, that is the next try.
  return st.next_at === null ? last : `${last} Next ${st.last_error ? "try" : "one"} ${dueIn(st.next_at, now)}.`;
}

/** How often a backup is made and how long it is kept, in words. */
export function s3BackupRule(st: S3BackupStatus): string {
  const often = st.every_hours === 1 ? "every hour" : `every ${Number(st.every_hours.toFixed(2))} hours`;
  const cls = st.storage_class ? `, in ${st.storage_class}` : "";
  const kept = st.keep_days === 0 ? `Every one is kept${cls}.` : `Those of the last 24 hours are kept, and the first one of each day for ${st.keep_days} days${cls}.`;
  return `The hub exports itself to the bucket ${often}. ${kept}`;
}

/**
 * The hub's scheduled backups to a bucket (exuvia/s3backup.py), in the admin page's Export and import section: where they
 * go, how the last one went, and each one to download (an import takes it). The server's environment sets it up.
 */
export function S3Backups() {
  const [st, setSt] = useState<S3BackupStatus | { configured: false } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [all, setAll] = useState(false);
  const narrow = useNarrowSection();
  const live = useRef(true);
  const load = useCallback(
    () =>
      adminApi.s3Backup().then(
        (s) => {
          if (!live.current) return;
          setSt(s);
          setErr(null);
        },
        (e: Error) => live.current && setErr(e.message),
      ),
    [],
  );
  useEffect(() => {
    live.current = true;
    void load();
    return () => {
      live.current = false;
    };
  }, [load]);
  const running = !!st?.configured && st.running;
  // While one is made, its outcome shows without a reload.
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => void load(), 3_000);
    return () => clearInterval(t);
  }, [running, load]);

  const runNow = async () => {
    setStarting(true);
    try {
      await adminApi.runS3Backup();
    } catch (e) {
      notifyError("Couldn't back up", e);
    }
    await load();
    if (live.current) setStarting(false);
  };

  const size = (b: S3BackupFile) => (b.bytes === null ? "" : fmtBytes(b.bytes));
  const made: TableColumn<S3BackupFile> = {
    key: "at",
    header: "Made",
    width: proportional(1, { minWidth: 160 }),
    renderCell: (b) => (
      <VStack gap={0}>
        <Text maxLines={1}>{new Date(b.at * 1000).toLocaleString()}</Text>
        {narrow && (
          <Text type="supporting" color="secondary" maxLines={1}>
            {[size(b), b.class].filter(Boolean).join(" · ")}
          </Text>
        )}
      </VStack>
    ),
  };
  const download: TableColumn<S3BackupFile> = {
    key: "name",
    header: "",
    width: pixel(128),
    align: "end",
    renderCell: (b) => <Button variant="ghost" size="sm" label="Download" icon={<IconDownload />} href={adminApi.s3BackupUrl(b.name)} />,
  };
  const columns: TableColumn<S3BackupFile>[] = narrow
    ? [made, download]
    : [
        made,
        { key: "class", header: "Class", width: pixel(136), renderCell: (b) => <Text color="secondary">{b.class ?? ""}</Text> },
        { key: "bytes", header: "Size", width: pixel(104), align: "end", renderCell: (b) => <Text color="secondary">{size(b)}</Text> },
        download,
      ];

  return (
    <VStack gap={3}>
      <HStack gap={4} vAlign="center">
        <Heading level={2} xstyle={styles.grow}>
          Backups in a bucket
        </Heading>
        {st?.configured && (
          <Button variant="secondary" size="sm" label={st.running ? "Backing up…" : "Back up now"} isDisabled={starting || st.running} onClick={() => void runNow()} />
        )}
      </HStack>
      {err && <Banner role="alert" status="error" title="Couldn't load the backups" description={err} endContent={<Button size="sm" label="Try again" onClick={() => void load()} />} />}
      {!st && !err && <Spinner label="Loading…" />}
      {st && !st.configured && (
        <Text color="secondary">
          Off. Set <Code>EXUVIA_BACKUP_S3</Code> to <Code>s3://bucket/prefix</Code> on the server and restart, and the hub exports itself there every
          hour.
        </Text>
      )}
      {st?.configured && (
        <>
          {st.last_error && (
            <Banner
              role="alert"
              status="error"
              title={st.failures > 1 ? `The last ${st.failures} backups failed` : "The last backup failed"}
              description={st.last_error}
            />
          )}
          {st.list_error && st.list_error !== st.last_error && <Banner role="alert" status="error" title="Couldn't list the bucket" description={st.list_error} />}
          {st.prune_error && <Banner status="warning" title="Old backups couldn't be deleted" description={st.prune_error} />}
          <Text color="secondary">
            {s3BackupRule(st)} They go to <Code>{st.where}</Code>. To restore one, download it and import it below.
          </Text>
          <Text color="secondary">{s3BackupLine(st, Date.now() / 1000)}</Text>
          {st.backups.length > 0 && (
            <Table<S3BackupFile> data={all ? st.backups : st.backups.slice(0, FIRST)} columns={columns} idKey="name" density="compact" textOverflow="truncate" xstyle={styles.table} />
          )}
          {!all && st.backups.length > FIRST && (
            <HStack>
              <Button variant="ghost" size="sm" label={`Show all ${st.backups.length}`} onClick={() => setAll(true)} />
            </HStack>
          )}
        </>
      )}
    </VStack>
  );
}

const styles = stylex.create({
  grow: { flexGrow: 1 },
  table: { width: "100%" },
});
