import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, radiusVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Badge } from "@astryxdesign/core/Badge";
import { IconButton } from "@astryxdesign/core/IconButton";
import { SideNav, SideNavItem, SideNavSection } from "@astryxdesign/core/SideNav";
import { useMediaQuery } from "@astryxdesign/core/hooks";
import { groupApi, hubApi, type HubListing, type HubProject } from "./api";
import { notifyError } from "./toast";
import { IconHome, IconPlus, IconSliders } from "./icons";
import { sortProjects } from "./projectOrder";
import { useMe } from "./useMe";

/** Where on the hub the page is: its home, its admin page (whose sections are the admin panel's own links, AdminPage.tsx), or a project's workbench. */
export type HubPlace = { page: "home" } | { page: "admin" } | { page: "project"; id: string };

export const workbenchUrl = (id: string) => `/p/${encodeURIComponent(id)}/`;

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

/** The drag's type: a project's id, dragged in the nav to another group. */
const PROJECT_DRAG = "application/x-exuvia-project";

/**
 * The hub's left nav, on every page of the hub: its home, then the projects
 * you can open by category, the one you used last first in each, by name
 * alone. The categories are the groups you have a role on, by name, each
 * headed by its name and a button to start a project in it;
 * the projects in no group (or in one you have no role on) come after them,
 * then New group. Last, at its foot, the admin page (for an admin). It folds
 * to a rail of Home's and Admin's icons; the projects show when it is open.
 *
 * `listing` is the page's own when it has loaded one (the home and admin
 * pages); left out, the nav asks for it (the workbench), and shows nothing to
 * someone who may not list the hub's projects (a share link, a token not yet
 * entered).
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
}) {
  const { place } = props;
  const [listing, reload] = useListing(props.listing, props.onChanged);
  // The project being dragged to another group, and the category it is over ("" for none).
  const [dragging, setDragging] = useState<HubProject | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const who = useMe();
  const [folded, setFolded] = useFolded(place);
  const railOnly = useMediaQuery(RAIL_ONLY);
  if (!listing) return null;
  const collapsed = railOnly || folded;

  // An admin, or the operator (the API token, or a hub nobody signs in to): as the home page decides.
  const isAdmin = !!listing.hub_env?.can_edit || who?.user?.role === "admin";
  const projects = sortProjects(listing.projects, "used");
  const current = place.page === "project" ? place.id : null;
  // The groups are the nav's categories, by name, each with its projects; the rest come after them.
  const groups = [...(listing.groups ?? [])].sort((a, b) => a.name.localeCompare(b.name));
  const inGroup = new Map<string, HubProject[]>(groups.map((g) => [g.id, []]));
  const ungrouped: HubProject[] = [];
  for (const p of projects) {
    const category = p.group ? inGroup.get(p.group.id) : undefined;
    (category ?? ungrouped).push(p);
  }
  const { onNewProject } = props;

  /** Without sharing everyone owns every project; with it, the owner does (admins are owners everywhere). */
  const owns = (p: HubProject) => !listing.sharing || p.access === "owner";
  const edits = (gid: string) => groups.some((g) => g.id === gid && g.access !== "viewer");
  /**
   * Whether a project can be dropped on a category (a group's id, "" for
   * none), as the projects page's Group dialog allows: its owner puts it in a
   * group they edit or in none, a group's editor takes it out of their group.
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
      reload();
    } catch (e) {
      notifyError(`Couldn't move ${p.name || p.id}`, e);
    }
  };
  const endDrag = () => {
    setDragging(null);
    setOver(null);
  };
  /** A category the dragged project can be dropped on: it lights up while the project is over it. */
  const dropZone = (to: string, section: ReactNode) => {
    const open = !!dragging && canDrop(dragging, to);
    return (
      <div
        key={to || "none"}
        {...stylex.props(styles.zone, open && over === to && styles.over)}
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
        {section}
      </div>
    );
  };

  const item = (p: HubProject) => (
    // The link drags as a project; dropped anywhere else it is still its URL.
    <div
      key={p.id}
      onDragStart={(e) => {
        e.dataTransfer.setData(PROJECT_DRAG, p.id);
        e.dataTransfer.effectAllowed = "copyMove";
        setDragging(p);
      }}
      onDragEnd={endDrag}
    >
      <SideNavItem
        label={p.name || p.id}
        href={workbenchUrl(p.id)}
        isSelected={p.id === current}
        endContent={p.requests ? <Badge variant="info" label={p.requests} /> : undefined}
      />
    </div>
  );
  /** New project, in a group (its id) or in none (""). */
  const newProject = (label: string, group: string) => (
    <IconButton
      variant="ghost"
      size="sm"
      label={label}
      tooltip={label}
      icon={<IconPlus />}
      {...(onNewProject ? { onClick: () => onNewProject(group) } : { href: group ? `/?new=${encodeURIComponent(group)}` : "/?new" })}
    />
  );

  return (
    <SideNav
      xstyle={styles.nav}
      collapsible={{ isCollapsed: collapsed, onCollapsedChange: setFolded, hasButton: !railOnly }}
      footer={
        isAdmin && (
          <SideNavSection title="Hub" isHeaderHidden>
            <SideNavItem label="Admin" icon={<IconSliders />} href="/admin" isSelected={place.page === "admin"} />
          </SideNavSection>
        )
      }
    >
      <SideNavSection title="Home" isHeaderHidden>
        <SideNavItem label="Home" icon={<IconHome />} href="/" isSelected={place.page === "home"} />
      </SideNavSection>
      {groups.map((g) =>
        dropZone(
          g.id,
          <SideNavSection title={g.name} endContent={g.access !== "viewer" && newProject(`New project in ${g.name}`, g.id)}>
            {(inGroup.get(g.id) ?? []).map(item)}
          </SideNavSection>,
        ),
      )}
      {dropZone(
        "",
        <SideNavSection title={groups.length ? "Other projects" : "Projects"} endContent={newProject("New project", "")}>
          {ungrouped.map(item)}
        </SideNavSection>,
      )}
      {/* Not on the rail, where a bare + wouldn't say what it makes. */}
      {!collapsed && (
        <SideNavSection title="New group" isHeaderHidden>
          <SideNavItem
            label="New group"
            icon={<IconPlus />}
            size="sm"
            {...(props.onNewGroup ? { onClick: props.onNewGroup } : { href: "/?newgroup" })}
          />
        </SideNavSection>
      )}
    </SideNav>
  );
}

const styles = stylex.create({
  // A category the dragged project can go to, lit while it is over it.
  zone: {
    borderRadius: radiusVars["--radius-container"],
    outlineWidth: "2px",
    outlineStyle: "solid",
    outlineColor: "transparent",
    outlineOffset: "-2px",
  },
  over: {
    backgroundColor: colorVars["--color-accent-muted"],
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
});
