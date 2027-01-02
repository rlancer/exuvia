import { useCallback, useEffect, useRef, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Center } from "@astryxdesign/core/Center";
import { HStack } from "@astryxdesign/core/HStack";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { Spinner } from "@astryxdesign/core/Spinner";
import { pixel, proportional, Table, type TableColumn } from "@astryxdesign/core/Table";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Tooltip } from "@astryxdesign/core/Tooltip";
import { VStack } from "@astryxdesign/core/VStack";
import { adminApi, type AuditEntry, type AuditFilter } from "./api";
import { IconDownload } from "./icons";
import { ago } from "./util";
import { useNarrowSection } from "./narrowSection";

/** What each action the hub records (`RULES` in exuvia/audit.py) is called; `…` is where what it was done to goes. */
export const ACTIONS: Record<string, string> = {
  sign_in: "Sign in",
  "user.update": "Change the user …",
  "user.link": "Link a sign-in to …",
  "user.unlink": "Unlink a sign-in from …",
  "agent_token.create": "Make an agent token",
  "agent_token.revoke": "Revoke an agent token",
  "data_key.create": "Make a data API key",
  "data_key.update": "Change a data API key",
  "data_key.revoke": "Revoke a data API key",
  "share.update": "Change who can open the project",
  "share.add": "Share the project",
  "share.remove": "Stop sharing the project with …",
  "share_link.create": "Make a share link",
  "share_link.revoke": "Revoke a share link",
  "access.request": "Ask for access",
  "access.approve": "Give … the access they asked for",
  "access.dismiss": "Turn down the request of …",
  "app_access.outputs": "Choose what readers of the app … can read",
  "app_access.set_policy": "Set the data policy of the app …",
  "app_access.remove_policy": "Remove the data policy of the app …",
  "app_access.grant": "Add a reader to the app …",
  "app_access.update": "Change a reader of the app …",
  "app_access.revoke": "Remove a reader from the app …",
  "app_address.set": "Set the app address …",
  "app_address.remove": "Remove the app address …",
  "table_editor.add": "Give a table to fill in",
  "table_editor.update": "Change the tables someone fills in",
  "table_editor.remove": "Take back tables to fill in",
  "publisher.create": "Add a publisher",
  "publisher.update": "Change a publisher",
  "publisher.revoke": "Revoke a publisher",
  "admin_access.open": "Open the project with admin access",
  "group.create": "Make a group",
  "group.update": "Change the group …",
  "group.delete": "Delete the group …",
  "group.add": "Add someone to the group …",
  "group.remove": "Remove someone from the group …",
  "project.group": "Move the project to another group",
  "hub_variable.set": "Set the hub variable …",
  "hub_variable.remove": "Remove the hub variable …",
  "group_variable.set": "Set a variable of the group …",
  "group_variable.remove": "Remove a variable of the group …",
  "variable.set": "Set the variable …",
  "variable.remove": "Remove the variable …",
  "variable.approve": "Approve the variable … the agent asked for",
  "resource.create": "Add a shared secret or database",
  "resource.replace": "Replace the shared …",
  "resource.limit": "Change how many queries run at once on the shared …",
  "resource.delete": "Delete the shared …",
  "resource.grant": "Let the project use the shared …",
  "resource.revoke": "Stop the project using the shared …",
  "resource.dismiss": "Turn down the project's request for the shared …",
  "resource.request": "Ask for the shared …",
  "resource.withdraw": "Take back the request for the shared …",
  "integration.create": "Add an integration",
  "integration.install": "Add an integration from a plugin",
  "integration.update": "Change an integration",
  "integration.delete": "Delete an integration",
  "integration.connect": "Connect an integration",
  "integration.disconnect": "Disconnect an integration",
  "mcp_server.offer": "Offer the MCP server …",
  "mcp_server.remove": "Stop offering the MCP server …",
  "project.create": "Make the project",
  "project.import": "Import the project",
  "project.copy": "Copy the project",
  "project.template": "Apply a template",
  "project.rename": "Rename the project",
  "project.delete": "Delete the project",
  "project.export": "Export the project",
  "project.handoff": "Hand off the project's data",
  "project.action": "Run the project action {target}",
  "hub.export": "Export every project",
  "hub.import": "Import projects into the hub",
  "backup.update": "Change the backup to git",
  "backup.remove": "Disconnect the backup to git",
  "backup.project": "Change the project's backup to git",
  "backup.download": "Download the backup of every project",
  "s3_backup.download": "Download a backup of the whole hub",
  "mirror.update": "Change their code mirror",
  "mirror.remove": "Disconnect their code mirror",
  "mirror.project": "Change the project's code mirror",
  "mirror.download": "Download their projects' history",
  "audit.export": "Download the audit log",
  "isolation.require": "Require isolated workers",
  "isolation.lift": "Stop requiring isolated workers",
  "delegation.authorize": "Let the schedule of … run as them",
  "delegation.revoke": "Stop the schedule of … running as them",
  "delegation.clear_outputs": "Clear private outputs",
  "packages.approve": "Approve packages the agent asked for",
  "external_links.update": "Change which links views can open",
  "retention.update": "Change how long outputs are kept",
  "retention.apply": "Remove outputs past their time",
  "file.erase": "Delete a file for good",
};

/** What an entry did, in words: "Set the variable DB_PASSWORD". An action this page doesn't know is given as the hub names it. */
export function actionLine(e: Pick<AuditEntry, "action" | "target" | "target_name">): string {
  const words = ACTIONS[e.action];
  if (!words) return [e.action, e.target_name ?? e.target].filter(Boolean).join(" ");
  return words.replace("…", () => e.target_name || e.target || "(unnamed)");
}

/** Fields whose name says little, or whose value is an id another field names. */
const LABELS: Record<string, string> = {
  expires_in_days: "days it works",
  env_var: "variable",
  general: "everyone signed in",
  principal: "person",
  allow_direct_urls: "direct links",
};

/** The rest of an entry in words: "user: Grace Hopper, role: editor". An id is given by its name, where the log has one. */
export function detailLine(detail: AuditEntry["detail"]): string {
  return Object.entries(detail)
    .filter(([k]) => !k.endsWith("_name"))
    .map(([k, v]) => {
      const named = detail[`${k}_name`] ?? v;
      if (named && typeof named === "object" && !Array.isArray(named))
        return Object.entries(named)
          .map(([what, on]) => `${LABELS[k] ?? k.replaceAll("_", " ")} can ${what}: ${on ? "yes" : "no"}`)
          .join(", ");
      const said = Array.isArray(named) ? named.join(", ") || "none" : typeof named === "boolean" ? (named ? "yes" : "no") : String(named);
      return `${LABELS[k] ?? k.replaceAll("_", " ")}: ${said}`;
    })
    .join(", ");
}

/** How a request was signed in, where it wasn't the person at the page. */
const VIA: Record<string, string> = { token: "through an agent's token", link: "through a share link", publisher: "through a publisher's token" };

/** How many entries a page of the log has. */
const PAGE = 100;

/**
 * The admin page's Audit log section (exuvia/audit.py): who changed who can get in, what they can reach and
 * which secrets they use, newest first, with what was refused. It is searched on the hub, a page at a time,
 * and what matches downloads as CSV. Nothing here changes an entry.
 */
export function AuditPanel() {
  const [typed, setTyped] = useState("");
  const [q, setQ] = useState("");
  const [which, setWhich] = useState<"all" | "denied">("all");
  const [data, setData] = useState<{ entries: AuditEntry[]; next: string | null; days: number } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const narrow = useNarrowSection();
  // The newest question asked: an answer to an older one is dropped.
  const asked = useRef(0);

  useEffect(() => {
    const t = setTimeout(() => setQ(typed.trim()), 250);
    return () => clearTimeout(t);
  }, [typed]);

  const filter: AuditFilter = { q, outcome: which === "denied" ? "denied" : undefined };
  const load = useCallback(
    (before?: string) => {
      const n = ++asked.current;
      setBusy(true);
      adminApi.audit({ q, outcome: which === "denied" ? "denied" : undefined, before, limit: PAGE }).then(
        (page) => {
          if (n !== asked.current) return;
          setData((was) => (before && was ? { ...page, entries: [...was.entries, ...page.entries] } : page));
          setErr(null);
          setBusy(false);
        },
        (e: Error) => {
          if (n !== asked.current) return;
          setErr(e.message);
          setBusy(false);
        },
      );
    },
    [q, which],
  );
  useEffect(() => {
    load();
    return () => {
      asked.current++;
    };
  }, [load]);

  if (err && !data)
    return <Banner role="alert" status="error" title="Couldn't load the audit log" description={err} endContent={<Button size="sm" label="Try again" onClick={() => load()} />} />;
  if (!data)
    return (
      <Center padding={6}>
        <Spinner label="Loading…" />
      </Center>
    );

  const when = (e: AuditEntry) => (
    <Tooltip content={new Date(e.at * 1000).toLocaleString()}>
      <Text type="supporting" color="secondary" hasTabularNumbers>
        {ago(e.at)}
      </Text>
    </Tooltip>
  );
  const columns: TableColumn<AuditEntry>[] = [
    ...(narrow ? [] : [{ key: "at", header: "When", width: pixel(84), renderCell: when }]),
    ...(narrow
      ? []
      : [
          {
            key: "actor",
            header: "Who",
            width: proportional(1, { minWidth: 120 }),
            renderCell: (e: AuditEntry) => (
              <VStack gap={0}>
                <Text maxLines={1}>{e.actor}</Text>
                {VIA[e.via] && (
                  <Text type="supporting" color="secondary" maxLines={1}>
                    {VIA[e.via]}
                  </Text>
                )}
              </VStack>
            ),
          },
        ]),
    {
      key: "action",
      header: "What",
      width: proportional(2.4, { minWidth: 200 }),
      renderCell: (e) => {
        const more = [narrow ? e.actor : "", narrow ? (e.project ?? "") : "", detailLine(e.detail)].filter(Boolean).join(" · ");
        return (
          <VStack gap={0}>
            <HStack gap={2} vAlign="center">
              <Text weight="medium" maxLines={1}>
                {actionLine(e)}
              </Text>
              {e.outcome === "denied" && <Badge variant="warning" label="Denied" />}
              {e.admin && <Badge variant="neutral" label="As admin" />}
            </HStack>
            {more && (
              <Tooltip content={more}>
                <Text type="supporting" color="secondary" maxLines={1}>
                  {more}
                </Text>
              </Tooltip>
            )}
          </VStack>
        );
      },
    },
    ...(narrow
      ? [{ key: "at", header: "When", width: pixel(76), align: "end" as const, renderCell: when }]
      : [
          {
            key: "project",
            header: "Project",
            width: proportional(1, { minWidth: 110 }),
            renderCell: (e: AuditEntry) => (
              <Text color={e.project ? undefined : "secondary"} maxLines={1}>
                {e.project ?? "the hub"}
              </Text>
            ),
          },
        ]),
  ];

  const filtered = !!q || which === "denied";
  return (
    <VStack gap={4}>
      <Text type="supporting" color="secondary">
        Sign-ins, roles, sharing, groups, credentials, secrets, exports and admin access, with who did it. Entries hold names, never a secret's
        value, and are kept {data.days ? `${data.days} days` : "for good"}. Saves and runs are in each project's own history; reading data isn't logged.
      </Text>
      <HStack gap={2} vAlign="center" wrap="wrap">
        <div {...stylex.props(styles.find)}>
          <TextInput
            label="Search the audit log"
            isLabelHidden
            size="sm"
            placeholder="Person, project, action or name"
            hasSpellCheck={false}
            value={typed}
            onChange={setTyped}
          />
        </div>
        <SegmentedControl label="Which entries" size="sm" value={which} onChange={(w) => setWhich(w as "all" | "denied")}>
          <SegmentedControlItem value="all" label="All" />
          <SegmentedControlItem value="denied" label="Denied" />
        </SegmentedControl>
        <span {...stylex.props(styles.grow)} />
        <Button size="sm" variant="ghost" label="Refresh" isLoading={busy} onClick={() => load()} />
        <Button
          size="sm"
          variant="secondary"
          label="Download CSV"
          tooltip={filtered ? "Every entry that matches" : "Every entry"}
          icon={<IconDownload />}
          href={adminApi.auditExportUrl(filter)}
        />
      </HStack>
      {err && <Banner role="alert" status="error" title={`Couldn't load the audit log: ${err}`} />}
      {data.entries.length === 0 ? (
        <Text color="secondary">{filtered ? "No entry matches." : "Nothing yet. The next sign-in or change of access is the first entry."}</Text>
      ) : (
        <Table<AuditEntry> data={data.entries} columns={columns} idKey="id" density="compact" textOverflow="truncate" xstyle={styles.table} />
      )}
      {data.next && (
        <HStack>
          <Button size="sm" variant="secondary" label="Show older entries" isLoading={busy} onClick={() => load(data.next ?? undefined)} />
        </HStack>
      )}
    </VStack>
  );
}

const styles = stylex.create({
  grow: { flexGrow: 1, minWidth: 0 },
  find: { width: 260, maxWidth: "100%" },
  table: { minWidth: 0 },
});
