import { useCallback, useEffect, useRef, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { useMeasuredNarrow } from "./narrowSection";
import { colorVars, spacingVars, typographyVars } from "@astryxdesign/core/theme/tokens.stylex";
import { AlertDialog } from "@astryxdesign/core/AlertDialog";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { IconButton } from "@astryxdesign/core/IconButton";
import { Link } from "@astryxdesign/core/Link";
import { List, ListItem } from "@astryxdesign/core/List";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { ProgressBar } from "@astryxdesign/core/ProgressBar";
import { pixel, proportional, Table, useTableRowExpansion, type TableColumn } from "@astryxdesign/core/Table";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Tooltip } from "@astryxdesign/core/Tooltip";
import { VStack } from "@astryxdesign/core/VStack";
import {
  api,
  type RetentionPreview,
  type RetentionResponse,
  type StorageAttention,
  type StorageNode,
  type StorageObject,
  type StoragePart,
  type StoragePartitioned,
  type StorageState,
  type StorageVerifyResult,
} from "./api";
import { IconChevronLeft, IconCopy, IconDisk } from "./icons";
import { useCopy } from "./ui/useCopy";
import { ago, fmtBytes, fmtNum } from "./util";

/** How long the page waits after a graph or run event before reading again. */
const SETTLE_MS = 2000;

/** "3.4×": how many times smaller compression made the data; "" when it can't be told. */
export function ratio(uncompressed: number, stored: number): string {
  if (!uncompressed || !stored) return "";
  const r = uncompressed / stored;
  return `${r.toLocaleString(undefined, { maximumFractionDigits: r < 10 ? 1 : 0 })}×`;
}

/** "12 files", "1 file". */
export function files(n: number): string {
  return `${fmtNum(n)} ${n === 1 ? "file" : "files"}`;
}

/** Format durable remote size without hiding unavailable sizes behind 0. */
export function fmtDurable(bytes: number | null, complete: boolean, unknownFiles = 0): string {
  if (bytes == null) return "unknown";
  if (!complete) {
    return unknownFiles > 0 ? `${fmtBytes(bytes)} (+ ${fmtNum(unknownFiles)} unknown)` : `${fmtBytes(bytes)} (partial)`;
  }
  return fmtBytes(bytes);
}

/** A row of "Where the space goes" / "Other local files". */
type Place = { key: string; label: string; hint: string; bytes: number; files: number; rebuildable?: boolean };

const HINTS: Record<string, string> = {
  artifacts: "Every output a run stored, current and earlier. Earlier ones are kept unless a retention policy expires them.",
  parts: "Outputs with several parts, unpacked to be read. Rebuilt automatically when missing.",
  packages: "The Python packages your nodes import, installed for this project. Rebuilt when missing.",
  npm: "Modules views import, fetched once and kept. Rebuilt when missing.",
  staging: "Rows a partitioned run returned, while they are committed. Temporary.",
  "exuvia.db": "Runs, schedules, conversations and every version of the code.",
  other: "Everything else in .exuvia/: the secrets key and the like.",
  code: "Nodes, views, helpers and the project's settings.",
};

export function places(s: StorageState): Place[] {
  const out: Place[] = s.state.map((p: StoragePart) => ({ ...p, hint: HINTS[p.key] ?? HINTS.other }));
  out.push({ key: "code", label: "Project files", hint: HINTS.code, bytes: s.code.bytes, files: s.code.files });
  return out.sort((a, b) => b.bytes - a.bytes || a.key.localeCompare(b.key));
}

export function otherPlaces(s: StorageState): Place[] {
  return s.other_local.map((p) => ({
    ...p,
    hint: HINTS[p.key] ?? HINTS.other,
  }));
}

function CopyUriButton(props: { text: string; label: string; tooltip?: string }) {
  const [copied, copy] = useCopy();
  return (
    <IconButton
      size="sm"
      variant="ghost"
      label={props.label}
      tooltip={copied ? "Copied" : (props.tooltip ?? props.label)}
      icon={<IconCopy />}
      onClick={() => void copy(props.text)}
    />
  );
}

function nodeStatusBadge(n: StorageNode, s3On: boolean) {
  if (n.objects_total === 0 && n.local_files === 0) {
    return (
      <Text type="supporting" color="secondary">
        —
      </Text>
    );
  }
  // With no S3 every output is on this disk alone, which the page says once: only a missing one is news.
  if (!s3On) return n.unaccounted_files > 0 ? <Badge variant="error" label="Missing" /> : null;
  if (n.failed_files > 0) return <Badge variant="error" label={`Failed (${fmtNum(n.failed_files)})`} />;
  if (n.unaccounted_files > 0) return <Badge variant="error" label={`Unaccounted (${fmtNum(n.unaccounted_files)})`} />;
  if (n.pending_files > 0) return <Badge variant="warning" label={`Pending (${fmtNum(n.pending_files)})`} />;
  return <Badge variant="success" label="Uploaded" />;
}

function objectStatusBadge(status: StorageObject["status"]) {
  switch (status) {
    case "uploaded":
      return <Badge variant="success" label="Uploaded" />;
    case "failed":
      return <Badge variant="error" label="Failed" />;
    case "pending":
      return <Badge variant="warning" label="Pending" />;
    case "local_only":
      return <Badge variant="warning" label="Local-only" />;
    default:
      return <Badge variant="error" label="Unaccounted" />;
  }
}

function verifyBannerProps(v: StorageVerifyResult): { status: "info" | "warning" | "error"; title: string } {
  switch (v.status) {
    case "ok":
      return {
        status: "info",
        title: `S3 metadata verified (${ago(v.checked_at)}): ${files(v.present)} present (${fmtBytes(v.bytes)})`,
      };
    case "missing":
      return {
        status: "error",
        title: `S3 verification found ${files(v.missing)} missing (${ago(v.checked_at)})`,
      };
    case "mismatch":
      return {
        status: "warning",
        title: `S3 verification found ${fmtNum(v.size_mismatches)} size mismatch${v.size_mismatches === 1 ? "" : "es"} (${ago(v.checked_at)})`,
      };
    case "permission_denied":
      return {
        status: "error",
        title: `S3 verification denied by permissions (${ago(v.checked_at)})`,
      };
    case "unavailable":
      return {
        status: "error",
        title: `S3 verification service unavailable (${ago(v.checked_at)})`,
      };
    default:
      return {
        status: "warning",
        title: `S3 verification did not complete (${ago(v.checked_at)})`,
      };
  }
}

/** For tests, and the panels below: a stored file's name under its node's prefix, which the panel says once; the whole path when it is kept elsewhere. */
export function underPrefix(path: string, prefix: string | null): string {
  return prefix && path.startsWith(prefix) && path.length > prefix.length ? path.slice(prefix.length) : path;
}

/** The rows of a table that are open, and what opens or closes one. */
function useOpenRows(): [Set<string>, (key: string) => void] {
  const [open, setOpen] = useState<Set<string>>(() => new Set());
  const toggle = useCallback(
    (key: string) =>
      setOpen((was) => {
        const next = new Set(was);
        if (!next.delete(key)) next.add(key);
        return next;
      }),
    [],
  );
  return [open, toggle];
}

const partKey = (p: StoragePartitioned) => `${p.node}\u0000${p.params_key}`;

/** What an open row's files are, and the folder in S3 they are in. */
function PanelHead(props: { node: string; text: string; prefix: string | null }) {
  return (
    <HStack gap={1} vAlign="center" wrap="wrap">
      <Text type="supporting" color="secondary">
        {props.text}
        {props.prefix ? " in" : ""}
      </Text>
      {props.prefix && (
        <HStack gap={1} vAlign="center">
          <Text type="supporting" xstyle={styles.path}>
            {props.prefix}
          </Text>
          <CopyUriButton text={props.prefix} label={`Copy prefix for ${props.node}`} tooltip="Copy this prefix" />
        </HStack>
      )}
    </HStack>
  );
}

/** A node's stored files, under its row in "Outputs by node". */
function NodeObjects(props: { node: StorageNode; narrow: boolean }) {
  const { node, narrow } = props;
  const cache = (o: StorageObject) => (o.cached ? `${fmtBytes(o.cached_bytes)} (${o.evictable ? "evictable" : "local-only"})` : "not cached");
  const columns: TableColumn<StorageObject>[] = [
    {
      key: "file",
      header: "File",
      width: proportional(2, { minWidth: narrow ? 150 : 200 }),
      renderCell: (o) => (
        <VStack gap={0.5}>
          <HStack gap={1} vAlign="center">
            <Text xstyle={styles.path}>{underPrefix(o.uri ?? o.file, node.prefix_uri)}</Text>
            {o.uri && <CopyUriButton text={o.uri} label={`Copy URI for ${o.file}`} tooltip={`Copy ${o.uri}`} />}
          </HStack>
          <Text type="supporting" color="secondary">
            {o.current ? "Current" : "Earlier run"}
            {o.finished_at ? `, ${ago(o.finished_at)}` : ""} · {o.kind}
            {o.partitions && o.partitions.length > 0 ? ` · partitions: ${o.partitions.slice(0, 4).join(", ")}${o.partitions.length > 4 ? ` (+${o.partitions.length - 4})` : ""}` : ""}
            {narrow ? ` · ${o.cached ? "cached" : "not cached"}` : ""}
          </Text>
          {narrow && o.status !== "uploaded" && <HStack>{objectStatusBadge(o.status)}</HStack>}
          {o.parts && o.parts.length > 0 && (
            <VStack gap={0.5}>
              {o.parts.map((pt) => (
                <HStack key={pt.name} gap={1} vAlign="center">
                  <Text type="supporting" color="secondary" xstyle={styles.path}>
                    {pt.name} ({pt.kind}): {underPrefix(pt.uri, node.prefix_uri)}
                  </Text>
                  <CopyUriButton text={pt.uri} label={`Copy URI for part ${pt.name}`} tooltip={`Copy ${pt.uri}`} />
                </HStack>
              ))}
            </VStack>
          )}
          {o.error && (
            <Text type="supporting" color="secondary" xstyle={styles.wrap}>
              Upload error: {o.error}
            </Text>
          )}
        </VStack>
      ),
    },
    {
      key: "bytes",
      header: "Size",
      width: pixel(narrow ? 84 : 96),
      align: "end",
      renderCell: (o) => <Text hasTabularNumbers>{o.bytes != null ? fmtBytes(o.bytes) : "unknown"}</Text>,
    },
    ...(narrow
      ? []
      : ([
          {
            key: "cached",
            header: "Local cache",
            width: pixel(144),
            align: "end",
            renderCell: (o) => (
              <Text type="supporting" color="secondary" hasTabularNumbers>
                {cache(o)}
              </Text>
            ),
          },
          { key: "status", header: "Status", width: pixel(116), align: "end", renderCell: (o) => objectStatusBadge(o.status) },
        ] satisfies TableColumn<StorageObject>[])),
  ];
  const shown = node.objects.length;
  return (
    <VStack gap={1}>
      <PanelHead
        node={node.name}
        text={`${node.objects_total > shown ? `The latest ${fmtNum(shown)} of ` : ""}${files(node.objects_total)}${
          node.prefix_uri && node.durable_files < node.objects_total ? `, ${node.durable_files ? fmtNum(node.durable_files) : "none"}` : ""
        }`}
        prefix={node.prefix_uri}
      />
      <Table<StorageObject> data={node.objects} columns={columns} idKey="path" density="compact" dividers="none" />
    </VStack>
  );
}

type ChunkFile = StoragePartitioned["chunk_files"][number];

const chunkState = (cf: ChunkFile) =>
  cf.status === "uploaded" ? (cf.cached ? "cached" : "remote only") : cf.status === "local_only" ? "local" : cf.status === "unaccounted" ? "missing" : cf.status;

/** The files a partitioned output reads now, under its row in "Compaction". */
function PartitionFiles(props: { part: StoragePartitioned; prefix: string | null; narrow: boolean }) {
  const { part, prefix, narrow } = props;
  const columns: TableColumn<ChunkFile>[] = [
    {
      key: "file",
      header: "File",
      width: proportional(2, { minWidth: narrow ? 150 : 200 }),
      renderCell: (cf) => (
        <VStack gap={0.5}>
          <HStack gap={1} vAlign="center">
            <Text xstyle={styles.path}>{underPrefix(cf.uri ?? cf.file, prefix)}</Text>
            {cf.uri && <CopyUriButton text={cf.uri} label={`Copy URI for ${cf.file}`} tooltip={`Copy ${cf.uri}`} />}
          </HStack>
          {narrow && (
            <Text type="supporting" color="secondary" maxLines={2}>
              {[chunkState(cf), cf.partitions.join(", ")].filter(Boolean).join(" · ")}
            </Text>
          )}
        </VStack>
      ),
    },
    ...(narrow
      ? []
      : ([
          {
            key: "partitions",
            header: "Partitions",
            width: proportional(1.2, { minWidth: 140 }),
            renderCell: (cf) => (
              <Text type="supporting" color="secondary" maxLines={1}>
                {cf.partitions.join(", ")}
              </Text>
            ),
          },
        ] satisfies TableColumn<ChunkFile>[])),
    {
      key: "bytes",
      header: "Size",
      width: pixel(narrow ? 84 : 96),
      align: "end",
      renderCell: (cf) => <Text hasTabularNumbers>{cf.bytes != null ? fmtBytes(cf.bytes) : "unknown"}</Text>,
    },
    ...(narrow
      ? []
      : ([
          {
            key: "cached",
            header: "Status",
            width: pixel(104),
            align: "end",
            renderCell: (cf) => (
              <Text type="supporting" color="secondary">
                {chunkState(cf)}
              </Text>
            ),
          },
        ] satisfies TableColumn<ChunkFile>[])),
  ];
  return (
    <VStack gap={1}>
      <PanelHead node={part.node} text={`${files(part.chunk_files.length)} in use`} prefix={prefix} />
      <Table<ChunkFile> data={part.chunk_files} columns={columns} idKey="path" density="compact" dividers="none" />
    </VStack>
  );
}

/**
 * Storage mode: durable S3 storage, upload status, local output cache,
 * in-memory caches, and other local files on disk. In local-only mode,
 * clearly identifies local disk as the primary store and hides S3 controls.
 */
export function Storage(props: {
  /** Changes on every graph or run event: read the figures again, once they settle. */
  tick: unknown;
  onOpenNode: (name: string) => void;
  /** Back to the Settings page, which this one is part of. */
  onBack: () => void;
}) {
  const [data, setData] = useState<StorageState | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [verifyErr, setVerifyErr] = useState<string | null>(null);
  const [verified, setVerified] = useState<StorageVerifyResult | null>(null);
  const [openNodes, toggleNode] = useOpenRows();
  const [openParts, togglePart] = useOpenRows();
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);
  const load = useCallback(() => {
    setBusy(true);
    return api.storage().then(
      (s) => live.current && (setData(s), setErr(null), setBusy(false)),
      (e: Error) => live.current && (setErr(e.message), setBusy(false)),
    );
  }, []);
  const verify = useCallback(() => {
    setVerifying(true);
    setVerifyErr(null);
    return api.verifyStorage().then(
      (res) => {
        if (!live.current) return;
        setVerified(res);
        setVerifying(false);
        void load(); // pick up any backfilled remote byte sizes
      },
      (e: Error) => {
        if (!live.current) return;
        setVerifyErr(e.message);
        setVerifying(false);
      },
    );
  }, [load]);

  const first = useRef(true);
  useEffect(() => {
    if (first.current) {
      first.current = false;
      void load();
      return;
    }
    const t = window.setTimeout(() => void load(), SETTLE_MS);
    return () => window.clearTimeout(t);
  }, [props.tick, load]);

  const open = (n: StorageNode) =>
    n.exists ? (
      <Link onClick={() => props.onOpenNode(n.name)} tooltip="Open it on the graph">
        {n.name}
      </Link>
    ) : (
      <Tooltip content="This node was deleted; its outputs are still kept">
        <Text color="secondary">{n.name}</Text>
      </Tooltip>
    );

  const [measure, measured] = useMeasuredNarrow();
  const narrow = measured ?? false;
  const s3On = Boolean(data?.remote.configured);
  const durable = data?.remote.durable;
  const uploads = data?.uploads;
  const localCache = data?.local_cache;
  const memCache = data?.memory_cache;
  const pq = data?.parquet;
  const out = data?.outputs;
  const rows = data?.database.rows;

  const otherTotal = data ? Math.max(data.other_local.reduce((a, b) => a + b.bytes, 0), 1) : 1;
  const total = data ? Math.max(data.total_bytes, 1) : 1;

  // In a narrow section a table keeps the columns that say how much, and folds the counts into its first one.
  const folded = (cols: TableColumn<StorageNode>[], keep: string[]) => (narrow ? cols.filter((c) => keep.includes(c.key)) : cols);
  const about = (n: StorageNode, ...more: string[]) => {
    const facts = [n.partitioned ? "partitioned" : "", ...(narrow ? [`${fmtNum(n.runs)} run${n.runs === 1 ? "" : "s"}`, ...more] : [])].filter(Boolean);
    return facts.length ? (
      <Text type="supporting" color="secondary" hasTabularNumbers>
        {facts.join(" · ")}
      </Text>
    ) : null;
  };

  const makePlaceColumns = (maxBytes: number): TableColumn<Place>[] => [
    {
      key: "label",
      header: "What",
      width: proportional(2, { minWidth: 180 }),
      renderCell: (p) => (
        <VStack gap={0.5}>
          <HStack gap={2} vAlign="center">
            <Text>{p.label}</Text>
            {p.rebuildable && <Badge variant="neutral" label="Rebuildable" />}
          </HStack>
          <Text type="supporting" color="secondary" maxLines={narrow ? 3 : 1}>
            {p.hint}
          </Text>
        </VStack>
      ),
    },
    {
      key: "bytes",
      header: "Size",
      width: pixel(96),
      align: "end",
      renderCell: (p) => <Text hasTabularNumbers>{fmtBytes(p.bytes)}</Text>,
    },
    ...(narrow
      ? []
      : ([
          {
            key: "files",
            header: "Files",
            width: pixel(96),
            align: "end",
            renderCell: (p) => (
              <Text type="supporting" color="secondary" hasTabularNumbers>
                {fmtNum(p.files)}
              </Text>
            ),
          },
          {
            key: "share",
            header: "Share",
            width: proportional(1, { minWidth: 120 }),
            renderCell: (p) => (
              <ProgressBar label={`${p.label}: share`} isLabelHidden value={p.bytes} max={maxBytes} variant="neutral" />
            ),
          },
        ] satisfies TableColumn<Place>[])),
  ];

  const s3NodeColumns: TableColumn<StorageNode>[] = [
    {
      key: "name",
      header: "Node",
      width: proportional(1.6, { minWidth: narrow ? 110 : 170 }),
      renderCell: (n) => (
        <HStack gap={1} vAlign="center">
          <VStack gap={0.5}>
            {open(n)}
            {about(n)}
          </VStack>
          {!narrow && n.prefix_uri && n.objects.length > 0 && (
            <CopyUriButton text={n.prefix_uri} label={`Copy S3 prefix for ${n.name}`} tooltip={`Copy ${n.prefix_uri}`} />
          )}
        </HStack>
      ),
    },
    {
      key: "durable",
      header: "Durable (S3)",
      width: proportional(1.1, { minWidth: narrow ? 72 : 120 }),
      align: "end",
      renderCell: (n) =>
        n.durable_files ? (
          <VStack gap={0.5} hAlign="end">
            <Text hasTabularNumbers>{fmtDurable(n.durable_bytes, n.durable_bytes_complete, n.unknown_size_files)}</Text>
            <Text type="supporting" color="secondary" hasTabularNumbers>
              {files(n.durable_files)}
            </Text>
          </VStack>
        ) : (
          <Text type="supporting" color="secondary">
            {n.objects_total ? "not uploaded" : "no output yet"}
          </Text>
        ),
    },
    {
      key: "current",
      header: "Current",
      width: proportional(1, { minWidth: 110 }),
      align: "end",
      renderCell: (n) =>
        n.objects.some((o) => o.current) ? (
          <VStack gap={0.5} hAlign="end">
            {n.durable_current_files ? (
              <Text hasTabularNumbers>{fmtDurable(n.durable_current_bytes, n.durable_current_complete)}</Text>
            ) : (
              <Text type="supporting" color="secondary">
                not uploaded
              </Text>
            )}
            {n.rows > 0 && (
              <Text type="supporting" color="secondary" hasTabularNumbers>
                {fmtNum(n.rows)} rows
              </Text>
            )}
          </VStack>
        ) : (
          <Text type="supporting" color="secondary">
            —
          </Text>
        ),
    },
    {
      key: "earlier",
      header: "Earlier runs",
      width: proportional(1, { minWidth: 110 }),
      align: "end",
      renderCell: (n) =>
        n.durable_earlier_files > 0 ? (
          <VStack gap={0.5} hAlign="end">
            <Text hasTabularNumbers>{fmtDurable(n.durable_earlier_bytes, n.durable_earlier_complete)}</Text>
            <Text type="supporting" color="secondary" hasTabularNumbers>
              {files(n.durable_earlier_files)}
            </Text>
          </VStack>
        ) : (
          <Text type="supporting" color="secondary">
            —
          </Text>
        ),
    },
    {
      key: "cache",
      header: "Local cache",
      width: proportional(1, { minWidth: 110 }),
      align: "end",
      renderCell: (n) =>
        n.local_files > 0 ? (
          <VStack gap={0.5} hAlign="end">
            <Text hasTabularNumbers>{fmtBytes(n.local_bytes)}</Text>
            <Text type="supporting" color="secondary" hasTabularNumbers>
              {n.evictable_files === n.local_files
                ? `${files(n.local_files)} · evictable`
                : `${files(n.local_files)} (${fmtNum(n.evictable_files)} evictable)`}
            </Text>
          </VStack>
        ) : n.durable_files > 0 ? (
          <Text type="supporting" color="secondary">
            evicted (0 B)
          </Text>
        ) : (
          <Text type="supporting" color="secondary">
            —
          </Text>
        ),
    },
    {
      key: "status",
      header: "Status",
      width: pixel(116),
      align: "end",
      renderCell: (n) => nodeStatusBadge(n, true),
    },
    {
      key: "runs",
      header: "Runs",
      width: pixel(68),
      align: "end",
      renderCell: (n) => (
        <Text type="supporting" color="secondary" hasTabularNumbers>
          {fmtNum(n.runs)}
        </Text>
      ),
    },
  ];

  const localNodeColumns: TableColumn<StorageNode>[] = [
    {
      key: "name",
      header: "Node",
      width: proportional(1.4, { minWidth: narrow ? 120 : 140 }),
      renderCell: (n) => (
        <VStack gap={0.5}>
          {open(n)}
          {about(n, ratio(n.uncompressed_bytes, n.compressed_bytes))}
        </VStack>
      ),
    },
    {
      key: "bytes",
      header: "On disk",
      width: proportional(1, { minWidth: narrow ? 86 : 120 }),
      align: "end",
      renderCell: (n) =>
        n.files ? (
          <VStack gap={0.5} hAlign="end">
            <Text hasTabularNumbers>{fmtBytes(n.bytes)}</Text>
            <Text type="supporting" color="secondary" hasTabularNumbers>
              {files(n.files)}
            </Text>
          </VStack>
        ) : (
          <Text type="supporting" color="secondary">
            no output yet
          </Text>
        ),
    },
    {
      key: "current",
      header: "Current output",
      width: proportional(1, { minWidth: narrow ? 86 : 120 }),
      align: "end",
      renderCell: (n) =>
        n.current_files ? (
          <VStack gap={0.5} hAlign="end">
            <Text hasTabularNumbers>{fmtBytes(n.current_bytes)}</Text>
            {n.rows > 0 && (
              <Text type="supporting" color="secondary" hasTabularNumbers>
                {fmtNum(n.rows)} rows
              </Text>
            )}
          </VStack>
        ) : (
          <Text type="supporting" color="secondary">
            —
          </Text>
        ),
    },
    {
      key: "earlier",
      header: "Earlier runs",
      width: proportional(1, { minWidth: 110 }),
      align: "end",
      renderCell: (n) =>
        n.files > n.current_files ? (
          <Tooltip content="Outputs of earlier runs (and older parameter sets' outputs), kept so each run can be read again">
            <VStack gap={0.5} hAlign="end">
              <Text hasTabularNumbers>{fmtBytes(n.bytes - n.current_bytes)}</Text>
              <Text type="supporting" color="secondary" hasTabularNumbers>
                {files(n.files - n.current_files)}
              </Text>
            </VStack>
          </Tooltip>
        ) : (
          <Text type="supporting" color="secondary">
            —
          </Text>
        ),
    },
    {
      key: "compression",
      header: "Compression",
      width: proportional(0.9, { minWidth: 100 }),
      align: "end",
      renderCell: (n) =>
        n.parquet_bytes ? (
          <Tooltip content={`${fmtBytes(n.uncompressed_bytes)} of column data, compressed to ${fmtBytes(n.compressed_bytes)}`}>
            <Text hasTabularNumbers>{ratio(n.uncompressed_bytes, n.compressed_bytes) || "—"}</Text>
          </Tooltip>
        ) : (
          <Text type="supporting" color="secondary">
            —
          </Text>
        ),
    },
    ...(data?.nodes.some((n) => n.unaccounted_files > 0)
      ? ([{ key: "status", header: "Status", width: pixel(96), align: "end", renderCell: (n) => nodeStatusBadge(n, false) }] satisfies TableColumn<StorageNode>[])
      : []),
    {
      key: "runs",
      header: "Runs",
      width: pixel(72),
      align: "end",
      renderCell: (n) => (
        <Text type="supporting" color="secondary" hasTabularNumbers>
          {fmtNum(n.runs)}
        </Text>
      ),
    },
  ];

  const attentionBadges = (a: StorageAttention) => (
    <HStack gap={1} vAlign="center" wrap="wrap">
      {a.failed > 0 && <Badge variant="error" label={`${fmtNum(a.failed)} failed`} />}
      {a.pending > 0 && <Badge variant="warning" label={`${fmtNum(a.pending)} pending`} />}
      {a.unaccounted > 0 && <Badge variant="error" label={`${fmtNum(a.unaccounted)} unaccounted`} />}
    </HStack>
  );
  const attentionColumns: TableColumn<StorageAttention>[] = [
    {
      key: "node",
      header: "Node",
      width: proportional(1, { minWidth: narrow ? 100 : 130 }),
      renderCell: (a) => (
        <VStack gap={0.5}>
          {a.exists ? (
            <Link onClick={() => props.onOpenNode(a.node)} tooltip="Open it on the graph">
              {a.node}
            </Link>
          ) : (
            <Text color="secondary">{a.node}</Text>
          )}
          {narrow && attentionBadges(a)}
        </VStack>
      ),
    },
    {
      key: "state",
      header: "Needs attention",
      width: proportional(1.2, { minWidth: 150 }),
      renderCell: attentionBadges,
    },
    {
      key: "detail",
      header: "Last error",
      width: proportional(2, { minWidth: narrow ? 160 : 200 }),
      renderCell: (a) =>
        a.errors.length > 0 ? (
          <VStack gap={0.5}>
            <Text type="supporting" maxLines={narrow ? 4 : 2} xstyle={styles.wrap}>
              {a.errors[0].error}
            </Text>
            <Text type="supporting" color="secondary" xstyle={styles.wrap}>
              {a.errors[0].file} · {ago(a.errors[0].attempted_at)}
              {a.errors[0].cached ? " · local copy kept (not evictable)" : " · missing locally"}
            </Text>
          </VStack>
        ) : (
          <Text type="supporting" color="secondary">
            {a.unaccounted > 0
              ? "Recorded by a run, absent from local disk and S3 records."
              : "Waiting for upload; local copy is protected from eviction."}
          </Text>
        ),
    },
  ];

  const compactColumns: TableColumn<StoragePartitioned>[] = [
    {
      key: "node",
      header: "Output",
      width: proportional(1.5, { minWidth: narrow ? 130 : 150 }),
      renderCell: (p) => (
        <VStack gap={0.5}>
          <Link onClick={() => props.onOpenNode(p.node)} tooltip="Open it on the graph">
            {p.node}
          </Link>
          {p.params_key && (
            <Text type="supporting" color="secondary" maxLines={1}>
              {p.params_key}
            </Text>
          )}
          {narrow && (
            <Text type="supporting" color="secondary" hasTabularNumbers>
              {fmtNum(p.partitions)} partition{p.partitions === 1 ? "" : "s"}
            </Text>
          )}
        </VStack>
      ),
    },
    {
      key: "partitions",
      header: "Partitions",
      width: pixel(96),
      align: "end",
      renderCell: (p) => <Text hasTabularNumbers>{fmtNum(p.partitions)}</Text>,
    },
    {
      key: "files",
      header: narrow ? "Files / limit" : "Files / compaction limit",
      width: proportional(1.6, { minWidth: narrow ? 100 : 180 }),
      renderCell: (p) => (
        <Tooltip
          content={`${files(p.files)} now; it merges each ${p.periods > 1 ? "year's" : "group's"} files into one once it has more than ${fmtNum(p.limit)} (one per ${p.periods > 1 ? "year" : "group"}, ${p.periods > 1 ? `${p.periods} years, ` : ""}plus ${fmtNum(p.limit - p.periods)})`}
        >
          <ProgressBar
            label={`${p.node}: files against its compaction limit`}
            isLabelHidden
            hasValueLabel
            value={Math.min(p.files, p.limit)}
            max={p.limit}
            formatValueLabel={() => `${fmtNum(p.files)} / ${fmtNum(p.limit)}`}
            variant={p.files >= p.limit ? "warning" : "accent"}
          />
        </Tooltip>
      ),
    },
    {
      key: "merged",
      header: "Merged files",
      width: pixel(110),
      align: "end",
      renderCell: (p) => (
        <Tooltip content="Files holding more than one partition: what a backfill or compaction wrote">
          <Text hasTabularNumbers>{fmtNum(p.merged_files)}</Text>
        </Tooltip>
      ),
    },
    {
      key: "superseded",
      header: "Replaced chunks",
      width: pixel(130),
      align: "end",
      renderCell: (p) => (
        <Tooltip content="Chunks earlier versions read and this one doesn't (merged or corrected since). Kept, so every earlier run can be read again.">
          <Text type="supporting" color="secondary" hasTabularNumbers>
            {fmtNum(p.superseded_files)}
          </Text>
        </Tooltip>
      ),
    },
    {
      key: "version",
      header: "Version",
      width: pixel(80),
      align: "end",
      renderCell: (p) => (
        <Text type="supporting" color="secondary" hasTabularNumbers>
          {fmtNum(p.version)}
        </Text>
      ),
    },
  ];

  const nodeRows = useTableRowExpansion<StorageNode>({
    expandedKeys: openNodes,
    onToggle: toggleNode,
    getRowKey: (n) => n.name,
    getRowLabel: (n) => `${n.name} files`,
    getIsItemExpandable: (n) => n.objects.length > 0,
    renderExpanded: (n) => <NodeObjects node={n} narrow={narrow} />,
    hasRowClickExpansion: true,
  });
  const partRows = useTableRowExpansion<StoragePartitioned>({
    expandedKeys: openParts,
    onToggle: togglePart,
    getRowKey: partKey,
    getRowLabel: (p) => `${p.node}${p.params_key ? ` ${p.params_key}` : ""} partition files`,
    getIsItemExpandable: (p) => p.chunk_files.length > 0,
    renderExpanded: (p) => <PartitionFiles part={p} prefix={data?.nodes.find((n) => n.name === p.node)?.prefix_uri ?? null} narrow={narrow} />,
    hasRowClickExpansion: true,
  });
  const verifyBanner = verified ? verifyBannerProps(verified) : null;
  const showMemory = Boolean(memCache && (memCache.direct_s3 || memCache.duckdb.bytes > 0 || memCache.objects.bytes > 0));

  return (
    <section {...stylex.props(styles.page)}>
      <div {...stylex.props(styles.head)}>
        <IconButton variant="ghost" size="sm" label="Back to the settings" tooltip="Back to the settings" icon={<IconChevronLeft />} onClick={props.onBack} />
        <IconDisk />
        <Heading level={4} accessibilityLevel={2}>
          Storage
        </Heading>
        <Text type="supporting" color="secondary" maxLines={1} xstyle={styles.hint}>
          {s3On
            ? `Durable outputs in S3 and local cache on disk${data ? `, as of ${ago(data.generated_at)}` : ""}.`
            : `Primary store: local disk${data ? `, as of ${ago(data.generated_at)}` : ""}.`}
        </Text>
        <span {...stylex.props(styles.grow)} />
        {s3On && data?.remote.can_verify && (
          <Button
            size="sm"
            variant="secondary"
            label="Verify S3"
            tooltip="Check recorded S3 objects with HEAD metadata (no bucket scan on page load)"
            isLoading={verifying}
            onClick={() => void verify()}
          />
        )}
        <Button size="sm" variant="ghost" label="Refresh" tooltip="Measure again" isLoading={busy} onClick={() => void load()} />
      </div>
      <div ref={measure} {...stylex.props(styles.body)}>
        {err && <Banner status="error" title={`Couldn't measure the project: ${err}`} />}
        {verifyErr && <Banner status="error" title={`S3 verification request failed: ${verifyErr}`} />}

        {s3On && verified && verifyBanner && (
          <VStack gap={2}>
            <Banner
              status={verifyBanner.status}
              title={verifyBanner.title}
              description={verified.error ? `${verified.error} — ${verified.description}` : verified.description}
            />
            {verified.items.length > 0 && (
              <Table
                data={verified.items}
                idKey={(it) => `${it.node}\u0000${it.path}\u0000${it.file}`}
                density="compact"
                columns={[
                  {
                    key: "node",
                    header: "Node",
                    width: pixel(130),
                    renderCell: (it) => <Text>{it.node}</Text>,
                  },
                  {
                    key: "file",
                    header: "Object",
                    width: proportional(2, { minWidth: 180 }),
                    renderCell: (it) => (
                      <HStack gap={1} vAlign="center">
                        <Text xstyle={styles.path}>{it.uri ?? it.file}</Text>
                        {it.uri && <CopyUriButton text={it.uri} label={`Copy URI for ${it.file}`} />}
                      </HStack>
                    ),
                  },
                  {
                    key: "status",
                    header: "Result",
                    width: pixel(140),
                    renderCell: (it) => (
                      <Badge
                        variant={it.status === "size_mismatch" ? "warning" : "error"}
                        label={it.status.replace("_", " ")}
                      />
                    ),
                  },
                  {
                    key: "error",
                    header: "Details",
                    width: proportional(1.5, { minWidth: 180 }),
                    renderCell: (it) => (
                      <Text type="supporting" color="secondary">
                        {it.error}
                      </Text>
                    ),
                  },
                ]}
              />
            )}
          </VStack>
        )}

        {data && out && pq && rows && durable && uploads && localCache && memCache && (
          <>
            {s3On ? (
              <>
                <VStack gap={2}>
                  <HStack gap={2} vAlign="center" wrap="wrap">
                    <Heading level={5} accessibilityLevel={3}>
                      S3 storage
                    </Heading>
                    {data.remote.direct_read && <Badge variant="info" label="Direct S3 reads" xstyle={styles.whole} />}
                    <Text type="supporting" color="secondary">
                      Durable outputs recorded as uploaded. Evicting the local cache leaves these totals unchanged.
                    </Text>
                  </HStack>
                  <MetadataList columns="multi">
                    <MetadataListItem label="Recorded in S3">
                      <Text hasTabularNumbers>
                        {fmtDurable(durable.bytes, durable.bytes_complete, durable.unknown_files)} in {files(durable.files)}
                      </Text>
                    </MetadataListItem>
                    <MetadataListItem label="Current outputs">
                      <Text hasTabularNumbers>
                        {fmtDurable(durable.current_bytes, durable.current_bytes_complete)} in {files(durable.current_files)}
                      </Text>
                    </MetadataListItem>
                    <MetadataListItem label="Earlier runs">
                      <Text hasTabularNumbers>
                        {fmtDurable(durable.earlier_bytes, durable.earlier_bytes_complete)} in {files(durable.earlier_files)}
                      </Text>
                    </MetadataListItem>
                    {data.remote.prefix_uri && (
                      <MetadataListItem label="Project prefix">
                        <HStack gap={1} vAlign="center">
                          <Text xstyle={styles.path}>{data.remote.prefix_uri}</Text>
                          <CopyUriButton
                            text={data.remote.prefix_uri}
                            label="Copy project S3 prefix"
                            tooltip={`Copy ${data.remote.prefix_uri}`}
                          />
                        </HStack>
                      </MetadataListItem>
                    )}
                  </MetadataList>
                </VStack>

                <VStack gap={2}>
                  <HStack gap={2} vAlign="center" wrap="wrap">
                    <Heading level={5} accessibilityLevel={3}>
                      Upload status
                    </Heading>
                    <Text type="supporting" color="secondary">
                      Local-only copies after a failed or pending upload are never evicted from disk.
                    </Text>
                  </HStack>
                  <MetadataList columns="multi">
                    <MetadataListItem label="Uploaded">
                      <Text hasTabularNumbers>{files(uploads.uploaded)}</Text>
                    </MetadataListItem>
                    <MetadataListItem label="Pending">
                      <HStack gap={1} vAlign="center">
                        <Text hasTabularNumbers>{files(uploads.pending)}</Text>
                        {uploads.pending > 0 && <Badge variant="warning" label="Waiting" />}
                      </HStack>
                    </MetadataListItem>
                    <MetadataListItem label="Failed">
                      <HStack gap={1} vAlign="center">
                        <Text hasTabularNumbers>{files(uploads.failed)}</Text>
                        {uploads.failed > 0 && <Badge variant="error" label="Action needed" />}
                      </HStack>
                    </MetadataListItem>
                    <MetadataListItem label="Local-only">
                      <Text hasTabularNumbers>{files(uploads.local_only)}</Text>
                    </MetadataListItem>
                    <MetadataListItem label="Unaccounted">
                      <HStack gap={1} vAlign="center">
                        <Text hasTabularNumbers>{files(uploads.unaccounted)}</Text>
                        {uploads.unaccounted > 0 && <Badge variant="error" label="Missing" />}
                      </HStack>
                    </MetadataListItem>
                  </MetadataList>
                  {uploads.attention.length > 0 && (
                    <Table<StorageAttention>
                      data={uploads.attention}
                      columns={narrow ? attentionColumns.filter((c) => c.key !== "state") : attentionColumns}
                      idKey="node"
                      density="compact"
                    />
                  )}
                </VStack>

                <VStack gap={2}>
                  <HStack gap={2} vAlign="center" wrap="wrap">
                    <Heading level={5} accessibilityLevel={3}>
                      Local output cache
                    </Heading>
                    <Text type="supporting" color="secondary">
                      Temporary copies of outputs on this server&apos;s disk. Uploaded copies are swept automatically once idle; local-only copies are kept until uploaded.
                    </Text>
                  </HStack>
                  <MetadataList columns="multi">
                    <MetadataListItem label="On local disk">
                      <Text hasTabularNumbers>
                        {fmtBytes(localCache.bytes)} in {files(localCache.files)}
                      </Text>
                    </MetadataListItem>
                    <MetadataListItem label="Evictable">
                      <Text hasTabularNumbers>
                        {fmtBytes(localCache.evictable_bytes)} in {files(localCache.evictable_files)}
                      </Text>
                    </MetadataListItem>
                    {localCache.grace_seconds != null && (
                      <MetadataListItem label="Auto-cleanup">
                        <Text hasTabularNumbers>
                          Uploaded copies swept after {Math.round(localCache.grace_seconds / 60)} min idle
                        </Text>
                      </MetadataListItem>
                    )}
                    {localCache.pinned_files > 0 && (
                      <MetadataListItem label="Local-only (kept)">
                        <Text hasTabularNumbers>
                          {fmtBytes(localCache.pinned_bytes)} in {files(localCache.pinned_files)}
                        </Text>
                      </MetadataListItem>
                    )}
                  </MetadataList>
                </VStack>

                {showMemory && (
                  <VStack gap={2}>
                    <HStack gap={2} vAlign="center" wrap="wrap">
                      <Heading level={5} accessibilityLevel={3}>
                        In-memory caches
                      </Heading>
                      <Text type="supporting" color="secondary">
                        RAM held by this process for direct S3 reads and small objects; not counted in local disk usage.
                      </Text>
                    </HStack>
                    <MetadataList columns="multi">
                      <MetadataListItem label="DuckDB file cache">
                        <Text hasTabularNumbers>
                          {fmtBytes(memCache.duckdb.bytes)} across {files(memCache.duckdb.files)}
                          {memCache.duckdb.remote_bytes > 0 ? ` (${fmtBytes(memCache.duckdb.remote_bytes)} from S3)` : ""}
                        </Text>
                      </MetadataListItem>
                      <MetadataListItem label="Small object cache">
                        <Text hasTabularNumbers>
                          {fmtBytes(memCache.objects.bytes)} / {fmtBytes(memCache.objects.budget)} ({fmtNum(memCache.objects.entries)} {memCache.objects.entries === 1 ? "item" : "items"})
                        </Text>
                      </MetadataListItem>
                    </MetadataList>
                  </VStack>
                )}

                <VStack gap={2}>
                  <HStack gap={2} vAlign="center" wrap="wrap">
                    <Heading level={5} accessibilityLevel={3}>
                      Other local files
                    </Heading>
                    <Text type="supporting" color="secondary">
                      Local disk outside the output cache: extracted parts, project files, staging and local database.
                    </Text>
                  </HStack>
                  <Table<Place>
                    data={otherPlaces(data)}
                    columns={makePlaceColumns(otherTotal)}
                    idKey="key"
                    density="compact"
                  />
                </VStack>
              </>
            ) : (
              <>
                <MetadataList columns="multi">
                  <MetadataListItem label="Primary store">
                    <Text>Local disk, the only copy</Text>
                  </MetadataListItem>
                  <MetadataListItem label="On disk">
                    <Text hasTabularNumbers>{fmtBytes(data.total_bytes)}</Text>
                  </MetadataListItem>
                  <MetadataListItem label="Node outputs">
                    <Text hasTabularNumbers>
                      {fmtBytes(out.bytes)} in {files(out.files)}
                    </Text>
                  </MetadataListItem>
                  <MetadataListItem label="Current outputs">
                    <Text hasTabularNumbers>
                      {fmtBytes(out.current_bytes)} in {files(out.current_files)}
                    </Text>
                  </MetadataListItem>
                  <MetadataListItem label="Parquet compression">
                    <Text hasTabularNumbers>
                      {pq.files ? `${ratio(pq.uncompressed_bytes, pq.compressed_bytes) || "—"} ${pq.codecs.map((c) => c.codec.toLowerCase()).join(", ")}` : "—"}
                    </Text>
                  </MetadataListItem>
                  <MetadataListItem label="Records database">
                    <Text hasTabularNumbers>
                      {data.database.bytes != null ? fmtBytes(data.database.bytes) : data.database.kind === "postgres" ? "Postgres (shared)" : "shared"}
                    </Text>
                  </MetadataListItem>
                </MetadataList>

                {uploads.unaccounted > 0 && (
                  <Banner
                    status="warning"
                    title={`${files(uploads.unaccounted)} missing from disk`}
                    description="Runs recorded these outputs, but they aren't in .exuvia/artifacts any more. Run their nodes again to rebuild them."
                  />
                )}

                <VStack gap={2}>
                  <Heading level={5} accessibilityLevel={3}>
                    Where the space goes
                  </Heading>
                  <Table<Place> data={places(data)} columns={makePlaceColumns(total)} idKey="key" density="compact" />
                </VStack>
              </>
            )}

            <VStack gap={2}>
              <HStack gap={2} vAlign="center" wrap="wrap">
                <Heading level={5} accessibilityLevel={3}>
                  Outputs by node
                </Heading>
                <Text type="supporting" color="secondary">
                  {s3On
                    ? "Durable totals do not double-count cached copies. Open a node to see its files in S3 and which are cached here."
                    : "Largest first. Earlier runs' outputs are counted too."}
                </Text>
              </HStack>
              <Table<StorageNode>
                data={data.nodes}
                columns={s3On ? folded(s3NodeColumns, ["name", "durable", "status"]) : folded(localNodeColumns, ["name", "bytes", "current", "status"])}
                idKey="name"
                density="compact"
                plugins={s3On ? { nodeRows } : undefined}
              />
            </VStack>

            {pq.files > 0 && (
              <VStack gap={2}>
                <Heading level={5} accessibilityLevel={3}>
                  Parquet{s3On ? " (locally cached)" : ""}
                </Heading>
                <MetadataList columns="multi">
                  <MetadataListItem label="Files">
                    <Text hasTabularNumbers>{fmtNum(pq.files)}</Text>
                  </MetadataListItem>
                  <MetadataListItem label="Rows">
                    <Text hasTabularNumbers>{fmtNum(pq.rows)}</Text>
                  </MetadataListItem>
                  <MetadataListItem label="Row groups">
                    <Text hasTabularNumbers>{fmtNum(pq.row_groups)}</Text>
                  </MetadataListItem>
                  <MetadataListItem label="On disk">
                    <Text hasTabularNumbers>{fmtBytes(pq.bytes)}</Text>
                  </MetadataListItem>
                  <MetadataListItem label="Column data">
                    <Text hasTabularNumbers>
                      {fmtBytes(pq.uncompressed_bytes)} compressed to {fmtBytes(pq.compressed_bytes)}
                    </Text>
                  </MetadataListItem>
                  <MetadataListItem label="Codecs">
                    <Text hasTabularNumbers>
                      {pq.codecs.map((c) => `${c.codec.toLowerCase()} ${fmtBytes(c.bytes)}`).join(", ") || "—"}
                    </Text>
                  </MetadataListItem>
                </MetadataList>
                {(out.by_kind.json.files > 0 || out.by_kind.multi.files > 0) && (
                  <Text type="supporting" color="secondary">
                    Beside {files(pq.files)} of Parquet: {out.by_kind.json.files ? `${files(out.by_kind.json.files)} of JSON (${fmtBytes(out.by_kind.json.bytes)})` : ""}
                    {out.by_kind.json.files && out.by_kind.multi.files ? " and " : ""}
                    {out.by_kind.multi.files ? `${files(out.by_kind.multi.files)} with several parts (${fmtBytes(out.by_kind.multi.bytes)})` : ""}.
                  </Text>
                )}
              </VStack>
            )}

            {data.partitioned.length > 0 && (
              <VStack gap={2}>
                <HStack gap={2} vAlign="center" wrap="wrap">
                  <Heading level={5} accessibilityLevel={3}>
                    Compaction
                  </Heading>
                  <Text type="supporting" color="secondary">
                    A partitioned output merges its files once it has more than {fmtNum(data.compact_after)} beyond one per year (EXUVIA_COMPACT_AFTER).
                  </Text>
                </HStack>
                <Table<StoragePartitioned>
                  data={data.partitioned}
                  columns={narrow ? compactColumns.filter((c) => c.key === "node" || c.key === "files") : compactColumns}
                  idKey={partKey}
                  density="compact"
                  plugins={{ partRows }}
                />
              </VStack>
            )}

            <RetentionSection onApplied={load} />

            <VStack gap={2}>
              <Heading level={5} accessibilityLevel={3}>
                Records
              </Heading>
              <MetadataList columns="multi">
                <MetadataListItem label="Runs">
                  <Text hasTabularNumbers>{fmtNum(rows.runs)}</Text>
                </MetadataListItem>
                <MetadataListItem label="Code versions">
                  <Text hasTabularNumbers>{fmtNum(rows.code_revisions)}</Text>
                </MetadataListItem>
                <MetadataListItem label="Distinct sources">
                  <Text hasTabularNumbers>{fmtNum(rows.code_blobs)}</Text>
                </MetadataListItem>
                <MetadataListItem label="Agent conversations">
                  <Text hasTabularNumbers>{fmtNum(rows.agent_sessions)}</Text>
                </MetadataListItem>
                {rows.output_files > 0 && (
                  <MetadataListItem label="Partition records">
                    <Text hasTabularNumbers>
                      {fmtNum(rows.output_partitions)} partitions, {files(rows.output_files)}
                    </Text>
                  </MetadataListItem>
                )}
              </MetadataList>
            </VStack>
          </>
        )}
      </div>
    </section>
  );
}

function RetentionSection(props: { onApplied: () => void }) {
  const [ret, setRet] = useState<RetentionResponse | null>(null);
  const [keepVersions, setKeepVersions] = useState("");
  const [maxAgeDays, setMaxAgeDays] = useState("");
  const [preview, setPreview] = useState<RetentionPreview | null>(null);
  const [confirmApply, setConfirmApply] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const loadRet = useCallback(() => {
    api.retention().then(
      (r) => {
        setRet(r);
        setKeepVersions(r.policy.default?.keep_versions != null ? String(r.policy.default.keep_versions) : "");
        setMaxAgeDays(r.policy.default?.max_age_days != null ? String(r.policy.default.max_age_days) : "");
      },
      () => {},
    );
  }, []);

  useEffect(() => {
    loadRet();
  }, [loadRet]);

  const parsedPolicy = () => {
    const kv = keepVersions.trim() ? Number(keepVersions.trim()) : null;
    const mad = maxAgeDays.trim() ? Number(maxAgeDays.trim()) : null;
    if (kv !== null && (!Number.isInteger(kv) || kv < 1)) throw new Error("Keep versions must be an integer >= 1 (or blank to keep all).");
    if (mad !== null && (!Number.isFinite(mad) || mad <= 0)) throw new Error("Max age (days) must be a positive number (or blank).");
    return {
      default: kv === null && mad === null ? null : { keep_versions: kv, max_age_days: mad },
      nodes: ret?.policy.nodes ?? {},
    };
  };

  const runSave = async () => {
    setErr(null);
    setNotice(null);
    setBusy(true);
    try {
      const next = await api.setRetention(parsedPolicy());
      setRet(next);
      setNotice("Retention policy saved.");
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const runPreview = async () => {
    setErr(null);
    setNotice(null);
    setBusy(true);
    try {
      setPreview(await api.previewRetention(parsedPolicy()));
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const runApply = async () => {
    setConfirmApply(false);
    setErr(null);
    setNotice(null);
    setBusy(true);
    try {
      const res = await api.applyRetention(parsedPolicy());
      setPreview(null);
      const reclaimedFiles = res.reclaimed_local + res.reclaimed_remote;
      setNotice(`Expired ${fmtNum(res.expired_runs)} superseded run(s), reclaimed ${fmtBytes(res.reclaimed_bytes)} (${files(reclaimedFiles)}).`);
      loadRet();
      props.onApplied();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (!ret) return null;

  const defRule = ret.policy.default;

  return (
    <VStack gap={3}>
      <VStack gap={1}>
        <Heading level={5} accessibilityLevel={3}>
          Output retention
        </Heading>
        <Text type="supporting" color="secondary">
          Default keeps all outputs forever. Owners can expire superseded outputs while protecting current outputs, pinned timeline posts, in-flight runs, and shared content.
        </Text>
      </VStack>
      {err && <Banner status="error" title={err} />}
      {notice && <Banner status="success" title={notice} />}
      {ret.can_manage ? (
        <VStack gap={2}>
          <HStack gap={2} wrap="wrap" vAlign="end">
            <TextInput
              size="sm"
              label="Keep versions per node/params"
              placeholder="All (forever)"
              value={keepVersions}
              isDisabled={busy}
              onChange={setKeepVersions}
            />
            <TextInput
              size="sm"
              label="Max age (days)"
              placeholder="No limit"
              value={maxAgeDays}
              isDisabled={busy}
              onChange={setMaxAgeDays}
            />
          </HStack>
          <HStack gap={2} wrap="wrap">
            <Button size="sm" label="Save policy" isDisabled={busy} onClick={() => void runSave()} />
            <Button size="sm" variant="secondary" label="Preview expiration" isDisabled={busy} onClick={() => void runPreview()} />
            <Button size="sm" variant="destructive" label="Apply retention" isDisabled={busy} onClick={() => setConfirmApply(true)} />
          </HStack>
        </VStack>
      ) : (
        <Text type="supporting" color="secondary">
          {!defRule || (defRule.keep_versions == null && defRule.max_age_days == null)
            ? "Policy: keep all outputs forever. Only the project owner or a hub admin can change or apply retention."
            : `Policy: keep ${defRule.keep_versions ?? "all"} versions, max age ${defRule.max_age_days ?? "none"} days.`}
        </Text>
      )}

      {preview && (
        <Banner
          status={preview.summary.expiring_runs > 0 ? "warning" : "info"}
          title={
            preview.summary.expiring_runs > 0
              ? `Preview: ${fmtNum(preview.summary.expiring_runs)} superseded run(s) would expire (${fmtBytes(preview.summary.reclaimable_bytes)}, ${files(preview.summary.reclaimable_files)})`
              : "Preview: no superseded outputs match expiration"
          }
          description={`Protected: ${fmtNum(preview.summary.protected_current)} current, ${fmtNum(preview.summary.protected_pinned_posts)} pinned post(s), ${fmtNum(preview.retained_references.in_flight_nodes.length)} in-flight, ${fmtNum(preview.summary.protected_shared_artifacts)} shared artifact(s).`}
        />
      )}

      {ret.audits.length > 0 && (
        <VStack gap={1}>
          <Text type="supporting" weight="medium">
            Recent retention runs
          </Text>
          <List density="compact" hasDividers>
            {ret.audits.slice(0, 5).map((a) => (
              <ListItem
                key={a.id}
                label={`${fmtNum(a.expired_runs)} expired · ${fmtBytes(a.reclaimed_bytes)} reclaimed`}
                description={a.applied_by ? `by ${a.applied_by}` : undefined}
                endContent={
                  <Text type="supporting" color="secondary">
                    {ago(a.applied_at)}
                  </Text>
                }
              />
            ))}
          </List>
        </VStack>
      )}
      <Text type="supporting" color="secondary">
        {ret.limits}
      </Text>
      <AlertDialog
        isOpen={confirmApply}
        onOpenChange={(open) => !open && setConfirmApply(false)}
        title="Apply output retention now?"
        description="Expired superseded outputs will be permanently removed from local and remote storage and will return 410 Gone. Current outputs, pinned timeline posts, and in-flight runs are preserved."
        actionLabel="Expire superseded outputs"
        actionVariant="destructive"
        onAction={() => void runApply()}
      />
    </VStack>
  );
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
  grow: { flexGrow: 1, minWidth: 0 },
  whole: { flexShrink: 0 },
  body: {
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-6"],
    padding: spacingVars["--spacing-4"],
    overflowY: "auto",
    minHeight: 0,
    flexGrow: 1,
  },
  // A path or an error has no spaces to break at: it wraps where it must, so its end (the file's name) is never cut off.
  path: { fontFamily: typographyVars["--font-family-code"], overflowWrap: "anywhere", minWidth: 0 },
  wrap: { overflowWrap: "anywhere" },
});
