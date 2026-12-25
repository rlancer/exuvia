import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, radiusVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Badge } from "@astryxdesign/core/Badge";
import { DropdownMenu, type DropdownMenuOption } from "@astryxdesign/core/DropdownMenu";
import { IconButton } from "@astryxdesign/core/IconButton";
import { SideNav, SideNavItem, SideNavSection } from "@astryxdesign/core/SideNav";
import { Text } from "@astryxdesign/core/Text";
import { useMediaQuery } from "@astryxdesign/core/hooks";
import { groupApi, hubApi, type HubListing, type HubProject } from "./api";
import { hostIcon, hostNavMatches } from "./hostIcons";
import { notifyError } from "./toast";
import { IconFolder, IconGraph, IconHome, IconPlus, IconSliders, IconUser } from "./icons";
import { sortProjects } from "./projectOrder";
import { useMe } from "./useMe";
import { workbenchUrl } from "./hubUrls";
import { WindowedRows, type RowPlace } from "./ui/WindowedRows";

/** Where on the hub the page is: its home, its admin page, a hub-framed app view, or a project's workbench. */
export type HubPlace = { page: "home" } | { page: "admin" } | { page: "app"; id: string } | { page: "project"; id: string };

/** Under this width (where the bars give up their words) the nav is always its rail of icons. */
const RAIL_ONLY = "(max-width: 900px)";

/**
 * Whether the nav is folded to its rail, kept in this browser: one choice for
 * the hub's own pages and one for the workbench, which needs its width for the
 * graph and starts folded unless the window is wide.
 */
function useFolded(place: HubPlace): [boolean, (folded: boolean) => void] {
  const key = `exuvia-nav-folded-${place.page === "project" ? "project" : "hub"}`;
  const [folded, setFolded] = useState(() => {
    try {
      const kept = localStorage.getItem(key);
      if (kept !== null) return kept === "1";
    } catch {
      // Blocked storage: the default.
    }
    return place.page === "project" && !window.matchMedia("(min-width: 1500px)").matches;
  });
  const keep = (f: boolean) => {
    setFolded(f);
    try {
      localStorage.setItem(key, f ? "1" : "0");
    } catch {
      // Private windows: the choice lasts as long as the page.
    }
  };
  return [folded, keep];
}

/**
 * The hub's listing for the nav: the one the page has already loaded, or its
 * own `GET /api/projects` (null when this page may not list them); and how to
 * load it again after the nav changed it (the page's own `onChanged`, or the
 * nav's own request).
 */
function useListing(given: HubListing | null | undefined, onChanged?: () => void): [HubListing | null, () => void] {
  const [own, setOwn] = useState<HubListing | null>(null);
  const asked = useRef(false);
  const ask = useCallback(
    () =>
      hubApi
        .projects()
        .then(setOwn)
        .catch(() => setOwn(null)),
    [],
  );
  useEffect(() => {
    if (given !== undefined || asked.current) return;
    asked.current = true;
    ask();
  }, [given, ask]);
  return given !== undefined ? [given, () => onChanged?.()] : [own, ask];
}

/** A project's row in the nav until one is drawn and measured (WindowedRows: a hub of hundreds draws the rows in view). */
const NAV_ROW = { row: 28 };
/** The rows, a list for assistive technology: each says where it is in the whole of it (RowPlace), though only some are drawn. */
const rowsHolder = (rows: ReactNode[]) => <div role="list">{rows}</div>;

/** The drag's type: a project's id, dragged in the nav to another group. */
const PROJECT_DRAG = "application/x-exuvia-project";

/** The groups folded shut in the nav, kept in this browser. */
const CLOSED_KEY = "exuvia-nav-closed-groups";
/** Kept with them, though it means the opposite: the folder of everyone's projects, open. No group's id has a `+`. */
const EVERYONE_OPEN = "+everyone";
function useClosedGroups(): [Set<string>, (gid: string, closed: boolean) => void] {
  const [closed, setClosed] = useState<Set<string>>(() => {
    try {
      return new Set(JSON.parse(localStorage.getItem(CLOSED_KEY) ?? "[]") as string[]);
    } catch {
      return new Set();
    }
  });
  const set = (gid: string, shut: boolean) =>
    setClosed((was) => {
      const next = new Set(was);
      if (shut) next.add(gid);
      else next.delete(gid);
      try {
        localStorage.setItem(CLOSED_KEY, JSON.stringify([...next]));
      } catch {
        // Blocked storage: the choice lasts as long as the page.
      }
      return next;
    });
  return [closed, set];
}

/**
 * The hub's left nav, on every page of the hub: its home, then Projects, and
 * last, at its foot, the admin page (for an admin). It folds to a rail of
 * Home's and Admin's icons; the projects show when it is open.
 *
 * Projects is a tree, as in a file browser: first the groups you have a role
 * on, by name, each a folder that opens and shuts (kept in this browser) on
 * its projects; then your projects in no group (or in one you have no role
 * on); then, shut until it is opened, a folder of the projects that are only
 * open to everyone on the hub. An admin's tree is their own, like anyone's:
 * the admin page has the rest. Inside each, the one you used last comes first. The section's + offers
 * New project and New group; a group's own + (on hover) starts a project in
 * it. A project dragged onto a folder, or out of one onto the list's end,
 * moves there, where the projects page's Group dialog would allow it.
 *
 * `listing` is the page's own when it has loaded one (the home and admin
 * pages, and the workbench's, which its command menu lists too); left out,
 * the nav asks for it. It shows nothing to someone who may not list the
 * hub's projects (a share link, a token not yet entered).
 *
 * On the home page `onNewProject` and `onNewGroup` open the page's own
 * dialogs; elsewhere the same items are links to the home page that open
 * them there (`/?new`, `/?new=<group id>`, `/?newgroup`).
 */
export function HubNav(props: {
  place: HubPlace;
  listing?: HubListing | null;
  onNewProject?: (group: string) => void;
  onNewGroup?: () => void;
  /** The nav moved a project to another group: the page loads its listing again. */
  onChanged?: () => void;
  /** The page's listing is on its way: the nav holds its place meanwhile, so the page doesn't shift when it comes. */
  isLoading?: boolean;
}) {
  const { place } = props;
  const [listing, reload] = useListing(props.listing, props.onChanged);
  const who = useMe();
  const [folded, setFolded] = useFolded(place);
  const [closed, setClosed] = useClosedGroups();
  const railOnly = useMediaQuery(RAIL_ONLY);
  // The project being dragged to another group, and the folder it is over ("" for none).
  const [dragging, setDragging] = useState<HubProject | null>(null);
  const [over, setOver] = useState<string | null>(null);
  if (!listing && !props.isLoading) return null;
  const collapsed = railOnly || folded;

  // An admin, or the operator (the API token, or a hub nobody signs in to): as the home page decides.
  const isAdmin = !!listing?.hub_env?.can_edit || who?.user?.role === "admin";
  const projects = listing ? sortProjects(listing.projects, "used") : [];
  const current = place.page === "project" ? place.id : null;
  const groups = [...(listing?.groups ?? [])].sort((a, b) => a.name.localeCompare(b.name));
  const inGroup = new Map<string, HubProject[]>(groups.map((g) => [g.id, []]));
  const ungrouped: HubProject[] = [];
  const everyones: HubProject[] = [];
  for (const p of projects) {
    if (p.named === false) {
      everyones.push(p);
      continue;
    }
    const folder = p.group ? inGroup.get(p.group.id) : undefined;
    (folder ?? ungrouped).push(p);
  }
  const { onNewProject, onNewGroup } = props;

  /** Without sharing everyone owns every project; with it, its owner does. */
  const owns = (p: HubProject) => !listing?.sharing || p.access === "owner";
  const edits = (gid: string) => groups.some((g) => g.id === gid && g.access !== "viewer");
  /**
   * Whether a project can be dropped on a folder (a group's id, "" for none),
   * as the projects page's Group dialog allows: its owner puts it in a group
   * they edit or in none, a group's editor takes it out of their group.
   */
  const canDrop = (p: HubProject, to: string) => {
    const from = p.group?.id ?? "";
    if (to === from) return false;
    if (to === "") return owns(p) || edits(from);
    return owns(p) && edits(to);
  };
  const move = async (p: HubProject, to: string) => {
    try {
      await groupApi.setProjectGroup(p.id, to || null);
      if (to) setClosed(to, false);
      reload();
    } catch (e) {
      notifyError(`Couldn't move ${p.name || p.id}`, e);
    }
  };
  const endDrag = () => {
    setDragging(null);
    setOver(null);
  };
  /** Where the dragged project can be dropped: lit while it is over it. */
  const dropZone = (to: string, children: ReactNode, xstyle?: stylex.StyleXStyles) => {
    const open = !!dragging && canDrop(dragging, to);
    return (
      <div
        key={to || "none"}
        {...stylex.props(styles.zone, stylex.defaultMarker(), xstyle, open && over === to && styles.over)}
        onDragOver={(e) => {
          if (!open || !e.dataTransfer.types.includes(PROJECT_DRAG)) return;
          e.preventDefault();
          e.dataTransfer.dropEffect = "move";
          setOver(to);
        }}
        onDragLeave={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setOver((o) => (o === to ? null : o));
        }}
        onDrop={(e) => {
          e.preventDefault();
          const p = dragging;
          endDrag();
          if (p && canDrop(p, to)) move(p, to);
        }}
      >
        {children}
      </div>
    );
  };

  const item = (p: HubProject, nested: boolean, place: RowPlace) => (
    // The link drags as a project; dropped anywhere else it is still its URL.
    <div
      key={p.id}
      role="listitem"
      {...place}
      onDragStart={(e) => {
        e.dataTransfer.setData(PROJECT_DRAG, p.id);
        e.dataTransfer.effectAllowed = "copyMove";
        setDragging(p);
      }}
      onDragEnd={endDrag}
    >
      <SideNavItem
        label={p.name || p.id}
        icon={<IconGraph />}
        xstyle={nested && styles.nested}
        href={workbenchUrl(p.id)}
        isSelected={p.id === current}
        endContent={p.requests ? <Badge variant="info" label={p.requests} /> : undefined}
      />
    </div>
  );
  const newProjectAt = (group: string) =>
    onNewProject ? { onClick: () => onNewProject(group) } : { href: group ? `/?new=${encodeURIComponent(group)}` : "/?new" };
  const add: DropdownMenuOption[] = [
    { id: "project", label: "New project", icon: <IconGraph />, ...newProjectAt("") },
    { id: "group", label: "New group", icon: <IconFolder />, ...(onNewGroup ? { onClick: onNewGroup } : { href: "/?newgroup" }) },
  ];
  // Open on the project you are in, wherever you left it.
  const everyoneOpen = closed.has(EVERYONE_OPEN) || everyones.some((p) => p.id === current);
  // While a project in a group is dragged, the end of the list says it takes it out.
  const outOpen = !!dragging && canDrop(dragging, "");
  const hostNav = (who?.host?.nav ?? []).filter((n) => !n.admin_only || isAdmin);
  const footerNotice = who?.host?.brand?.footer_notice ?? null;
  const pathname = typeof location !== "undefined" ? location.pathname : "/";
  const activeHostNav = hostNav.find((n) => hostNavMatches(n, pathname))?.id ?? null;

  return (
    <SideNav
      xstyle={styles.nav}
      collapsible={{ isCollapsed: collapsed, onCollapsedChange: setFolded, hasButton: !railOnly }}
      footer={
        (isAdmin || (footerNotice && !collapsed)) && (
          <>
            {isAdmin && (
              <SideNavSection title="Hub" isHeaderHidden>
                <SideNavItem label="Admin" icon={<IconSliders />} href="/admin" isSelected={place.page === "admin"} />
              </SideNavSection>
            )}
            {footerNotice && !collapsed && (
              <div {...stylex.props(styles.notice)}>
                <Text type="supporting" color="secondary">
                  {footerNotice}
                </Text>
              </div>
            )}
          </>
        )
      }
    >
      <SideNavSection title="Home" isHeaderHidden>
        <SideNavItem label="Home" icon={<IconHome />} href="/" isSelected={place.page === "home" && activeHostNav === null} />
        {hostNav.map((n) => (
          <SideNavItem
            key={n.id}
            label={n.label}
            icon={hostIcon(n.icon)}
            href={n.href}
            isSelected={activeHostNav === n.id}
          />
        ))}
      </SideNavSection>
      {!collapsed && (
        <SideNavSection
          title="Projects"
          endContent={
            <DropdownMenu
              items={add}
              alignment="end"
              renderTrigger={(trigger) => (
                <IconButton {...trigger} variant="ghost" size="sm" label="New" tooltip="New project or group" icon={<IconPlus />} />
              )}
            />
          }
        >
          {groups.map((g) => {
            const inside = inGroup.get(g.id) ?? [];
            return dropZone(
              g.id,
              <SideNavItem
                label={g.name}
                icon={<IconFolder />}
                collapsible={{ isCollapsed: closed.has(g.id), onCollapsedChange: (shut) => setClosed(g.id, shut) }}
                actions={
                  g.access !== "viewer" && (
                    <IconButton
                      variant="ghost"
                      size="sm"
                      label={`New project in ${g.name}`}
                      tooltip={`New project in ${g.name}`}
                      icon={<IconPlus />}
                      xstyle={styles.reveal}
                      {...newProjectAt(g.id)}
                    />
                  )
                }
              >
                {inside.length ? (
                  <WindowedRows items={inside} row={(p, place) => item(p, true, place)} guess={NAV_ROW} wrap={rowsHolder} />
                ) : (
                  <SideNavItem label="No projects" isDisabled xstyle={styles.nested} />
                )}
              </SideNavItem>,
            );
          })}
          {dropZone(
            "",
            <>
              {ungrouped.length > 0 && (
                <WindowedRows items={ungrouped} row={(p, place) => item(p, false, place)} guess={NAV_ROW} wrap={rowsHolder} />
              )}
              {outOpen && <SideNavItem label="Drop here for no group" isDisabled />}
            </>,
            outOpen && styles.out,
          )}
          {everyones.length > 0 && (
            <SideNavItem
              label="Everyone on this hub"
              icon={<IconUser />}
              collapsible={{ isCollapsed: !everyoneOpen, onCollapsedChange: (shut) => setClosed(EVERYONE_OPEN, !shut) }}
            >
              <WindowedRows items={everyones} row={(p, place) => item(p, true, place)} guess={NAV_ROW} wrap={rowsHolder} />
            </SideNavItem>
          )}
        </SideNavSection>
      )}
    </SideNav>
  );
}

const styles = stylex.create({
  // A folder's project, one step in: its icon under the folder's name, as in a file tree. (Astryx
  // indents a nested row itself, but the app's own `padding-inline`, the same atomic class in a
  // later layer, undoes it.)
  nested: { paddingInlineStart: `calc(${spacingVars["--spacing-2"]} + ${spacingVars["--spacing-4"]})` },
  // A folder's +, shown while the pointer is on the folder (always, without a pointer that hovers).
  reveal: {
    opacity: { default: 0, [stylex.when.ancestor(":hover")]: 1, ":focus-visible": 1, "@media (hover: none)": 1 },
  },
  // Where the dragged project can go, lit while it is over it.
  zone: {
    borderRadius: radiusVars["--radius-container"],
    outlineWidth: "2px",
    outlineStyle: "solid",
    outlineColor: "transparent",
    outlineOffset: "-2px",
  },
  // The end of the list, while a project can be taken out of its group.
  out: {
    outlineStyle: "dashed",
    outlineWidth: "1px",
    outlineColor: colorVars["--color-border"],
  },
  over: {
    backgroundColor: colorVars["--color-accent-muted"],
    outlineStyle: "solid",
    outlineWidth: "2px",
    outlineColor: colorVars["--color-accent"],
  },
  // The nav stands on the bars' surface and scrolls on its own, as tall as the page under the app bar.
  nav: {
    flexShrink: 0,
    height: "100%",
    minHeight: 0,
    backgroundColor: colorVars["--color-background-surface"],
    borderInlineEndWidth: "1px",
    borderInlineEndStyle: "solid",
    borderInlineEndColor: colorVars["--color-border"],
  },
  notice: {
    paddingInline: spacingVars["--spacing-3"],
    paddingBlock: spacingVars["--spacing-2"],
  },
});
