import { Suspense, useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, radiusVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { AlertDialog } from "@astryxdesign/core/AlertDialog";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Center } from "@astryxdesign/core/Center";
import { Code } from "@astryxdesign/core/Code";
import { Divider } from "@astryxdesign/core/Divider";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { FileInput } from "@astryxdesign/core/FileInput";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { IconButton } from "@astryxdesign/core/IconButton";
import { Link } from "@astryxdesign/core/Link";
import { List, ListItem } from "@astryxdesign/core/List";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { Selector } from "@astryxdesign/core/Selector";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import { pixel, proportional, Table, type TableColumn } from "@astryxdesign/core/Table";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Tooltip } from "@astryxdesign/core/Tooltip";
import { VStack } from "@astryxdesign/core/VStack";
import { useMediaQuery } from "@astryxdesign/core/hooks";
import {
  about as loadAbout,
  adminApi,
  ApiError,
  hubApi,
  hubEnvApi,
  usersApi,
  type About,
  type AdminSetting,
  type HostAdminLink,
  type HubListing,
  type HubProject,
} from "./api";
import { AppAddressesPanel } from "./AdminApps";
import { AuditPanel } from "./AdminAudit";
import { GitBackupPanel } from "./AdminBackup";
import { IsolationPanel } from "./AdminIsolation";
import { ApiKeysPanel } from "./AdminKeys";
import { AdminIntegrations } from "./Integrations";
import { AdminDatabases, AdminSecrets } from "./Resources";
import { HubStoragePanel } from "./AdminStorage";
import { McpPresetsPanel } from "./AgentMcp";
import { Brand, Mark, useBrandName } from "./Brand";
import { EnvEditor, type EnvClient } from "./EnvDialog";
import { HelpMenu } from "./Help";
import { hostIcon } from "./hostIcons";
import { SearchField } from "./SearchField";
import type { Command } from "./commands";
import { HUB_ORDER, HUB_PLACEHOLDER, hubCommands, LazyCommandMenu, useCommandMenuOpen } from "./hubCommands";
import { HubNav } from "./HubNav";
import { DeleteDialog } from "./Hub";
import { GroupDialog } from "./GroupDialog";
import { adminUrl } from "./hubUrls";
import { matches, SORT_LABEL, sortProjects } from "./projectOrder";
import { SignedInAs, UsersPanel } from "./Me";
import { HostHome } from "./HostLinks";
import { GENERAL_LABEL, ShareDialog } from "./ShareDialog";
import { useColorMode } from "./theme/colorMode";
import { useMe } from "./useMe";
import { ago } from "./util";
import {
  IconActivity,
  IconChevronRight,
  IconClock,
  IconCode,
  IconDisk,
  IconDownload,
  IconFolder,
  IconKey,
  IconLayers,
  IconLock,
  IconMoon,
  IconPlug,
  IconShare,
  IconSliders,
  IconSpark,
  IconSun,
  IconTrash,
  IconUser,
  IconWindow,
} from "./icons";
import { NarrowSection, useNarrowSection, WIDE_SECTION } from "./narrowSection";

/** The admin page's sections, in the order the admin panel's nav lists them. */
export type AdminSection = "overview" | "users" | "audit" | "projects" | "storage" | "keys" | "apps" | "databases" | "variables" | "secrets" | "isolation" | "integrations" | "mcp" | "git" | "backup" | "server";

const SECTIONS: Record<AdminSection, { title: string; about: string; icon: ReactNode }> = {
  overview: { title: "Overview", about: "This hub at a glance: its version, and what is on it.", icon: <IconSpark /> },
  users: { title: "Users", about: "Everyone who has signed in, what each may do, and who is turned away.", icon: <IconUser /> },
  audit: { title: "Audit log", about: "Who changed who can get in, what they can reach and which secrets they use, and what was refused.", icon: <IconClock /> },
  projects: { title: "Projects", about: "Every project and group on the hub, whoever owns it. Open one here to work in it as an admin.", icon: <IconFolder /> },
  storage: {
    title: "Storage",
    about: "What the hub keeps on disk: every project's size, what takes the space, and the disk it is on.",
    icon: <IconDisk />,
  },
  keys: {
    title: "API keys",
    about: "Every data API key on the hub: whose it is, what it reads, and how much it is used.",
    icon: <IconActivity />,
  },
  apps: {
    title: "App addresses",
    about: "Every hostname on the hub that opens a project's view as an app, and what it opens.",
    icon: <IconWindow />,
  },
  databases: {
    title: "Databases",
    about: "The hub keeps the logins and runs the queries of the projects you approve.",
    icon: <IconLayers />,
  },
  secrets: {
    title: "Secrets",
    about: "Keys that only the projects you approve can read, in their nodes' code.",
    icon: <IconKey />,
  },
  isolation: {
    title: "Isolation",
    about: "Projects whose nodes must run on workers of their own, away from the hub and from other projects.",
    icon: <IconLock />,
  },
  integrations: {
    title: "Integrations",
    about: "Outside services, such as Google BigQuery, that project editors sign in to with their own accounts so their nodes can read from them.",
    icon: <IconPlug />,
  },
  variables: {
    title: "Hub variables",
    about: "Every project on the hub gets these in os.environ, unless the project or its group sets the same name.",
    icon: <IconKey />,
  },
  mcp: { title: "MCP servers", about: "Servers anyone can connect to the built-in agent; nobody has one until they do.", icon: <IconPlug /> },
  git: {
    title: "Backup to git",
    about: "Every project's code, backed up to a git repository a while after it changes.",
    icon: <IconCode />,
  },
  backup: { title: "Export and import", about: "Every project with its history and outputs, as one archive.", icon: <IconDownload /> },
  server: {
    title: "Server settings",
    about: "How this server is set up. Environment variables set these when it starts: change one there and restart.",
    icon: <IconSliders />,
  },
};

const isSection = (s: string | null): s is AdminSection => !!s && s in SECTIONS;

/**
 * The hub's admin page, at `/admin`: everything an admin manages for the whole hub, one section at a time
 * (`/admin?section=<id>`). Admin in the hub's left nav opens it; the panel lists its sections in a nav of its own beside the section, and as tabs over it under 1100px. An admin, or the operator
 * (the API token, or a hub nobody signs in to), uses it; anyone else is told it is for admins.
 */
export default function AdminPage() {
  // The admin's own projects, for the hub's nav and the command menu, and every one on the hub, for the sections.
  const [own, setOwn] = useState<HubListing | null>(null);
  const [listing, setListing] = useState<HubListing | null>(null);
  const [err, setErr] = useState<{ status?: number; message: string } | null>(null);
  const [section, setSection] = useState<AdminSection>(() => {
    const s = new URLSearchParams(location.search).get("section");
    if (s === "resources") return "databases"; // where links to the two together went
    return isSection(s) ? s : "overview";
  });
  const [dark, toggleTheme] = useColorMode();
  const who = useMe();
  // Under 1100px (where the workbench stacks) the hub's nav leaves too little room for the panel's own beside the section: tabs instead.
  const tabbed = useMediaQuery("(max-width: 1100px)");
  // The section scrolls on its own, beside the hub's left nav and the panel's nav.
  const scroller = useRef<HTMLDivElement>(null);
  // Whether the section is too narrow for its tables' wide layouts, measured: the navs beside it take a width the viewport doesn't tell.
  const [narrow, setNarrow] = useState<boolean | null>(null);
  const sized = useRef<ResizeObserver | null>(null);
  const measure = useCallback((el: HTMLElement | null) => {
    sized.current?.disconnect();
    sized.current = null;
    if (!el) return;
    sized.current = new ResizeObserver(([e]) => setNarrow(e.contentRect.width < WIDE_SECTION));
    sized.current.observe(el);
  }, []);

  const load = useCallback(
    () =>
      Promise.all([hubApi.projects(), hubApi.allProjects()])
        .then(([mine, every]) => {
          setOwn(mine);
          setListing(every);
          setErr(null);
        })
        .catch((e: Error) => setErr({ status: e instanceof ApiError ? e.status : undefined, message: e.message })),
    [],
  );
  useEffect(() => {
    load();
  }, [load]);
  const brandName = useBrandName();
  useEffect(() => {
    document.title = `${SECTIONS[section].title} · Admin · ${brandName}`;
  }, [section, brandName]);

  const people = !!listing?.sharing?.people && !!who?.user;
  const isAdmin = !!listing?.hub_env?.can_edit || who?.user?.role === "admin";
  const hostAdminLinks = who?.host?.admin_links ?? [];
  const sections: AdminSection[] = [
    "overview",
    ...(who?.user?.role === "admin" ? (["users"] as const) : []),
    "audit",
    "projects",
    "storage",
    "keys",
    "apps",
    ...(listing?.hub_env ? (["variables"] as const) : []),
    "secrets",
    "databases",
    "isolation",
    "integrations",
    ...(listing?.agent_mcp?.can_edit ? (["mcp"] as const) : []),
    "git",
    "backup",
    "server",
  ];
  const shown = sections.includes(section) ? section : "overview";
  const go = (s: AdminSection) => {
    setSection(s);
    const url = new URL(location.href);
    if (s === "overview") url.searchParams.delete("section");
    else url.searchParams.set("section", s);
    history.replaceState(null, "", url);
    scroller.current?.scrollTo({ top: 0 });
  };

  // The command menu (Ctrl/⌘K): the panel's sections, and the hub's projects and groups to go to.
  const [menuOpen, setMenuOpen] = useCommandMenuOpen();
  // Under 900px, where the bars give up their words, the search field is its icon.
  const compact = useMediaQuery("(max-width: 900px)");
  const commands = (): Command[] => {
    const out: Command[] = [
      { id: "theme", label: dark ? "Light theme" : "Dark theme", group: "Actions", icon: dark ? <IconSun /> : <IconMoon />, keywords: ["theme", "dark", "light", "mode"], run: toggleTheme },
    ];
    if (!own) return out;
    if (isAdmin)
      for (const s of sections)
        if (s !== shown) out.push({ id: `section:${s}`, label: SECTIONS[s].title, group: "Go to", detail: "Admin", keywords: ["admin"], icon: SECTIONS[s].icon, run: () => go(s) });
    out.push(...hubCommands(own, { place: { page: "admin" }, isAdmin, host: who?.host }));
    return out;
  };

  let body: ReactNode;
  if (err)
    body =
      err.status === 401 ? (
        <EmptyState
          icon={<Mark size={40} />}
          title="Enter the hub's token first"
          headingLevel={1}
          description="This hub asks for its API token. Enter it on the projects page, then come back."
          actions={<Button variant="primary" label="Go to the projects" href="/" />}
        />
      ) : (
        <Banner role="alert" status="error" title="Couldn't load the hub" description={err.message} endContent={<Button size="sm" label="Try again" onClick={load} />} />
      );
  else if (!listing || who === undefined)
    body = (
      <Center padding={10}>
        <Spinner label="Loading…" />
      </Center>
    );
  else if (!isAdmin)
    body = (
      <EmptyState
        icon={<Mark size={40} />}
        title="For hub admins"
        headingLevel={1}
        description="This page manages the whole hub: its users, variables, MCP servers and settings. Ask an admin if you need something changed here."
        actions={<Button variant="primary" label="Go to the projects" href="/" />}
      />
    );
  else
    body = (
      <main ref={measure} {...stylex.props(styles.main)}>
        <NarrowSection.Provider value={narrow}>
          <VStack gap={6}>
            <VStack gap={1}>
              <Heading level={1}>{SECTIONS[shown].title}</Heading>
              <Text color="secondary">{SECTIONS[shown].about}</Text>
            </VStack>
            {shown === "overview" && <Overview listing={listing} people={people} hostLinks={hostAdminLinks} onGo={go} />}
            {shown === "users" && <UsersPanel self={who?.user?.uid ?? null} />}
            {shown === "audit" && <AuditPanel />}
            {shown === "projects" && <Projects listing={listing} people={people} self={who?.user?.uid ?? null} onChanged={load} />}
            {shown === "storage" && <HubStoragePanel listing={listing} people={people} self={who?.user?.uid ?? null} />}
            {shown === "keys" && <ApiKeysPanel people={people} self={who?.user?.uid ?? null} />}
            {shown === "apps" && <AppAddressesPanel people={people} self={who?.user?.uid ?? null} />}
            {shown === "variables" && <HubVariablesPanel canEdit />}
            {shown === "databases" && <AdminDatabases projects={listing.projects} />}
            {shown === "secrets" && <AdminSecrets projects={listing.projects} />}
            {shown === "isolation" && <IsolationPanel projects={listing.projects} />}
            {shown === "integrations" && <AdminIntegrations />}
            {shown === "mcp" && <McpPresetsPanel />}
            {shown === "git" && <GitBackupPanel />}
            {shown === "backup" && <Backup onRestored={load} />}
            {shown === "server" && <ServerSettings />}
          </VStack>
        </NarrowSection.Provider>
      </main>
    );

  return (
    <div {...stylex.props(styles.page)}>
      <header {...stylex.props(styles.bar)}>
        <Brand home="/">admin</Brand>
        <span {...stylex.props(styles.grow)} />
        <HStack gap={0.5} vAlign="center">
          <HostHome isIconOnly={compact} />
          <SearchField onOpen={() => setMenuOpen(true)} isIconOnly={compact} />
          <HelpMenu onCommands={() => setMenuOpen(true)} />
          <IconButton
            variant="ghost"
            label={dark ? "Light theme" : "Dark theme"}
            tooltip={dark ? "Light theme" : "Dark theme"}
            icon={dark ? <IconSun /> : <IconMoon />}
            onClick={toggleTheme}
          />
          <SignedInAs hub />
        </HStack>
      </header>
      <div {...stylex.props(styles.body)}>
        <HubNav place={{ page: "admin" }} listing={own} onChanged={load} />
        {/* The admin panel: its own nav of sections (tabs on a narrow screen), then the section. */}
        {listing && isAdmin && !tabbed && (
          <nav aria-label="Admin" {...stylex.props(styles.panelNav)}>
            <VStack gap={3}>
              <Heading level={2} xstyle={styles.panelTitle}>
                Admin
              </Heading>
              <List>
                {sections.map((s) => (
                  <ListItem key={s} label={SECTIONS[s].title} startContent={SECTIONS[s].icon} isSelected={s === shown} onClick={() => go(s)} />
                ))}
              </List>
              {hostAdminLinks.length > 0 && (
                <>
                  <Divider />
                  {groupAdminLinks(hostAdminLinks).map(([group, items]) => (
                    <VStack key={group || "__default"} gap={1}>
                      {group && (
                        <Heading level={5} accessibilityLevel={3} color="secondary" xstyle={styles.panelTitle}>
                          {group}
                        </Heading>
                      )}
                      <List>
                        {items.map((item) => (
                          <ListItem
                            key={item.id}
                            label={item.label}
                            startContent={hostIcon(item.icon)}
                            onClick={() => location.assign(item.href)}
                          />
                        ))}
                      </List>
                    </VStack>
                  ))}
                </>
              )}
            </VStack>
          </nav>
        )}
        <div ref={scroller} {...stylex.props(styles.scroll)}>
          {listing && isAdmin && tabbed && (
            <TabList role="tablist" value={shown} onChange={(s) => go(s as AdminSection)} hasDivider overflow="scroll">
              {sections.map((s) => (
                <Tab key={s} value={s} label={SECTIONS[s].title} />
              ))}
            </TabList>
          )}
          {body}
        </div>
      </div>
      {menuOpen && (
        <Suspense fallback={null}>
          <LazyCommandMenu isOpen onOpenChange={setMenuOpen} commands={commands} order={HUB_ORDER} placeholder={HUB_PLACEHOLDER} />
        </Suspense>
      )}
    </div>
  );
}

/** Group host-configured admin links by their optional `group` label, preserving order. */
function groupAdminLinks(links: HostAdminLink[]): [string, HostAdminLink[]][] {
  const byGroup = new Map<string, HostAdminLink[]>();
  for (const item of links) {
    const key = item.group ?? "";
    const bucket = byGroup.get(key);
    if (bucket) bucket.push(item);
    else byGroup.set(key, [item]);
  }
  return [...byGroup.entries()];
}

/** The hub at a glance: its version (and a newer one, when there is), then a row per thing on it, each opening its section. */
function Overview(props: { listing: HubListing; people: boolean; hostLinks: HostAdminLink[]; onGo: (s: AdminSection) => void }) {
  const { listing } = props;
  const [info, setInfo] = useState<About | null>(null);
  const [users, setUsers] = useState<number | null>(null);
  const [busy, setBusy] = useState<boolean | null>(null);
  useEffect(() => {
    loadAbout()
      .then(setInfo)
      .catch(() => setInfo(null));
    adminApi
      .state()
      .then((s) => setBusy(s.busy))
      .catch(() => setBusy(null));
    if (props.people)
      usersApi
        .list()
        .then((u) => setUsers(u.filter((x) => !x.disabled).length))
        .catch(() => setUsers(null));
  }, [props.people]);

  const owners = new Set(listing.projects.map((p) => p.owner?.id).filter(Boolean)).size;
  const rows: { label: string; value: ReactNode; about: string; section?: AdminSection }[] = [
    {
      label: "Projects",
      value: listing.projects.length,
      about: props.people ? `Owned by ${owners} ${owners === 1 ? "person" : "people"}` : "Everyone who gets in can open every one",
      section: "projects",
    },
    ...(props.people
      ? [{ label: "Users", value: users ?? "…", about: "Signed in at least once and not disabled", section: "users" as const }]
      : []),
    { label: "Groups", value: listing.groups?.length ?? 0, about: "Folders of projects that share variables", section: "projects" },
    ...(listing.hub_env
      ? [{ label: "Hub variables", value: listing.hub_env.variables, about: "Every project gets them", section: "variables" as const }]
      : []),
    ...(listing.agent_mcp
      ? [{ label: "MCP servers on offer", value: listing.agent_mcp.presets, about: "For anyone to connect to the agent", section: "mcp" as const }]
      : []),
    {
      label: "Right now",
      value: busy === null ? "…" : busy ? "busy" : "idle",
      about: busy ? "Runs, backfills or agent turns are in flight" : "Nothing is running",
    },
  ];

  return (
    <VStack gap={6}>
      {info?.update === "available" && (
        <Banner
          status="info"
          title={`exuvia ${info.latest} is out (this hub runs ${info.version})`}
          description={info.upgrade ? `Update with: ${info.upgrade}` : "Deploy the new image to update."}
          endContent={info.changes_url ? <Button size="sm" label="What's new" href={info.changes_url} target="_blank" /> : undefined}
        />
      )}
      <div {...stylex.props(styles.panel)}>
        <List hasDividers edge="flush">
          <ListItem
            label={<Text weight="semibold">Version</Text>}
            description={info ? installLine(info) : "…"}
            endContent={
              <HStack gap={2} vAlign="center">
                <Text hasTabularNumbers weight="semibold">
                  {info?.version ?? "…"}
                </Text>
                <span {...stylex.props(styles.chevron, styles.hidden)}>
                  <IconChevronRight />
                </span>
              </HStack>
            }
          />
          {rows.map((r) => (
            <ListItem
              key={r.label}
              label={<Text weight="semibold">{r.label}</Text>}
              description={r.about}
              onClick={r.section ? () => props.onGo(r.section!) : undefined}
              endContent={
                <HStack gap={2} vAlign="center">
                  <Text hasTabularNumbers weight="semibold">
                    {r.value}
                  </Text>
                  {/* A row that opens its section says so; the others keep the space, so the numbers line up. */}
                  <span {...stylex.props(styles.chevron, !r.section && styles.hidden)}>
                    <IconChevronRight />
                  </span>
                </HStack>
              }
            />
          ))}
        </List>
      </div>
      {props.hostLinks.length > 0 && (
        <VStack gap={4}>
          {groupAdminLinks(props.hostLinks).map(([group, items]) => (
            <VStack key={group || "__default"} gap={2}>
              <Heading level={2}>{group || "Tools"}</Heading>
              <div {...stylex.props(styles.panel)}>
                <List hasDividers edge="flush">
                  {items.map((item) => (
                    <ListItem
                      key={item.id}
                      label={<Text weight="semibold">{item.label}</Text>}
                      description={item.description ?? undefined}
                      startContent={hostIcon(item.icon)}
                      onClick={() => location.assign(item.href)}
                      endContent={
                        <span {...stylex.props(styles.chevron)}>
                          <IconChevronRight />
                        </span>
                      }
                    />
                  ))}
                </List>
              </div>
            </VStack>
          ))}
        </VStack>
      )}
    </VStack>
  );
}

const installLine = (a: About) => {
  const how = a.deployed ? "Deployed image" : `Installed with ${a.install}`;
  const state =
    a.update === "current" ? "up to date" : a.update === "available" ? `${a.latest} is out` : a.update === "error" ? "couldn't check for updates" : null;
  return state ? `${how} · ${state}` : how;
};

/** A project as a table row: Astryx's Table takes a record, which an interface is not. */
type ProjectRow = Pick<HubProject, keyof HubProject>;

/** Which projects the table shows. */
type Which = "all" | "requests" | "unowned";

/**
 * Every project on the hub in a table: whose it is, how big, where it is and who else gets in, with Open, Share and Delete;
 * then every group. It is where an admin reaches what isn't theirs, so it is searched (`?q=` opens it on a search) and sorted.
 */
function Projects(props: { listing: HubListing; people: boolean; self: string | null; onChanged: () => void }) {
  const [typed, setTyped] = useState(() => new URLSearchParams(location.search).get("q") ?? "");
  const [which, setWhich] = useState<Which>("all");
  const [sort, setSort] = useState<"changed" | "name">("changed");
  const [group, setGroup] = useState<string | null>(null);
  const [sharing, setSharing] = useState<HubProject | null>(null);
  const [deleting, setDeleting] = useState<HubProject | null>(null);
  const every = props.listing.projects;
  const groups = props.listing.groups ?? [];
  const asked = every.filter((p) => p.requests);
  const unowned = every.filter((p) => !p.owner);
  const projects = sortProjects((which === "requests" ? asked : which === "unowned" ? unowned : every).filter((p) => matches(p, typed)), sort);
  const shares = !!props.listing.sharing;
  // In a narrow section who else gets in goes under the owner, so the table fits without scrolling sideways.
  const narrow = useNarrowSection();
  const access = (p: ProjectRow) => (p.general === "private" ? (p.shared ? "shared" : "private") : p.general ? `can ${p.general}` : "");

  const columns: TableColumn<ProjectRow>[] = [
    {
      key: "name",
      header: "Project",
      width: proportional(1.4, { minWidth: narrow ? 140 : 160 }),
      renderCell: (p) => (
        <VStack gap={0}>
          <HStack gap={2} vAlign="center">
            <Link href={adminUrl(p.id)} maxLines={1}>
              {p.name}
            </Link>
            {p.requests ? (
              <Tooltip content="People asking for access: open Share to answer">
                <Badge variant="info" label={`${p.requests} request${p.requests === 1 ? "" : "s"}`} />
              </Tooltip>
            ) : null}
          </HStack>
          <Text type="supporting" color="secondary" maxLines={1}>
            {p.id} · {p.nodes} node{p.nodes === 1 ? "" : "s"}
            {p.group ? ` · in ${p.group.name}` : ""}
          </Text>
        </VStack>
      ),
    },
    ...(props.people
      ? [
          {
            key: "owner",
            header: "Owner",
            width: proportional(1, { minWidth: narrow ? 100 : 110 }),
            renderCell: (p: ProjectRow) => (
              <VStack gap={0}>
                <Text color={p.owner ? undefined : "secondary"} maxLines={1}>
                  {p.owner ? (p.owner.id === props.self ? `${p.owner.name} (you)` : p.owner.name) : "nobody"}
                </Text>
                {narrow && access(p) && (
                  <Tooltip content={p.general ? GENERAL_LABEL[p.general] : ""} isEnabled={!!p.general}>
                    <Text type="supporting" color="secondary" maxLines={1}>
                      {access(p)}
                    </Text>
                  </Tooltip>
                )}
              </VStack>
            ),
          },
          ...(narrow
            ? []
            : [
                {
                  key: "general",
                  header: "Everyone else",
                  width: pixel(130),
                  renderCell: (p: ProjectRow) => (
                    <Tooltip content={p.general ? GENERAL_LABEL[p.general] : ""} isEnabled={!!p.general}>
                      <Text color="secondary" maxLines={1}>
                        {access(p)}
                      </Text>
                    </Tooltip>
                  ),
                },
              ]),
        ]
      : []),
    {
      key: "changed_at",
      header: "Changed",
      width: pixel(96),
      renderCell: (p) => (
        <Text color="secondary" hasTabularNumbers>
          {ago(p.changed_at) || "—"}
        </Text>
      ),
    },
    {
      key: "id",
      header: "",
      width: pixel(shares ? 156 : 120),
      align: "end",
      renderCell: (p) => (
        <HStack gap={1} hAlign="end">
          <Button size="sm" variant="ghost" label="Open" tooltip={`Open ${p.name} as an admin`} href={adminUrl(p.id)} />
          {shares && (
            <IconButton size="sm" variant="ghost" label={`Share ${p.name}`} tooltip="Share" icon={<IconShare />} onClick={() => setSharing(p)} />
          )}
          <IconButton size="sm" variant="ghost" label={`Delete ${p.name}`} tooltip="Delete" icon={<IconTrash />} onClick={() => setDeleting(p)} />
        </HStack>
      ),
    },
  ];

  return (
    <VStack gap={4}>
      {every.length > 0 && (
        <HStack gap={2} vAlign="center" wrap="wrap">
          <div {...stylex.props(styles.find)}>
            <TextInput
              label="Find a project"
              isLabelHidden
              size="sm"
              placeholder={props.people ? "Name, id, group or owner" : "Name, id or group"}
              hasSpellCheck={false}
              value={typed}
              onChange={setTyped}
            />
          </div>
          {props.people && (
            <SegmentedControl label="Which projects" size="sm" value={which} onChange={(w) => setWhich(w as Which)}>
              <SegmentedControlItem value="all" label={`All ${every.length}`} />
              <SegmentedControlItem value="requests" label={`Asked for ${asked.length}`} />
              <SegmentedControlItem value="unowned" label={`No owner ${unowned.length}`} />
            </SegmentedControl>
          )}
          <span {...stylex.props(styles.grow)} />
          <Selector
            label="Sort by"
            isLabelHidden
            size="sm"
            variant="ghost"
            value={sort}
            onChange={(v) => (v === "changed" || v === "name") && setSort(v)}
            renderValue={(o) => `Sort: ${o.label}`}
            options={[
              { value: "changed", label: SORT_LABEL.changed },
              { value: "name", label: SORT_LABEL.name },
            ]}
          />
        </HStack>
      )}
      {every.length === 0 ? (
        <Text color="secondary">No projects yet. They are created on the projects page.</Text>
      ) : projects.length === 0 ? (
        <Text color="secondary">
          {typed ? `No project matches "${typed}".` : which === "requests" ? "Nobody is waiting for access." : "Every project has an owner."}
        </Text>
      ) : (
        <Table<ProjectRow> data={projects} columns={columns} idKey="id" density="compact" textOverflow="truncate" xstyle={styles.table} />
      )}
      {sharing && (
        <ShareDialog
          project={sharing.id}
          name={sharing.name}
          self={props.self}
          onClose={() => setSharing(null)}
          onChanged={props.onChanged}
        />
      )}
      {deleting && (
        <DeleteDialog
          project={deleting}
          onClose={() => setDeleting(null)}
          onDeleted={() => {
            setDeleting(null);
            props.onChanged();
          }}
        />
      )}
      {groups.length > 0 && (
        <VStack gap={2}>
          <Heading level={2}>Groups</Heading>
          <div {...stylex.props(styles.panel)}>
            <List hasDividers edge="flush">
              {groups.map((g) => (
                <ListItem
                  key={g.id}
                  onClick={() => setGroup(g.id)}
                  startContent={<IconFolder />}
                  label={<Text weight="semibold">{g.name}</Text>}
                  description={[
                    ...(props.people ? [g.owner ? `${g.owner.name}'s` : "no owner"] : []),
                    `${g.projects} project${g.projects === 1 ? "" : "s"}`,
                    `${g.variables} variable${g.variables === 1 ? "" : "s"}`,
                  ].join(" · ")}
                />
              ))}
            </List>
          </div>
        </VStack>
      )}
      {group && (
        <GroupDialog gid={group} self={props.self} projects={every} ownsProject={() => true} onClose={() => setGroup(null)} onChanged={props.onChanged} />
      )}
    </VStack>
  );
}

/** Download an export of every project, or restore one: what is in the archive replaces same-named projects. */
function Backup(props: { onRestored: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<string[] | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const restore = async () => {
    if (!file) return;
    setBusy(true);
    setErr(null);
    setDone(null);
    try {
      const r = await adminApi.importHub(file);
      setDone(r.projects);
      setFile(null);
      props.onRestored();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <VStack gap={8}>
      <VStack gap={3}>
        <Heading level={2}>Export</Heading>
        <Text color="secondary">
          One .tar.gz with every project's code, run history and outputs, the user list, sharing and groups. Outputs already in a remote
          artifact store stay there. With <Code>EXUVIA_SECRETS_KEY</Code> set, secrets stay encrypted and the key is not in it; without it,
          each project's own key goes along, so keep the archive as safe as the hub.
        </Text>
        <HStack>
          <Button variant="primary" label="Download an export" icon={<IconDownload />} href={adminApi.exportUrl} />
        </HStack>
      </VStack>
      <VStack gap={3}>
        <Heading level={2}>Import</Heading>
        <Text color="secondary">
          Restore projects from an export. Each project in the archive replaces the one of the same name here, history and all; projects
          not in it are left alone.
        </Text>
        {err && <Banner role="alert" status="error" title={err} />}
        {done && (
          <Banner
            status="success"
            title={done.length ? `Restored ${done.length} project${done.length === 1 ? "" : "s"}` : "The archive had no projects"}
            description={done.join(", ") || undefined}
          />
        )}
        <FileInput
          label="Export archive"
          placeholder="Choose a .tar.gz"
          accept=".gz,.tgz,application/gzip"
          value={file}
          onChange={(f) => setFile(Array.isArray(f) ? (f[0] ?? null) : f)}
        />
        <HStack>
          <Button label={busy ? "Importing…" : "Import"} isDisabled={!file || busy} onClick={() => setConfirming(true)} />
        </HStack>
      </VStack>
      <AlertDialog
        isOpen={confirming}
        onOpenChange={(open) => {
          if (!open) setConfirming(false);
        }}
        title="Replace projects from this archive?"
        description="Every project in it replaces the one of the same name on this hub, with its history and outputs. This can't be undone; download an export first if you may want them back."
        actionLabel="Import"
        actionVariant="destructive"
        onAction={() => {
          setConfirming(false);
          restore();
        }}
      />
    </VStack>
  );
}

/** A setting as a table row: Astryx's Table takes a record, which an interface is not. */
type SettingRow = Pick<AdminSetting, keyof AdminSetting> & { id: string };

/** The server's setup (exuvia/admin.py), group by group: read-only, with the variable that sets each. */
function ServerSettings() {
  const [groups, setGroups] = useState<{ title: string; items: AdminSetting[] }[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  // In a narrow section the variable goes under the setting's name, so the table fits without scrolling sideways.
  const narrow = useNarrowSection();
  useEffect(() => {
    adminApi
      .settings()
      .then((r) => setGroups(r.groups))
      .catch((e: Error) => setErr(e.message));
  }, []);

  const columns: TableColumn<SettingRow>[] = [
    {
      key: "label",
      header: "Setting",
      width: proportional(1, { minWidth: narrow ? 120 : 150 }),
      renderCell: (r) => (
        <VStack gap={0.5}>
          <Tooltip content={r.note ?? ""} isEnabled={!!r.note}>
            <Text weight="medium" maxLines={2}>
              {r.label}
            </Text>
          </Tooltip>
          {narrow && r.env && (
            <Text type="supporting" color="secondary" xstyle={styles.breakAnywhere}>
              {r.env}
            </Text>
          )}
        </VStack>
      ),
    },
    {
      key: "value",
      header: "Value",
      width: proportional(1.3, { minWidth: narrow ? 120 : 150 }),
      renderCell: (r) => (
        <Text color={r.set ? undefined : "secondary"} maxLines={3}>
          {r.value}
          {r.set ? "" : " (default)"}
        </Text>
      ),
    },
    ...(narrow
      ? []
      : [
          {
            key: "env",
            header: "Variable",
            width: proportional(1.1, { minWidth: 240 }),
            renderCell: (r: SettingRow) => (r.env ? <Code>{r.env}</Code> : null),
          },
        ]),
  ];

  if (err) return <Banner role="alert" status="error" title={err} />;
  if (!groups)
    return (
      <Center padding={6}>
        <Spinner label="Loading…" />
      </Center>
    );
  return (
    <VStack gap={8}>
      <Text type="supporting" color="secondary">
        Secrets (tokens, keys, webhook URLs) show only as set or not set, and addresses without their passwords. Hover a setting for more.
      </Text>
      {groups.map((g) => (
        <VStack key={g.title} gap={3}>
          <Heading level={2}>{g.title}</Heading>
          <Table<SettingRow>
            data={g.items.map((i) => ({ ...i, id: i.env ?? i.label }))}
            columns={columns}
            idKey="id"
            density="compact"
            textOverflow="wrap"
            xstyle={styles.table}
          />
        </VStack>
      ))}
    </VStack>
  );
}

/** The hub's own variables: an admin sets them, everyone else sees their names and plain values. */
export function HubVariablesPanel(props: { canEdit: boolean }) {
  const client: EnvClient = { load: hubEnvApi.env, set: hubEnvApi.setEnv, remove: hubEnvApi.removeEnv };
  return (
    <VStack gap={4}>
      <Banner
        status="warning"
        title="Everyone who can edit any project on this hub can read these secrets"
        description="A node can read anything in os.environ and send it anywhere. Masking secrets as *** in run logs only stops accidents. Put a key here only when everyone on the hub may use it; a key for some people belongs in a group. Runs started from now on use them."
      />
      <EnvEditor
        client={client}
        canEdit={props.canEdit}
        empty={
          props.canEdit
            ? "No variables yet. Every project on the hub gets the ones added here, unless the project or its group sets the same name."
            : "The hub has no variables."
        }
      />
    </VStack>
  );
}

const NARROW = "@media (max-width: 800px)";

const styles = stylex.create({
  // The bar on top, then the hub's left nav, the admin panel's nav and the section, each scrolling on its own.
  // One column as wide as the screen: an `auto` one would grow to the content's widest line (the row of tabs under 1100px) and widen the page.
  page: { display: "grid", gridTemplateColumns: "minmax(0, 1fr)", gridTemplateRows: "auto minmax(0, 1fr)", height: "100dvh" },
  body: { display: "flex", minHeight: 0 },
  scroll: { flexGrow: 1, minWidth: 0, overflowY: "auto" },
  bar: {
    display: "flex",
    alignItems: "center",
    flexShrink: 0,
    gap: { default: spacingVars["--spacing-3"], [NARROW]: spacingVars["--spacing-2"] },
    minWidth: 0,
    paddingBlock: spacingVars["--spacing-2"],
    paddingInline: { default: spacingVars["--spacing-4"], [NARROW]: spacingVars["--spacing-2"] },
    backgroundColor: colorVars["--color-background-surface"],
    borderBottomWidth: "1px",
    borderBottomStyle: "solid",
    borderBottomColor: colorVars["--color-border"],
  },
  grow: { flexGrow: 1 },
  find: { flexBasis: "260px", maxWidth: "100%" },
  // The admin panel's nav: on the page's own background (it is part of the panel, not another bar), its sections in a column.
  panelNav: {
    boxSizing: "border-box",
    flexShrink: 0,
    width: "232px",
    overflowY: "auto",
    paddingBlock: spacingVars["--spacing-8"],
    paddingInline: spacingVars["--spacing-3"],
    borderInlineEndWidth: "1px",
    borderInlineEndStyle: "solid",
    borderInlineEndColor: colorVars["--color-border"],
  },
  // The panel's title lines up with its items' labels.
  panelTitle: { paddingInline: spacingVars["--spacing-3"] },
  main: {
    boxSizing: "border-box",
    flexGrow: 1,
    minWidth: 0,
    maxWidth: "960px",
    paddingInline: { default: spacingVars["--spacing-8"], [NARROW]: spacingVars["--spacing-4"] },
    paddingBlockStart: { default: spacingVars["--spacing-8"], [NARROW]: spacingVars["--spacing-6"] },
    paddingBlockEnd: spacingVars["--spacing-10"],
  },
  // The overview's rows stand on one surface, as the projects page's rows do.
  panel: {
    backgroundColor: colorVars["--color-background-surface"],
    borderWidth: "1px",
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    borderRadius: radiusVars["--radius-container"],
    paddingInline: spacingVars["--spacing-4"],
  },
  table: { minWidth: 0 },
  chevron: { display: "inline-flex", color: colorVars["--color-text-secondary"] },
  hidden: { visibility: "hidden" },
  // A variable name has no spaces to wrap at.
  breakAnywhere: { overflowWrap: "anywhere" },
});
