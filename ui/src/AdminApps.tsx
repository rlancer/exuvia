import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { AlertDialog } from "@astryxdesign/core/AlertDialog";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Center } from "@astryxdesign/core/Center";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { HStack } from "@astryxdesign/core/HStack";
import { IconButton } from "@astryxdesign/core/IconButton";
import { Link } from "@astryxdesign/core/Link";
import { Spinner } from "@astryxdesign/core/Spinner";
import { pixel, proportional, Table, useTableSortable, useTableSortableState, type TableColumn } from "@astryxdesign/core/Table";
import { Text } from "@astryxdesign/core/Text";
import { Tooltip } from "@astryxdesign/core/Tooltip";
import { VStack } from "@astryxdesign/core/VStack";
import { adminApi, appsApi, type AdminApp } from "./api";
import { workbenchUrl } from "./HubNav";
import { IconTrash } from "./icons";
import { notifyError } from "./toast";
import { ago } from "./util";
import { useNarrowSection } from "./narrowSection";

/** An address as a table row: flat, so the table sorts on any column. */
type AppRow = AdminApp & { host: string; opens: string; by: string };

/**
 * The admin page's App addresses section: every hostname on the hub that opens a view as an app
 * (exuvia/apphosts.py), the project and view it opens, and who made it. An address whose view is
 * gone shows nothing, so it says so. An admin can remove any address; projects' owners add them in
 * the Share dialog.
 */
export function AppAddressesPanel(props: { people: boolean; self: string | null }) {
  const [data, setData] = useState<{ domain: string | null; apps: AdminApp[] } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [removing, setRemoving] = useState<AppRow | null>(null);
  const narrow = useNarrowSection();
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);
  const load = useCallback(() => {
    adminApi.apps().then(
      (d) => live.current && (setData(d), setErr(null)),
      (e: Error) => live.current && setErr(e.message),
    );
  }, []);
  useEffect(() => load(), [load]);

  const rows: AppRow[] = useMemo(
    () =>
      (data?.apps ?? []).map((a) => ({
        ...a,
        host: data?.domain ? `${a.name}.${data.domain}` : a.name,
        opens: `${a.project_name ?? a.project} ${a.view}`,
        by: a.created_by ? (a.created_by.id === props.self ? `${a.created_by.name} (you)` : a.created_by.name) : "",
      })),
    [data, props.self],
  );
  const { sortedData, sortConfig } = useTableSortableState<AppRow>({ data: rows, defaultSort: [{ sortKey: "host", direction: "ascending" }] });
  const sortPlugin = useTableSortable<AppRow>(sortConfig);

  const remove = async (a: AppRow) => {
    try {
      await appsApi.remove(a.project, a.name);
      load();
    } catch (e) {
      notifyError(`Couldn't remove ${a.host}`, e);
    }
  };

  if (err && !data)
    return <Banner role="alert" status="error" title="Couldn't load the app addresses" description={err} endContent={<Button size="sm" label="Try again" onClick={load} />} />;
  if (!data)
    return (
      <Center padding={6}>
        <Spinner label="Loading…" />
      </Center>
    );
  if (!data.domain && data.apps.length === 0)
    return (
      <EmptyState
        title="App addresses are off"
        description="Set EXUVIA_APPS_DOMAIN (and EXUVIA_PUBLIC_URL) on the server, and a project's owner can give one of its views a hostname of its own, in the project's Share dialog."
      />
    );

  const missing = rows.filter((a) => a.missing);
  const columns: TableColumn<AppRow>[] = [
    {
      key: "host",
      header: "Address",
      sortable: true,
      width: proportional(1.3, { minWidth: 180 }),
      renderCell: (a) =>
        a.url && !a.missing ? (
          <Link href={a.url} type="code" isExternalLink maxLines={1}>
            {a.host}
          </Link>
        ) : (
          <Text type="code" color="secondary" maxLines={1}>
            {a.host}
          </Text>
        ),
    },
    {
      key: "opens",
      header: "Opens",
      sortable: true,
      width: proportional(1.2, { minWidth: 160 }),
      renderCell: (a) => (
        <HStack gap={2} vAlign="center">
          <VStack gap={0} xstyle={styles.grow}>
            {a.project_name !== null ? (
              <Link href={workbenchUrl(a.project)} maxLines={1}>
                {a.project_name}
              </Link>
            ) : (
              <Text color="secondary" maxLines={1}>
                {a.project}
              </Text>
            )}
            <Text type="supporting" color="secondary" maxLines={1}>
              {a.view}
            </Text>
          </VStack>
          {a.missing && (
            <Tooltip content={a.project_name === null ? "The project is gone" : "The view was renamed or deleted: the address shows nothing"}>
              <Badge variant="warning" label="Missing" xstyle={styles.keep} />
            </Tooltip>
          )}
        </HStack>
      ),
    },
    ...(narrow
      ? []
      : [
          {
            key: "created_at",
            header: "Made",
            sortable: true,
            width: pixel(props.people ? 180 : 104),
            renderCell: (a: AppRow) => (
              <Tooltip content={new Date(a.created_at * 1000).toLocaleString()}>
                <Text type="supporting" color="secondary" maxLines={1} hasTabularNumbers>
                  {props.people && a.by ? `${a.by} · ${ago(a.created_at)}` : ago(a.created_at)}
                </Text>
              </Tooltip>
            ),
          },
        ]),
    {
      key: "name",
      header: "",
      width: pixel(48),
      align: "end",
      renderCell: (a) => (
        <IconButton size="sm" variant="ghost" label={`Remove ${a.host}`} tooltip="Remove" icon={<IconTrash />} onClick={() => setRemoving(a)} />
      ),
    },
  ];

  return (
    <VStack gap={6}>
      <Text type="supporting" color="secondary">
        {data.domain
          ? `Each address opens one view of a project as an app, for whoever can open the project. Projects' owners add them in the project's Share dialog.`
          : "EXUVIA_APPS_DOMAIN isn't set any more, so these addresses open nothing. They work again when it is."}
      </Text>
      {missing.length > 0 && (
        <Banner
          status="warning"
          title={`${missing.length} address${missing.length === 1 ? "" : "es"} open${missing.length === 1 ? "s" : ""} nothing`}
          description={`${missing.map((a) => a.host).join(", ")}: the view was renamed or deleted. Remove the address, or point it at a view again in the project's Share dialog.`}
        />
      )}
      {rows.length === 0 ? (
        <Text color="secondary">No addresses yet.</Text>
      ) : (
        <Table<AppRow>
          data={sortedData}
          columns={columns}
          idKey="name"
          density="compact"
          textOverflow="truncate"
          plugins={{ sort: sortPlugin }}
          xstyle={styles.table}
        />
      )}
      <AlertDialog
        isOpen={!!removing}
        onOpenChange={(open) => {
          if (!open) setRemoving(null);
        }}
        title={removing ? `Remove ${removing.host}?` : "Remove this address?"}
        description="Links to it stop working at once, and someone else's project can take the name. The view itself stays."
        actionLabel="Remove"
        actionVariant="destructive"
        onAction={() => {
          const a = removing;
          setRemoving(null);
          if (a) void remove(a);
        }}
      />
    </VStack>
  );
}

const styles = stylex.create({
  grow: { flexGrow: 1, minWidth: 0 },
  // The badge keeps its word; the project's name beside it is what truncates.
  keep: { flexShrink: 0 },
  table: { minWidth: 0 },
});
