import { Suspense, useCallback, useEffect, useState, type ReactNode } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, radiusVars, sizeVars, spacingVars, typographyVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Center } from "@astryxdesign/core/Center";
import { Code } from "@astryxdesign/core/Code";
import { Divider } from "@astryxdesign/core/Divider";
import { FileInput } from "@astryxdesign/core/FileInput";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { IconButton } from "@astryxdesign/core/IconButton";
import { Link } from "@astryxdesign/core/Link";
import { List, ListItem } from "@astryxdesign/core/List";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { Selector } from "@astryxdesign/core/Selector";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { ToggleButton, ToggleButtonGroup } from "@astryxdesign/core/ToggleButton";
import { Token } from "@astryxdesign/core/Token";
import { Tooltip } from "@astryxdesign/core/Tooltip";
import { VStack } from "@astryxdesign/core/VStack";
import { useMediaQuery } from "@astryxdesign/core/hooks";
import { ApiError, groupApi, hubApi, PROJECT_ID, type GeneralAccess, type HubGroup, type HubListing, type HubProject, type HubWorking, type ImportResult } from "./api";
import { forkNotes } from "./ForkDialog";
import { AgentWorkingBadge } from "./AgentWorking";
import { GroupDialog, GroupNameDialog, ProjectGroupDialog } from "./GroupDialog";
import { notifyError } from "./toast";
import { GENERAL_LABEL, ShareDialog } from "./ShareDialog";
import { ConnectDialog } from "./Connect";
import { DataKeysDialog } from "./DataKeys";
import { HubVariablesPanel } from "./AdminPage";
import { SignedInAs } from "./Me";
import { HostHome, useGeneratedIds } from "./HostLinks";
import { HelpMenu } from "./Help";
import { SearchField } from "./SearchField";
import type { Command } from "./commands";
import { HUB_ORDER, HUB_PLACEHOLDER, hubCommands, LazyCommandMenu, useCommandMenuOpen } from "./hubCommands";
import { useMe } from "./useMe";
import { useColorMode } from "./theme/colorMode";
import { Brand, Mark, useBrandName } from "./Brand";
import { AppDialog } from "./ui/AppDialog";
import { IconFolder, IconKey, IconMoon, IconPencil, IconPlus, IconSearch, IconShare, IconSpark, IconSun, IconTrash, IconTable } from "./icons";
import { HubNav } from "./HubNav";
import { adminProjects, tableUrl, workbenchUrl as workbench } from "./hubUrls";
import { hasTags, tagCounts } from "./projectInfo";
import { isProjectSort, matches, recentWork, SORT_LABEL, sortProjects, type ProjectSort } from "./projectOrder";
import { RenameDialog } from "./RenameDialog";
import { ago } from "./util";
import { WindowedRows, type RowPlace } from "./ui/WindowedRows";

/** A project id from what is typed in the id field: spaces and other characters become `-`. */
export const toProjectId = (s: string) =>
  s
    .replace(/[^A-Za-z0-9_-]+/g, "-")
    .replace(/^[-_]+/, "")
    .slice(0, 64);

/** A list longer than this has a field to find a project in; one with tags has it whatever its length. */
const FIND_OVER = 5;
/** How many tags the page offers to pick from, the most used first. The field finds the rest. */
const TAGS_SHOWN = 12;

/** The id a project name suggests: "Market research" → "market-research". */
export const idFromName = (name: string) => toProjectId(name.trim().toLowerCase()).replace(/[-_]+$/, "");

type Listing = HubListing;

/** Which projects the list shows, on a hub where people sign in. */
type Filter = "all" | "mine" | "shared";

// How often the home page asks which projects an outside agent is working in (GET /api/working).
const WORKING_POLL_MS = 5000;
const ROLE_WORD = { viewer: "can view", editor: "can edit", owner: "can manage it" } as const;

/** The project list's order, kept in this browser. */
const SORT_KEY = "exuvia-hub-sort";
const keptSort = (): ProjectSort => {
  try {
    const s = localStorage.getItem(SORT_KEY);
    return isProjectSort(s) ? s : "used";
  } catch {
    return "used";
  }
};
const keepSort = (s: ProjectSort) => {
  try {
    localStorage.setItem(SORT_KEY, s);
  } catch {
    // Private windows and blocked storage: the order lasts as long as the page.
  }
};

/**
 * The hub's home page, at `/` of `exuvia hub`: every project, with a button
 * to create one and a way to delete one; each opens its workbench at
 * `/p/<id>/`. Without the API token it asks for it.
 *
 * The top bar is the workbench's app bar: where you are, then the hub's own
 * menus. Under it, the hub's left nav (src/HubNav.tsx) and the page, a
 * document that scrolls, one column wide: its title with the one thing to do
 * here (New project, and New group beside it), then the projects as rows
 * and the groups.
 */
export default function Hub() {
  const [listing, setListing] = useState<Listing | null>(null);
  const [needToken, setNeedToken] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  // The New project dialog, and the group it starts in ("" for none).
  // `/?new` (or `/?new=<group id>`), the left nav's New project from another page, opens it at once.
  const [newIn, setNewIn] = useState<string | null>(() => new URLSearchParams(location.search).get("new"));
  const [deleting, setDeleting] = useState<HubProject | null>(null);
  const [sharing, setSharing] = useState<HubProject | null>(null);
  const [renaming, setRenaming] = useState<HubProject | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [sort, setSort] = useState<ProjectSort>(keptSort);
  // What the lists are narrowed to: words, and tags a project must have all of.
  const [typed, setTyped] = useState("");
  const [tags, setTags] = useState<string[]>([]);
  const [connecting, setConnecting] = useState(false);
  const [dataKeys, setDataKeys] = useState(false);
  // The group open on its page: from a row, or `/?group=<id>` (the Environment dialog's link).
  const [openGroup, setOpenGroup] = useState<string | null>(() => new URLSearchParams(location.search).get("group"));
  // `/?newgroup`, the left nav's New group from another page, opens its dialog at once.
  const [newGroup, setNewGroup] = useState(() => new URLSearchParams(location.search).has("newgroup"));
  // `/?env=hub`, the Environment dialog's link to the hub's variables: an admin goes on to the admin
  // page's section for them, anyone else sees them read-only here.
  const [hubEnvOpen, setHubEnvOpen] = useState(() => new URLSearchParams(location.search).get("env") === "hub");
  const [grouping, setGrouping] = useState<HubProject | null>(null);
  // The page's scroller: the project list draws the rows in it (ProjectRows).
  const [scroller, setScroller] = useState<HTMLDivElement | null>(null);
  const [dark, toggleTheme] = useColorMode();
  // Someone signed in reaches Connect agent from their account menu.
  const who = useMe();
  const signedIn = !!who?.user;
  // The bar and the rows give up their words before their controls.
  const compact = useMediaQuery("(max-width: 600px)");

  const load = useCallback(
    () =>
      hubApi
        .projects()
        .then((l) => {
          setListing(l);
          setNeedToken(false);
          setErr(null);
        })
        .catch((e: Error) => {
          if (e instanceof ApiError && e.status === 401) setNeedToken(true);
          else setErr(e.message);
        }),
    [],
  );

  // The projects an outside agent works in now (exuvia/agentwork.py), asked for every few seconds while the page shows.
  const [working, setWorking] = useState<Record<string, HubWorking>>({});
  useEffect(() => {
    const ask = () => {
      if (document.visibilityState === "visible") hubApi.working().then((w) => setWorking(w.working), () => {});
    };
    ask();
    const t = setInterval(ask, WORKING_POLL_MS);
    return () => clearInterval(t);
  }, []);

  useEffect(() => {
    load();
    // Agents add projects and nodes over the API: show them when the tab comes back.
    const onFocus = () => document.visibilityState === "visible" && load();
    document.addEventListener("visibilitychange", onFocus);
    return () => document.removeEventListener("visibilitychange", onFocus);
  }, [load]);

  const all = listing?.projects ?? [];
  // The person's own list, and apart from it what is only open to everyone signed in.
  const named = all.filter((p) => p.named !== false);
  const everyones = all.filter((p) => p.named === false);
  const groups: HubGroup[] = listing?.groups ?? [];
  /** Without sharing everyone owns every project; with it, its owner does. */
  const owns = (p: HubProject) => !listing?.sharing || p.access === "owner";
  /** Whether the Group button shows on a project's row: its owner can add it to a group they edit, a group's editor can take it out. */
  const canGroup = (p: HubProject) => {
    if (owns(p)) return !!p.group || groups.some((g) => g.access !== "viewer");
    return !!p.group && groups.some((g) => g.id === p.group!.id && g.access !== "viewer");
  };
  const showGroup = (gid: string | null) => {
    setOpenGroup(gid);
    const url = new URL(location.href);
    if (gid) url.searchParams.set("group", gid);
    else url.searchParams.delete("group");
    history.replaceState(null, "", url);
  };
  const closeHubEnv = () => {
    setHubEnvOpen(false);
    const url = new URL(location.href);
    url.searchParams.delete("env");
    history.replaceState(null, "", url);
  };
  const hubEnv = listing?.hub_env;
  // An admin, or the operator (the API token, or a hub nobody signs in to): who the admin page is for.
  const isAdmin = !!hubEnv?.can_edit || who?.user?.role === "admin";
  useEffect(() => {
    // The admin panel's old links (`/?admin=<tab>`), and an admin following the hub's variables link: on to the admin page.
    const q = new URLSearchParams(location.search);
    const tab = q.get("admin");
    if (tab) location.replace(`/admin?section=${encodeURIComponent(tab)}`);
    else if (hubEnvOpen && listing && isAdmin) location.replace("/admin?section=variables");
  }, [hubEnvOpen, listing, isAdmin]);
  // The command menu (Ctrl/⌘K): the hub's projects and groups to go to, and what can be started here.
  const [menuOpen, setMenuOpen] = useCommandMenuOpen();
  const commands = (): Command[] => {
    const out: Command[] = [
      { id: "new-project", label: "New project", group: "Actions", icon: <IconPlus />, keywords: ["add", "create"], run: () => setNewIn("") },
      { id: "new-group", label: "New group", group: "Actions", icon: <IconFolder />, keywords: ["add", "create", "folder"], run: () => setNewGroup(true) },
    ];
    if (listing && who !== undefined && !signedIn) {
      out.push({ id: "connect", label: "Connect agent", group: "Actions", icon: <IconSpark />, keywords: ["mcp"], run: () => setConnecting(true) });
      out.push({ id: "data-keys", label: "Data API", group: "Actions", icon: <IconKey />, keywords: ["keys"], run: () => setDataKeys(true) });
    }
    out.push({ id: "theme", label: dark ? "Light theme" : "Dark theme", group: "Actions", icon: dark ? <IconSun /> : <IconMoon />, keywords: ["theme", "dark", "light", "mode"], run: toggleTheme });
    if (listing) out.push(...hubCommands(listing, { place: { page: "home" }, isAdmin, host: who?.host, onGroup: showGroup }));
    return out;
  };
  const uid = who?.user?.uid ?? null;
  // People and roles exist where people sign in; a token hub shares by link only.
  const people = !!listing?.sharing?.people && !!uid;
  const mine = (p: HubProject) => !!uid && p.owner?.id === uid;
  const finding = !!typed.trim() || tags.length > 0;
  const found = (p: HubProject) => matches(p, typed.trim()) && hasTags(p, tags);
  const projects = sortProjects(named.filter((p) => found(p) && (!people || filter === "all" || (filter === "mine") === mine(p))), sort);
  const others = sortProjects(everyones.filter(found), sort);
  // The tags to pick from; a picked one stays, however little used.
  const allTags = tagCounts(all);
  const offeredTags = allTags.filter((t, i) => i < TAGS_SHOWN || tags.includes(t.tag));
  const canFind = all.length > FIND_OVER || allTags.length > 0 || finding;
  // What you created or changed lately, above the list: only when the list has more than that.
  const recent = recentWork(all);
  const showRecent = !finding && recent.length > 0 && all.length > recent.length;
  // What is open to everyone, in its own list: an admin's too, who finds every other project on the admin page.
  const showEveryone = others.length > 0 && (
    <VStack gap={3}>
      <div {...stylex.props(styles.title)}>
        <Heading level={2}>Everyone on this hub</Heading>
        <Text color="secondary" hasTabularNumbers>
          {others.length}
        </Text>
      </div>
      <Text type="supporting" color="secondary">
        Projects their owners opened to everyone who signs in.
      </Text>
      <ProjectRows projects={others} row={(p, place) => row(p, listWhen(p), place)} scroller={scroller} />
    </VStack>
  );
  const toFill = !!listing?.tables?.length && (
    <VStack gap={2}>
      <Heading level={all.length ? 2 : 1}>Tables to fill in</Heading>
      <div {...stylex.props(styles.list)}>
        <List hasDividers density="spacious">
          {listing.tables.map((t) => (
            <ListItem
              key={`${t.project}/${t.table}`}
              href={tableUrl(t.project, t.table)}
              startContent={<IconTable />}
              label={
                <Text weight="semibold" maxLines={1}>
                  {t.table}
                </Text>
              }
              description={`In ${t.project_name}`}
            />
          ))}
        </List>
      </div>
    </VStack>
  );
  const adminHint = isAdmin && people && (
    <Text type="supporting" color="secondary">
      These are the projects you'd see without being an admin. <Link href={adminProjects()}>All of the hub's projects</Link> are on the admin page.
    </Text>
  );
  const canDelete = owns;
  /** Renaming is editing: the name is in the project's exuvia.json. */
  const canRename = (p: HubProject) => !listing?.sharing || p.access === "owner" || p.access === "editor";
  const someDeletable = all.some(canDelete);
  const brandName = useBrandName();
  useEffect(() => {
    document.title = `Projects · ${brandName}`;
  }, [brandName]);
  useEffect(() => {
    // `?new` and `?newgroup` have done their work once the dialog is open: a reload doesn't open it again.
    const url = new URL(location.href);
    if (url.searchParams.has("new") || url.searchParams.has("newgroup")) {
      url.searchParams.delete("new");
      url.searchParams.delete("newgroup");
      history.replaceState(null, "", url);
    }
  }, []);

  /** A row's second line: the id, the size, when (what the list is ordered by), then whose it is and who else can open it. */
  const meta = (p: HubProject, when: string) => {
    const parts: ReactNode[] = [
      <span key="id" {...stylex.props(styles.mono)}>
        {p.id}
      </span>,
      `${p.nodes} node${p.nodes === 1 ? "" : "s"}`,
    ];
    if (when) parts.push(when);
    if (people && p.access) {
      parts.push(mine(p) ? "yours" : p.owner ? `${p.owner.name}'s` : "no owner");
      if (!mine(p)) parts.push(`you ${ROLE_WORD[p.access]}`);
      if (p.general)
        parts.push(
          <Tooltip key="general" content={GENERAL_LABEL[p.general]}>
            <span>{p.general === "private" ? (p.shared ? "shared" : "private") : `everyone can ${p.general}`}</span>
          </Tooltip>,
        );
    }
    if (!people && listing?.sharing && p.shared) parts.push("shared by link");
    if (p.group) parts.push(`in ${p.group.name}`);
    return parts.flatMap((part, i) => (i ? [" · ", part] : [part]));
  };

  /** When, on a row of the list: what its order goes by. */
  const listWhen = (p: HubProject) =>
    sort === "used" ? (p.opened_at ? `you opened it ${ago(p.opened_at)}` : "") : p.changed_at ? `changed ${ago(p.changed_at)}` : "";

  const row = (p: HubProject, when: string, place?: RowPlace) => (
    <ListItem
      key={p.id}
      {...place}
      href={workbench(p.id)}
      label={
        <HStack gap={2} vAlign="center">
          <Text weight="semibold" maxLines={1}>
            {p.name || p.id}
          </Text>
          {p.tags?.slice(0, compact ? 1 : 3).map((t) => <Token key={t} size="sm" label={t} />)}
          {(p.tags?.length ?? 0) > (compact ? 1 : 3) && (
            <Tooltip content={p.tags!.join(", ")}>
              <Text type="supporting" color="secondary" hasTabularNumbers>
                +{p.tags!.length - (compact ? 1 : 3)}
              </Text>
            </Tooltip>
          )}
          {working[p.id] ? <AgentWorkingBadge working={working[p.id]} /> : null}
          {p.requests ? (
            <Tooltip content="People asking for access: open Share to answer">
              <Badge variant="info" label={`${p.requests} request${p.requests === 1 ? "" : "s"}`} />
            </Tooltip>
          ) : null}
        </HStack>
      }
      description={
        // What it is for, from its settings or its README, over the id, size and who has it.
        <VStack gap={0}>
          {p.description ? (
            <Text type="supporting" maxLines={1}>
              {p.description}
            </Text>
          ) : null}
          <Text type="supporting" color="secondary" maxLines={1} hasTruncateTooltip={false}>
            {meta(p, when)}
          </Text>
        </VStack>
      }
      endContent={
        listing?.sharing || canDelete(p) ? (
          <HStack gap={0.5} vAlign="center">
            {canRename(p) && (
              <IconButton
                variant="ghost"
                size="sm"
                label={`Rename ${p.id}`}
                tooltip="Rename: the id and its links stay"
                icon={<IconPencil />}
                onClick={() => setRenaming(p)}
              />
            )}
            {canGroup(p) && (
              <IconButton
                variant="ghost"
                size="sm"
                label={p.group ? `${p.id}'s group: ${p.group.name}` : `Put ${p.id} in a group`}
                tooltip={p.group ? `In ${p.group.name}: move or take out` : "Put in a group: share its variables and access"}
                icon={<IconFolder />}
                onClick={() => setGrouping(p)}
              />
            )}
            {listing?.sharing && (
              <Button
                variant="ghost"
                size="sm"
                label={p.access === "owner" ? "Share" : "Access"}
                icon={<IconShare />}
                isIconOnly={compact}
                tooltip={p.access === "owner" ? `Share ${p.id}` : `Who has access to ${p.id}`}
                onClick={() => setSharing(p)}
              />
            )}
            {canDelete(p) ? (
              <IconButton
                variant="ghost"
                size="sm"
                label={`Delete ${p.id}`}
                tooltip={`Delete ${p.id}`}
                icon={<IconTrash />}
                onClick={() => setDeleting(p)}
              />
            ) : (
              // Keeps Share and Access in one column down the list.
              someDeletable && <span {...stylex.props(styles.slot)} />
            )}
          </HStack>
        ) : undefined
      }
    />
  );

  return (
    <div {...stylex.props(styles.page)}>
      <header {...stylex.props(styles.bar)}>
        <Brand>projects</Brand>
        <span {...stylex.props(styles.grow)} />
        {listing && who !== undefined && !signedIn && (
          <>
            <Button
              label="Connect agent"
              icon={<IconSpark />}
              isIconOnly={compact}
              tooltip="Connect a coding agent to every project on this hub over MCP"
              onClick={() => setConnecting(true)}
            />
            <Button
              label="Data API"
              icon={<IconKey />}
              isIconOnly={compact}
              tooltip="Read-only keys for apps of your own that read this hub's data"
              onClick={() => setDataKeys(true)}
            />
            <Divider orientation="vertical" xstyle={styles.rule} />
          </>
        )}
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
        <HubNav
          place={{ page: "home" }}
          listing={listing}
          onNewProject={setNewIn}
          onNewGroup={() => setNewGroup(true)}
          onChanged={load}
          isLoading={!listing && !err && !needToken}
        />
        <div ref={setScroller} {...stylex.props(styles.scroll)}>
          <main {...stylex.props(styles.main)}>
            {needToken ? (
              <TokenForm />
            ) : err ? (
              <Banner
                role="alert"
                status="error"
                title="Couldn't load the projects"
                description={err}
                endContent={<Button size="sm" label="Try again" onClick={load} />}
              />
            ) : !listing ? (
              <Center padding={8}>
                <Spinner label="Loading…" />
              </Center>
            ) : all.length === 0 && groups.length === 0 && toFill ? (
              // Somebody who is here to fill in a table: that first, and what a project is not at all.
              <VStack gap={4}>
                {toFill}
                <HStack gap={3} vAlign="center" wrap="wrap">
                  <Text color="secondary" xstyle={styles.grow}>
                    No project is yours or shared with you.
                  </Text>
                  <Button label="New project" icon={<IconPlus />} onClick={() => setNewIn("")} />
                </HStack>
              </VStack>
            ) : all.length === 0 && groups.length === 0 ? (
              <EmptyState
                icon={<Mark size={40} />}
                title="No projects yet"
                headingLevel={1}
                description="A project is one graph of Python and SQL nodes, with its own runs, outputs and views."
                actions={
                  <>
                    <Button variant="primary" label="New project" icon={<IconPlus />} onClick={() => setNewIn("")} />
                    <Button label="New group" icon={<IconPlus />} onClick={() => setNewGroup(true)} />
                  </>
                }
              />
            ) : all.length === 0 ? (
              <VStack gap={8}>
                {toFill}
                <EmptyState
                  icon={<Mark size={40} />}
                  title="No projects yet"
                  headingLevel={1}
                  description="A project is one graph of Python and SQL nodes, with its own runs, outputs and views."
                  actions={
                    <>
                      <Button variant="primary" label="New project" icon={<IconPlus />} onClick={() => setNewIn("")} />
                      <Button label="New group" icon={<IconPlus />} onClick={() => setNewGroup(true)} />
                    </>
                  }
                />
                <Groups groups={groups} onOpen={showGroup} people={people} />
                {adminHint}
              </VStack>
            ) : (
              <VStack gap={4}>
                {toFill}
                <HStack gap={3} vAlign="center" wrap="wrap">
                  <div {...stylex.props(styles.title, styles.grow)}>
                    <Heading level={1}>Projects</Heading>
                    <Text color="secondary" hasTabularNumbers>
                      {projects.length}
                    </Text>
                  </div>
                  {/* Under the title where there is no room beside it, whole. */}
                  <HStack gap={3} vAlign="center" xstyle={styles.whole}>
                    <Button label="New group" icon={<IconPlus />} onClick={() => setNewGroup(true)} />
                    <Button variant="primary" label="New project" icon={<IconPlus />} onClick={() => setNewIn("")} />
                  </HStack>
                </HStack>
                {canFind && (
                  <VStack gap={2}>
                    <TextInput
                      label="Find a project"
                      isLabelHidden
                      startIcon={<IconSearch />}
                      placeholder="Find a project or a tag"
                      autoComplete="off"
                      hasClear
                      value={typed}
                      onChange={setTyped}
                    />
                    {offeredTags.length > 0 && (
                      <ToggleButtonGroup type="multiple" label="Tags" size="sm" value={tags} onChange={setTags} xstyle={styles.tags}>
                        {offeredTags.map((t) => (
                          <ToggleButton key={t.tag} value={t.tag} label={t.tag} tooltip={`${t.count} project${t.count === 1 ? "" : "s"}`} />
                        ))}
                      </ToggleButtonGroup>
                    )}
                  </VStack>
                )}
                {showRecent && (
                  <VStack gap={2}>
                    <Heading level={2}>Recently worked on</Heading>
                    <div {...stylex.props(styles.list)}>
                      <List hasDividers density="spacious">
                        {recent.map((p) => row(p, `you changed it ${ago(p.edited_at)}`))}
                      </List>
                    </div>
                  </VStack>
                )}
                <VStack gap={2}>
                  {showRecent && <Heading level={2}>{everyones.length ? "Your projects" : "All projects"}</Heading>}
                  <HStack gap={2} vAlign="center" wrap="wrap">
                    {people && (
                      <SegmentedControl label="Which projects" size="sm" value={filter} onChange={(f) => setFilter(f as Filter)}>
                        <SegmentedControlItem value="all" label="All" />
                        <SegmentedControlItem value="mine" label="Owned by me" />
                        <SegmentedControlItem value="shared" label="Shared with me" />
                      </SegmentedControl>
                    )}
                    <span {...stylex.props(styles.grow)} />
                    <Selector
                      label="Sort by"
                      isLabelHidden
                      size="sm"
                      variant="ghost"
                      value={sort}
                      onChange={(v) => {
                        if (!isProjectSort(v)) return;
                        setSort(v);
                        keepSort(v);
                      }}
                      renderValue={(o) => `Sort: ${o.label}`}
                      options={(Object.keys(SORT_LABEL) as ProjectSort[]).map((value) => ({ value, label: SORT_LABEL[value] }))}
                    />
                  </HStack>
                </VStack>
                {projects.length === 0 ? (
                  <Text color="secondary">{finding ? (others.length ? "None of yours matches." : "No project matches.") : named.length ? "No projects here." : "Nothing of yours yet: what you create or someone shares with you is listed here."}</Text>
                ) : (
                  <ProjectRows projects={projects} row={(p, place) => row(p, listWhen(p), place)} scroller={scroller} />
                )}
                <Groups groups={groups} onOpen={showGroup} people={people} />
                {showEveryone}
                {adminHint}
              </VStack>
            )}
          </main>
        </div>
      </div>

      {newIn !== null && listing && (
        <NewProjectDialog
          templates={listing.templates}
          taken={all.map((p) => p.id)}
          access={people ? listing.sharing!.default_access : null}
          groups={groups.filter((g) => g.access !== "viewer")}
          group={newIn}
          people={people}
          onClose={() => setNewIn(null)}
          onCreated={(id) => location.assign(workbench(id))}
          onImported={load}
        />
      )}
      {connecting && listing && <ConnectDialog auth={listing.auth} onClose={() => setConnecting(false)} />}
      {dataKeys && <DataKeysDialog onClose={() => setDataKeys(false)} />}
      {sharing && (
        <ShareDialog project={sharing.id} name={sharing.name} self={uid} onClose={() => setSharing(null)} onChanged={load} />
      )}
      {hubEnvOpen && listing && !isAdmin && hubEnv && <HubEnvDialog onClose={closeHubEnv} />}
      {openGroup && (
        <GroupDialog
          gid={openGroup}
          self={uid}
          projects={all}
          ownsProject={owns}
          onNewProject={() => setNewIn(openGroup)}
          onClose={() => showGroup(null)}
          onChanged={load}
        />
      )}
      {newGroup && (
        <GroupNameDialog
          title="New group"
          subtitle={people ? "You own it. Its projects share its variables and secrets, and the people you add." : "Its projects share its variables and secrets."}
          action="Create"
          onClose={() => setNewGroup(false)}
          onSubmit={async (name) => {
            try {
              const g = await groupApi.create(name);
              setNewGroup(false);
              await load();
              showGroup(g.id);
              return true;
            } catch (e) {
              notifyError("Couldn't create the group", e);
              return false;
            }
          }}
        />
      )}
      {grouping && listing && (
        <ProjectGroupDialog
          project={grouping}
          groups={groups}
          people={people}
          onClose={() => setGrouping(null)}
          onDone={() => {
            setGrouping(null);
            load();
          }}
        />
      )}
      {renaming && (
        <RenameDialog
          id={renaming.id}
          name={renaming.name || renaming.id}
          save={async (name) => {
            await hubApi.rename(renaming.id, name);
            await load();
          }}
          onClose={() => setRenaming(null)}
        />
      )}
      {deleting && (
        <DeleteDialog
          project={deleting}
          onClose={() => setDeleting(null)}
          onDeleted={() => {
            setDeleting(null);
            load();
          }}
        />
      )}
      {menuOpen && (
        <Suspense fallback={null}>
          <LazyCommandMenu isOpen onOpenChange={setMenuOpen} commands={commands} order={HUB_ORDER} placeholder={HUB_PLACEHOLDER} />
        </Suspense>
      )}
    </div>
  );
}

type RowKind = "plain" | "described";
/** A row's height until one is drawn and measured: without a description under its name, and with one. */
const ROW_GUESS: Record<RowKind, number> = { plain: 65, described: 85 };
const kindOf = (p: HubProject): RowKind => (p.description ? "described" : "plain");

/** The projects as rows, a long list drawn a window at a time in the page's scroller (WindowedRows). */
function ProjectRows(props: { projects: HubProject[]; row: (p: HubProject, place: RowPlace) => ReactNode; scroller: HTMLElement | null }) {
  const { projects, row, scroller } = props;
  return (
    <WindowedRows
      items={projects}
      row={row}
      kindOf={kindOf}
      guess={ROW_GUESS}
      scroller={scroller}
      xstyle={styles.list}
      wrap={(rows) => (
        <List hasDividers density="spacious">
          {rows}
        </List>
      )}
    />
  );
}

const GROUP_ROLE_WORD ={ viewer: "you can view", editor: "you can edit", owner: "yours" } as const;

/**
 * The hub's groups the person has a role on, under the projects: each opens
 * its page (projects, variables, people). Anyone signed in can create one,
 * with New group at the top of the page beside New project.
 */
function Groups(props: { groups: HubGroup[]; people: boolean; onOpen: (gid: string) => void }) {
  const { groups } = props;
  return (
    <VStack gap={3}>
      <HStack gap={3} vAlign="center">
        <div {...stylex.props(styles.title)}>
          <Heading level={2}>Groups</Heading>
          <Text color="secondary" hasTabularNumbers>
            {groups.length}
          </Text>
        </div>
      </HStack>
      <Text type="supporting" color="secondary">
        {props.people
          ? "A group is a folder of projects: they share its environment variables and secrets, and its people get their group role on each of them."
          : "A group is a folder of projects that share its environment variables and secrets."}
      </Text>
      {groups.length > 0 && (
        <div {...stylex.props(styles.list)}>
          <List hasDividers density="spacious">
            {groups.map((g) => (
              <ListItem
                key={g.id}
                onClick={() => props.onOpen(g.id)}
                startContent={<IconFolder />}
                label={
                  <Text weight="semibold" maxLines={1}>
                    {g.name}
                  </Text>
                }
                description={
                  <Text type="supporting" color="secondary" maxLines={1} hasTruncateTooltip={false}>
                    {[
                      `${g.projects} project${g.projects === 1 ? "" : "s"}`,
                      `${g.variables} variable${g.variables === 1 ? "" : "s"}`,
                      ...(props.people ? [g.access === "owner" ? GROUP_ROLE_WORD.owner : GROUP_ROLE_WORD[g.access]] : []),
                    ].join(" · ")}
                  </Text>
                }
              />
            ))}
          </List>
        </div>
      )}
    </VStack>
  );
}

/** The hub's own variables, read-only: what a non-admin sees from a project's Environment dialog. */
function HubEnvDialog(props: { onClose: () => void }) {
  return (
    <AppDialog
      title="Hub variables"
      subtitle="Every project on the hub gets these in os.environ, unless the project or its group sets the same name."
      width={680}
      onClose={props.onClose}
      footer={<Button label="Done" onClick={props.onClose} />}
    >
      <HubVariablesPanel canEdit={false} />
    </AppDialog>
  );
}

/** Asks for the hub's API token, checks it, then has the server keep it in a cookie. */
function TokenForm() {
  const [token, setToken] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null);
    setBusy(true);
    try {
      await hubApi.projects(token.trim());
      // The server answers /?token= with an HttpOnly cookie and a redirect back to /.
      location.assign(`/?token=${encodeURIComponent(token.trim())}`);
    } catch (e) {
      setBusy(false);
      setErr(e instanceof ApiError && e.status === 401 ? "That isn't this hub's token." : (e as Error).message);
    }
  };

  return (
    <Center axis="horizontal">
      <Card width="100%" maxWidth={460} padding={6} elevation="low">
        <form onSubmit={submit}>
          <VStack gap={4}>
            <VStack gap={2} hAlign="center">
              <Mark size={40} />
              <Heading level={2} accessibilityLevel={1} justify="center">
                Sign in to this hub
              </Heading>
              <Text color="secondary" justify="center">
                Enter the hub's API token. This browser keeps it in a cookie, so you only enter it once.
              </Text>
            </VStack>
            <TextInput
              type="password"
              label="API token"
              hasAutoFocus
              autoComplete="current-password"
              value={token}
              onChange={setToken}
              status={err ? { type: "error", message: err } : undefined}
            />
            <Text type="supporting" color="secondary">
              Hub on a private network? Setting <Code>EXUVIA_BROWSER_AUTH=open</Code> on it lets browsers in without the token.
            </Text>
            <HStack hAlign="end">
              <Button type="submit" variant="primary" label="Continue" isDisabled={!token.trim() || busy} />
            </HStack>
          </VStack>
        </form>
      </Card>
    </Center>
  );
}

function NewProjectDialog(props: {
  templates: string[];
  taken: string[];
  /** On a hub where people sign in: the default for who else can open it. */
  access: GeneralAccess | null;
  /** The groups the person can add projects to. */
  groups: HubGroup[];
  /** The group it starts in ("": none), when it is made from a group's page. */
  group: string;
  /** People sign in on this hub (groups have people). */
  people: boolean;
  onClose: () => void;
  onCreated: (id: string) => void;
  /** A project was made from an export and the dialog stays to say what it still needs: the list changed. */
  onImported: () => void;
}) {
  const [name, setName] = useState("");
  const [access, setAccess] = useState<GeneralAccess>(props.access ?? "edit");
  const [id, setId] = useState("");
  const [idEdited, setIdEdited] = useState(false);
  // A hub with one template starts from it: its operator gave that one for new projects.
  const [template, setTemplate] = useState(props.templates.length === 1 ? props.templates[0] : "");
  // Start from: an export .zip (EXPORT), which another hub or a project's code download made.
  const [file, setFile] = useState<File | null>(null);
  const [done, setDone] = useState<ImportResult | null>(null);
  const fromExport = template === EXPORT;
  const [group, setGroup] = useState(props.group);
  const inGroup = props.groups.find((g) => g.id === group) ?? null;
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // EXUVIA_PROJECT_IDS=generated: the server picks the id, so this asks for a name only.
  const generated = useGeneratedIds();

  const finalId = idEdited ? id : idFromName(name);
  // From an export, a name and id may be left out: the server names it after the original.
  const ready = fromExport ? !!file : generated ? !!name.trim() : !!finalId;
  const problem = generated || !finalId
    ? null
    : !PROJECT_ID.test(finalId)
      ? "Ids are up to 64 letters, digits, - or _, starting with a letter or digit."
      : props.taken.includes(finalId)
        ? `There is already a project ${finalId}.`
        : null;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!ready || problem || busy) return;
    setErr(null);
    setBusy(true);
    try {
      if (fromExport && file) {
        const r = await hubApi.importZip(file, {
          id: generated || !finalId ? undefined : finalId,
          name: name.trim() || undefined,
          access: props.access ? access : undefined,
          group: inGroup?.id,
        });
        if (importNotes(r).length) {
          setBusy(false);
          setDone(r);
          props.onImported();
        } else props.onCreated(r.id);
        return;
      }
      const made = await hubApi.create({
        id: generated ? undefined : finalId,
        name: name.trim() || undefined,
        template: template || undefined,
        access: props.access ? access : undefined,
        group: inGroup?.id,
      });
      props.onCreated(made.id);
    } catch (e) {
      setBusy(false);
      setErr((e as Error).message);
    }
  };

  if (done)
    return (
      <AppDialog
        title={`${done.name} is ready`}
        subtitle={`Made from ${done.forked_from.name}${done.forked_from.hub ? ` on ${done.forked_from.hub}` : ""}`}
        onClose={props.onClose}
        footer={<Button variant="primary" label="Open it" onClick={() => props.onCreated(done.id)} />}
      >
        <List hasDividers>
          {importNotes(done).map((note) => (
            <ListItem key={note} label={<Text>{note}</Text>} />
          ))}
        </List>
      </AppDialog>
    );

  return (
    <AppDialog
      title="New project"
      subtitle={props.group && inGroup ? `In ${inGroup.name}` : undefined}
      onClose={props.onClose}
      onSubmit={submit}
      footer={(formId) => (
        <>
          <Button variant="ghost" label="Cancel" onClick={props.onClose} />
          <Button type="submit" form={formId} variant="primary" label={busy && fromExport ? "Importing…" : "Create and open"} isDisabled={!ready || !!problem || busy} />
        </>
      )}
    >
      <VStack gap={4}>
        <TextInput
          label="Name"
          hasAutoFocus
          value={name}
          placeholder={fromExport ? "Copy of the original's name" : "Market research"}
          onChange={setName}
        />
        {!generated && <TextInput
          label="Id"
          description="In its URL: /p/<id>/"
          value={finalId}
          placeholder={fromExport ? "made from its name" : "market-research"}
          hasSpellCheck={false}
          autoCapitalize="off"
          status={problem ? { type: "error", message: problem } : undefined}
          onChange={(v) => {
            setIdEdited(true);
            setId(toProjectId(v));
          }}
        />}
        <Selector
          label="Start from"
          value={template || BLANK}
          onChange={(t) => setTemplate(!t || t === BLANK ? "" : t)}
          options={[
            { value: BLANK, label: "An empty graph" },
            ...props.templates.map((t) => ({ value: t, label: `Template: ${t}` })),
            { value: EXPORT, label: "An export (.zip)", description: "Another hub's export, or a project's code download" },
          ]}
        />
        {fromExport && (
          <FileInput
            label="Export"
            description="Its schedules start paused, and its variables are asked for again by name: an export carries no values."
            placeholder="Choose a .zip"
            accept=".zip,application/zip"
            value={file}
            onChange={(f) => setFile(Array.isArray(f) ? (f[0] ?? null) : f)}
          />
        )}
        {props.access && (
          <Selector
            label="Who else can open it"
            value={access}
            onChange={(g) => g && setAccess(g as GeneralAccess)}
            options={(Object.keys(GENERAL_LABEL) as GeneralAccess[]).map((g) => ({
              value: g,
              label: g === "private" ? "Only me, and people I share it with" : GENERAL_LABEL[g],
            }))}
          />
        )}
        {props.groups.length > 0 && (
          <Selector
            label="Group"
            value={group || BLANK}
            onChange={(g) => setGroup(!g || g === BLANK ? "" : g)}
            description={
              inGroup
                ? `Its runs get ${inGroup.name}'s variables and secrets${props.people ? `, and ${inGroup.name}'s people get their group role on it` : ""}.`
                : undefined
            }
            options={[
              { value: BLANK, label: "No group" },
              ...props.groups.map((g) => ({
                value: g.id,
                label: g.name,
                description: `${g.projects} project${g.projects === 1 ? "" : "s"}, ${g.variables} variable${g.variables === 1 ? "" : "s"}`,
              })),
            ]}
          />
        )}
        {err && <Banner role="alert" status="error" title={err} />}
      </VStack>
    </AppDialog>
  );
}

/** The Start from and Group choice that is none. */
const BLANK = "(empty)";
/** The Start from choice that is an export .zip. */
const EXPORT = "(export)";

/** What a project made from an export still needs, and what a full export could not bring; empty when nothing. */
function importNotes(r: ImportResult): string[] {
  const out = forkNotes(r, undefined, true);
  if (r.missing_outputs?.length)
    out.push(`${r.missing_outputs.length} output${r.missing_outputs.length === 1 ? " was" : "s were"} not in the export: run those nodes again.`);
  if (r.not_shared?.length) out.push(`Not shared with ${r.not_shared.join(", ")}: nobody here has that email.`);
  return out;
}

/**
 * Deleting a project takes its code, runs and outputs with it, so a click is
 * not enough: the button works once the project's id is typed.
 */
export function DeleteDialog(props: { project: HubProject; onClose: () => void; onDeleted: () => void }) {
  const [typed, setTyped] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const { id } = props.project;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (typed !== id || busy) return;
    setErr(null);
    setBusy(true);
    try {
      await hubApi.remove(id);
      props.onDeleted();
    } catch (e) {
      setBusy(false);
      setErr((e as Error).message);
    }
  };

  return (
    <AppDialog
      title={`Delete ${props.project.name || id}?`}
      subtitle="Its code, run history and outputs are deleted. This can't be undone."
      onClose={props.onClose}
      onSubmit={submit}
      footer={(formId) => (
        <>
          <Button variant="ghost" label="Cancel" onClick={props.onClose} />
          <Button type="submit" form={formId} variant="destructive" label="Delete project" isDisabled={typed !== id || busy} />
        </>
      )}
    >
      <VStack gap={4}>
        <TextInput
          label={`Type ${id} to confirm`}
          hasAutoFocus
          hasSpellCheck={false}
          autoCapitalize="off"
          autoComplete="off"
          value={typed}
          onChange={setTyped}
        />
        {err && <Banner role="alert" status="error" title={err} />}
      </VStack>
    </AppDialog>
  );
}

/**
 * The page's frame: the bar is the workbench's app bar (src/App.tsx), and the
 * column under it is as wide as a line of text reads well.
 */
const COMPACT = "@media (max-width: 900px)";

const styles = stylex.create({
  // The bar on top, then the left nav beside the page, which scrolls on its own.
  // One column no wider than the screen: a long row (its id, owner and access on one line) truncates instead of widening the page.
  page: { display: "grid", gridTemplateColumns: "minmax(0, 1fr)", gridTemplateRows: "auto minmax(0, 1fr)", height: "100dvh" },
  body: { display: "flex", minHeight: 0 },
  scroll: { flexGrow: 1, minWidth: 0, overflowY: "auto" },
  bar: {
    display: "flex",
    alignItems: "center",
    flexShrink: 0,
    gap: { default: spacingVars["--spacing-3"], [COMPACT]: spacingVars["--spacing-2"] },
    minWidth: 0,
    paddingBlock: spacingVars["--spacing-2"],
    paddingInline: { default: spacingVars["--spacing-4"], [COMPACT]: spacingVars["--spacing-2"] },
    backgroundColor: colorVars["--color-background-surface"],
    borderBottomWidth: "1px",
    borderBottomStyle: "solid",
    borderBottomColor: colorVars["--color-border"],
  },
  grow: { flexGrow: 1 },
  // The page is a flex column, where the rule's own 100% height comes to nothing: it stretches instead.
  rule: { alignSelf: "stretch", height: "auto", marginBlock: spacingVars["--spacing-1"] },
  main: {
    boxSizing: "border-box",
    width: "100%",
    maxWidth: "760px",
    marginInline: "auto",
    paddingInline: spacingVars["--spacing-4"],
    paddingBlockStart: spacingVars["--spacing-8"],
    paddingBlockEnd: spacingVars["--spacing-10"],
  },
  title: { display: "flex", alignItems: "baseline", gap: spacingVars["--spacing-2"], minWidth: 0 },
  // The rows stand on one surface, as a panel of the workbench does.
  list: {
    overflow: "hidden",
    backgroundColor: colorVars["--color-background-surface"],
    borderWidth: "1px",
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    borderRadius: radiusVars["--radius-container"],
  },
  tags: { flexWrap: "wrap" },
  whole: { flexShrink: 0 },
  slot: { width: sizeVars["--size-element-sm"], flexShrink: 0 },
  mono: { fontFamily: typographyVars["--font-family-code"] },
});
