import { useEffect, useId, useState, type ReactNode } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { CheckboxInput } from "@astryxdesign/core/CheckboxInput";
import { Code } from "@astryxdesign/core/Code";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { IconButton } from "@astryxdesign/core/IconButton";
import { List, ListItem } from "@astryxdesign/core/List";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";
import { api, type EnvState, type ExternalLinksPolicy, type GraphNode, type PackagesState, type Project, type StorageState } from "./api";
import { GeneralSettings, type GeneralChange } from "./GeneralSettings";
import { useDataSources } from "./DataSources";
import { asker, EnvChangeBanner, requestTitle } from "./EnvDialog";
import { STATUS } from "./PackagesDialog";
import { places } from "./Storage";
import { IconClock, IconClose, IconDisk, IconDoc, IconGear, IconKey, IconLayers, IconLink, IconPackage } from "./icons";
import { StateDot } from "./ui/state";
import { cronWords } from "./cron";
import { failed } from "./toast";
import { fmtBytes, until } from "./util";

/** How many rows of a section the page lists before "Manage…" takes over. */
const SHOWN = 6;

/**
 * The Settings page (`#settings`, the gear in the app bar): what the project
 * is called and is about (its name, description and tags), how it runs and
 * what it keeps. Its packages, data sources, environment, schedule,
 * external links and storage, one section each. What the agent asks for (a
 * package, a secret) is answered here; the whole of a section is its dialog
 * (Packages, Environment) or its own page (Data sources, Schedule, Storage).
 * A viewer, who changes nothing, has no Packages and no Environment.
 */
export function ProjectSettings(props: {
  canEdit: boolean;
  project: Project | null;
  /** Tags the hub's other projects have, to offer. */
  knownTags: string[];
  /** Save the project's name, description or tags. */
  onDescribe: (change: GeneralChange) => Promise<void>;
  pkgs: PackagesState | null;
  onPkgs: (s: PackagesState) => void;
  env: EnvState | null;
  onEnv: (s: EnvState) => void;
  /** Open the Packages dialog. */
  onPackages: () => void;
  /** Open the Environment dialog, on a variable to set when one is named. */
  onEnvironment: (name?: string) => void;
  /** Open Data -> Sources, optionally selecting one source. */
  onSources: (sourceId?: string) => void;
  /** The graph's nodes, for the ones on a schedule. */
  nodes: GraphNode[];
  /** Show the Schedule page. */
  onSchedule: () => void;
  /** Show the Storage page. */
  onStorage: () => void;
  /** Back to what was shown before the page was opened. */
  onClose: () => void;
}) {
  const { canEdit } = props;
  return (
    <section {...stylex.props(styles.page)}>
      <div {...stylex.props(styles.head)}>
        <IconGear />
        <Heading level={4} accessibilityLevel={2}>
          Settings
        </Heading>
        <Text type="supporting" color="secondary" maxLines={1} xstyle={styles.hint}>
          What the project is, how it runs and what it keeps.
        </Text>
        <span {...stylex.props(styles.grow)} />
        <IconButton variant="ghost" size="sm" label="Close the settings" tooltip="Close and go back" icon={<IconClose />} onClick={props.onClose} />
      </div>
      <div {...stylex.props(styles.scroll)}>
        <div {...stylex.props(styles.sections)}>
          {props.project && (
            <Section icon={<IconDoc />} label="General" about="What the project is called and what it is for: how people find it.">
              <GeneralSettings project={props.project} canEdit={canEdit} known={props.knownTags} save={props.onDescribe} />
            </Section>
          )}
          {canEdit && <PackagesSection pkgs={props.pkgs} onPkgs={props.onPkgs} onManage={props.onPackages} />}
          <DataSourcesSection refreshKey={props.env} onOpen={props.onSources} />
          {canEdit && <EnvSection env={props.env} onEnv={props.onEnv} onManage={props.onEnvironment} />}
          <ScheduleSection nodes={props.nodes} onOpen={props.onSchedule} />
          <ExternalCitationsSection />
          <StorageSection onOpen={props.onStorage} />
        </div>
      </div>
    </section>
  );
}

/** A section: its name, what it is and how it stands on the left; what is in it on the right (under it where the page is narrow). */
function Section({ icon, label, about, end, children }: { icon: ReactNode; label: string; about: string; end?: ReactNode; children: ReactNode }) {
  const id = useId();
  return (
    <section {...stylex.props(styles.section)} aria-labelledby={id}>
      <VStack gap={1}>
        <HStack gap={2} vAlign="center">
          {icon}
          <Heading level={5} accessibilityLevel={3} id={id}>
            {label}
          </Heading>
          {end}
        </HStack>
        <Text type="supporting" color="secondary">
          {about}
        </Text>
      </VStack>
      <VStack gap={3} xstyle={styles.body}>
        {children}
      </VStack>
    </section>
  );
}

function PackagesSection({ pkgs, onPkgs, onManage }: { pkgs: PackagesState | null; onPkgs: (s: PackagesState) => void; onManage: () => void }) {
  const [busy, setBusy] = useState<number | null>(null);
  const act = (id: number, call: () => Promise<PackagesState>) => {
    setBusy(id);
    call()
      .then(onPkgs, failed("Couldn't answer the request"))
      .finally(() => setBusy(null));
  };
  const status = pkgs?.status ?? "none";
  const own = (pkgs?.packages ?? []).filter((p) => p.source !== "exuvia");
  const waiting = pkgs?.requests.length ?? 0;
  return (
    <Section
      icon={<IconPackage />}
      label="Packages"
      about="The Python packages this project's nodes import, installed for it alone."
      end={
        waiting ? (
          <Badge variant="info" label={waiting} />
        ) : status === "failed" ? (
          <Badge variant="error" label="Failed" />
        ) : status === "installing" || status === "pending" ? (
          <Badge variant="info" label="Installing" />
        ) : undefined
      }
    >
      <HStack gap={2} vAlign="center" role="status">
        <StateDot state={status === "installing" ? "running" : status} label={STATUS[status]} />
        <Text type="supporting" color="secondary">
          {STATUS[status][0].toUpperCase() + STATUS[status].slice(1)}
          {status === "ready" && pkgs?.installed ? `: ${pkgs.installed} on top of exuvia's own` : ""}
        </Text>
      </HStack>
      {status === "failed" && pkgs?.error && (
        <Text type="supporting" color="secondary" maxLines={4} wordBreak="break-word">
          {pkgs.error}
        </Text>
      )}
      {pkgs?.requests.map((r) => (
        <Banner
          key={r.id}
          status="info"
          title={
            <>
              {asker(r.origin)} asks for <Code>{r.packages.join(", ")}</Code>
            </>
          }
          description={r.reason || undefined}
          endContent={
            <HStack gap={1}>
              <Button size="sm" label="Install" isDisabled={busy !== null} isLoading={busy === r.id} onClick={() => act(r.id, () => api.packagesApprove(r.id))} />
              <Button size="sm" variant="ghost" label="Dismiss" isDisabled={busy !== null} onClick={() => act(r.id, () => api.packagesDismiss(r.id))} />
            </HStack>
          }
        />
      ))}
      {own.length > 0 && (
        <List density="compact" hasDividers>
          {own.slice(0, SHOWN).map((p) => (
            <ListItem
              key={p.requirement}
              label={<Text type="code">{p.name}</Text>}
              endContent={
                <Text type="supporting" color="secondary" hasTabularNumbers>
                  {p.version ?? "not installed"}
                </Text>
              }
            />
          ))}
        </List>
      )}
      <HStack gap={2} vAlign="center">
        <Button size="sm" label="Manage packages" onClick={onManage} />
        {own.length > SHOWN && (
          <Text type="supporting" color="secondary">
            {own.length - SHOWN} more
          </Text>
        )}
      </HStack>
    </Section>
  );
}

function DataSourcesSection({ refreshKey, onOpen }: { refreshKey: unknown; onOpen: (sourceId?: string) => void }) {
  const { sources } = useDataSources(refreshKey);
  const ready = sources.filter((s) => s.state === "ready").length;
  const broken = sources.filter((s) => s.broken).length;
  return (
    <Section
      icon={<IconLayers />}
      label="Data sources"
      about="Public catalogs and connected accounts the nodes can read."
      end={
        broken ? (
          <Badge variant="error" label={broken} />
        ) : sources.length ? (
          <Text type="supporting" color="secondary" hasTabularNumbers>
            {ready}/{sources.length} ready
          </Text>
        ) : undefined
      }
    >
      {sources.length > 0 ? (
        <List density="compact" hasDividers>
          {sources.slice(0, SHOWN).map((s) => (
            <ListItem
              key={s.id}
              onClick={() => onOpen(s.id)}
              startContent={<StateDot state={s.state} label={s.statusLabel} />}
              label={<Text maxLines={1}>{s.name}</Text>}
              endContent={
                <Text type="supporting" color="secondary" maxLines={1}>
                  {s.broken ? "Reconnect" : s.state === "ready" ? "Ready" : "Not set up"}
                </Text>
              }
            />
          ))}
        </List>
      ) : (
        <Text type="supporting" color="secondary">
          Public S3, Hugging Face, BigQuery, Iceberg, and OAuth accounts live under Data.
        </Text>
      )}
      <HStack gap={2} vAlign="center">
        <Button
          size="sm"
          label="Open Data sources"
          tooltip="Browse public catalogs, connect OAuth accounts, and install custom catalogs in the Data tab"
          onClick={() => onOpen()}
        />
        {sources.length > SHOWN && (
          <Text type="supporting" color="secondary">
            {sources.length - SHOWN} more
          </Text>
        )}
      </HStack>
    </Section>
  );
}

function EnvSection({ env, onEnv, onManage }: { env: EnvState | null; onEnv: (s: EnvState) => void; onManage: (name?: string) => void }) {
  const [busy, setBusy] = useState<string | null>(null);
  const dismiss = (name: string) => {
    setBusy(name);
    api
      .dismissEnvRequest(name)
      .then(onEnv, failed("Couldn't dismiss the request"))
      .finally(() => setBusy(null));
  };
  const answer = (key: string, call: () => Promise<EnvState>) => {
    setBusy(key);
    call()
      .then(onEnv, failed("Couldn't answer the proposed change"))
      .finally(() => setBusy(null));
  };
  const vars = env?.variables ?? [];
  const inherited = (env?.inherited ?? []).filter(
    (v) => !v.overridden && !(v.source === "hub" && v.integration),
  ).length;
  const waiting = (env?.requests.length ?? 0) + (env?.changes?.length ?? 0);
  return (
    <Section
      icon={<IconKey />} label="Environment"
      about="API keys, tokens and settings, which nodes read from os.environ." end={waiting ? <Badge variant="info" label={waiting} /> : undefined}
    >
      {env?.requests.map((r) => (
        <Banner
          key={r.name}
          status="info"
          title={requestTitle(r)}
          description={r.reason || undefined}
          endContent={
            <HStack gap={1}>
              <Button size="sm" label="Set it" isDisabled={busy !== null} onClick={() => onManage(r.name)} />
              <Button size="sm" variant="ghost" label="Dismiss" isDisabled={busy !== null} isLoading={busy === r.name} onClick={() => dismiss(r.name)} />
            </HStack>
          }
        />
      ))}
      {env?.changes?.map((c) => (
        <EnvChangeBanner
          key={c.name}
          change={c}
          busy={busy}
          onApprove={() => answer(`approve${c.name}`, () => api.approveEnvChange(c.name, c.value))}
          onDecline={() => answer(`decline${c.name}`, () => api.declineEnvChange(c.name))}
        />
      ))}
      {vars.length > 0 ? (
        <List density="compact" hasDividers>
          {vars.slice(0, SHOWN).map((v) => (
            <ListItem
              key={v.name}
              label={<Text type="code">{v.name}</Text>}
              endContent={
                <Text type="supporting" color="secondary">
                  {v.secret ? "Secret" : "Plain"}
                </Text>
              }
            />
          ))}
        </List>
      ) : (
        <Text type="supporting" color="secondary">
          No variables of the project's own yet.
        </Text>
      )}
      {inherited > 0 && (
        <Text type="supporting" color="secondary">
          {inherited} more from {env?.group ? `the group ${env.group.name} and ` : ""}the hub
        </Text>
      )}
      <HStack gap={2} vAlign="center">
        <Button size="sm" label="Manage variables" onClick={() => onManage()} />
        {vars.length > SHOWN && (
          <Text type="supporting" color="secondary">
            {vars.length - SHOWN} more
          </Text>
        )}
      </HStack>
    </Section>
  );
}

function ScheduleSection({ nodes, onOpen }: { nodes: GraphNode[]; onOpen: () => void }) {
  // Soonest first; paused ones after them.
  const scheduled = nodes
    .filter((n) => n.schedule)
    .sort((a, b) => Number(a.schedule!.paused) - Number(b.schedule!.paused) || (a.schedule!.next ?? Infinity) - (b.schedule!.next ?? Infinity));
  return (
    <Section
      icon={<IconClock />}
      label="Schedule"
      about="The nodes that run by themselves, soonest first."
      end={
        <Text type="supporting" color="secondary" hasTabularNumbers>
          {scheduled.length ? `${scheduled.length} ${scheduled.length === 1 ? "node" : "nodes"}` : "none"}
        </Text>
      }
    >
      {scheduled.length > 0 ? (
        <List density="compact" hasDividers>
          {scheduled.slice(0, SHOWN).map((n) => (
            <ListItem
              key={n.name}
              label={<Text type="code">{n.name}</Text>}
              description={
                <Text type={cronWords(n.schedule!.cron) ? "supporting" : "code"} color="secondary">
                  {cronWords(n.schedule!.cron) ?? n.schedule!.cron}
                </Text>
              }
              endContent={
                <Text type="supporting" color="secondary">
                  {n.schedule!.paused ? "paused" : n.schedule!.next ? until(n.schedule!.next) : ""}
                </Text>
              }
            />
          ))}
        </List>
      ) : (
        <Text type="supporting" color="secondary">
          Nothing runs by itself yet. Give a node a cron: <Code>schedule="0 18 * * 1-5"</Code> in <Code>@exuvia.node</Code>.
        </Text>
      )}
      <HStack gap={2} vAlign="center">
        <Button size="sm" label="Open schedule" tooltip="Every schedule, the upcoming runs and the live nodes" onClick={onOpen} />
        {scheduled.length > SHOWN && (
          <Text type="supporting" color="secondary">
            {scheduled.length - SHOWN} more
          </Text>
        )}
      </HStack>
    </Section>
  );
}

/** How many of the places on disk the page lists, largest first. */
const PLACES = 4;

function StorageSection({ onOpen }: { onOpen: () => void }) {
  const [data, setData] = useState<StorageState | null>(null);
  const [err, setErr] = useState<string | null>(null);
  // Measured when the page is shown; the Storage page measures again, and keeps up with runs.
  useEffect(() => {
    let live = true;
    api.storage().then(
      (s) => live && setData(s),
      (e: Error) => live && setErr(e.message),
    );
    return () => {
      live = false;
    };
  }, []);
  return (
    <Section
      icon={<IconDisk />}
      label="Storage"
      about="What the project keeps on disk, largest first."
      end={
        data ? (
          <Text type="supporting" color="secondary" hasTabularNumbers>
            {fmtBytes(data.total_bytes)}
          </Text>
        ) : undefined
      }
    >
      {err && (
        <Text type="supporting" color="secondary">
          Couldn't measure the project: {err}
        </Text>
      )}
      {data && (
        <List density="compact" hasDividers>
          {places(data)
            .filter((p) => p.bytes > 0)
            .slice(0, PLACES)
            .map((p) => (
              <ListItem
                key={p.key}
                label={p.label}
                endContent={
                  <Text type="supporting" color="secondary" hasTabularNumbers>
                    {fmtBytes(p.bytes)}
                  </Text>
                }
              />
            ))}
        </List>
      )}
      <HStack>
        <Button size="sm" label="Open storage" tooltip="Every node's outputs, the Parquet files and the records" onClick={onOpen} />
      </HStack>
    </Section>
  );
}

function ExternalCitationsSection() {
  const [pol, setPol] = useState<ExternalLinksPolicy | null>(null);
  const [domainsText, setDomainsText] = useState("");
  const [allowDirect, setAllowDirect] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    let live = true;
    api.externalLinks().then(
      (p) => {
        if (!live) return;
        setPol(p);
        setDomainsText(p.domains.join(", "));
        setAllowDirect(p.allow_direct_urls);
      },
      () => {},
    );
    return () => {
      live = false;
    };
  }, []);

  const save = async () => {
    setBusy(true);
    setErr(null);
    setSaved(false);
    try {
      const domains = domainsText
        .split(/[\s,]+/)
        .map((s) => s.trim())
        .filter(Boolean);
      const next = await api.setExternalLinks({ domains, allow_direct_urls: allowDirect });
      setPol(next);
      setDomainsText(next.domains.join(", "));
      setAllowDirect(next.allow_direct_urls);
      setSaved(true);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const hubAllowsAny = pol?.hub_domains.length === 1 && pol.hub_domains[0] === "*";

  return (
    <Section
      icon={<IconLink />}
      label="External links"
      about="The websites a view may open."
      end={
        pol?.domains.length ? (
          <Badge variant="info" label={pol.domains.length} />
        ) : (
          <Text type="supporting" color="secondary">
            Off
          </Text>
        )
      }
    >
      <Text type="supporting" color="secondary">
        Lets views open approved HTTPS websites in a new tab when a reader clicks a link (after confirmation). Does not give views background network access or change what Python nodes can reach.
      </Text>
      {pol && !pol.hub_enabled && (
        <Banner
          status="info"
          title="Disabled on this server"
          description="External links from views are off by default. Set EXUVIA_EXTERNAL_LINK_DOMAINS on the server to a comma-separated list of hosts (e.g. example.org, *.nih.gov), or * to let project owners approve specific public HTTPS domains."
        />
      )}
      {pol?.hub_enabled && (
        <Text type="supporting" color="secondary">
          {hubAllowsAny ? (
            <>
              Server allows any public HTTPS domain (<Code>*</Code>). List the specific domains this project may link to below.
            </>
          ) : (
            <>
              Server allows: <Code>{pol.hub_domains.join(", ")}</Code>
            </>
          )}
        </Text>
      )}
      {err && <Banner status="error" title={err} />}
      {saved && <Banner status="success" title="External link policy saved" />}
      {pol?.can_manage ? (
        <VStack gap={2}>
          <TextInput
            size="sm"
            label="Approved HTTPS domains"
            description="Comma-separated hostnames or *.subdomain patterns. A bare * is only supported on the server variable, not per project."
            placeholder="example.org, *.nih.gov"
            value={domainsText}
            isDisabled={busy || !pol.hub_enabled}
            onChange={setDomainsText}
          />
          <CheckboxInput
            size="sm"
            label="Allow links not in a node output"
            description="By default, a view can only open an exact URL found in a node output it reads. Turn this on to allow any HTTPS URL on the approved domains above."
            value={allowDirect}
            isDisabled={busy || !pol.hub_enabled}
            onChange={setAllowDirect}
          />
          <HStack>
            <Button size="sm" label="Save domains" isDisabled={busy || !pol.hub_enabled} isLoading={busy} onClick={() => void save()} />
          </HStack>
        </VStack>
      ) : (
        <Text type="supporting" color="secondary">
          {pol?.domains.length ? `Approved: ${pol.domains.join(", ")}` : "No approved external domains. Only the project owner can change this."}
        </Text>
      )}
    </Section>
  );
}

const NARROW = "@media (max-width: 1100px)";
/** The page's own width, which the side panel and the hub's nav take from: too narrow for a section's two columns. */
const STACKED = "@container (max-width: 640px)";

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
  hint: { display: { default: "block", [NARROW]: "none" } },
  grow: { flexGrow: 1 },
  scroll: { flexGrow: 1, minHeight: 0, overflowY: "auto", containerType: "inline-size", paddingInline: spacingVars["--spacing-4"] },
  sections: { maxWidth: "960px", marginInline: "auto" },
  section: {
    display: "grid",
    gridTemplateColumns: { default: "260px minmax(0, 1fr)", [STACKED]: "minmax(0, 1fr)" },
    alignItems: "start",
    columnGap: spacingVars["--spacing-8"],
    rowGap: spacingVars["--spacing-3"],
    paddingBlock: spacingVars["--spacing-6"],
    borderBottomWidth: { default: "1px", ":last-child": 0 },
    borderBottomStyle: "solid",
    borderBottomColor: colorVars["--color-border"],
  },
  body: { minWidth: 0 },
});
