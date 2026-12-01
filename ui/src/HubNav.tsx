import { useEffect, useRef, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Badge } from "@astryxdesign/core/Badge";
import { IconButton } from "@astryxdesign/core/IconButton";
import { SideNav, SideNavItem, SideNavSection } from "@astryxdesign/core/SideNav";
import { useMediaQuery } from "@astryxdesign/core/hooks";
import { HStack } from "@astryxdesign/core/HStack";
import { hubApi, type HubListing, type HubProject } from "./api";
import { IconHome, IconPlus, IconSliders } from "./icons";
import { sortProjects } from "./projectOrder";
import { useMe } from "./useMe";

/** Where on the hub the page is: its home, its admin page (whose sections are the admin panel's own links, AdminPage.tsx), or a project's workbench. */
export type HubPlace = { page: "home" } | { page: "admin" } | { page: "project"; id: string };

export const workbenchUrl = (id: string) => `/p/${encodeURIComponent(id)}/`;

/** A group's page: the home page with the group open on it. */
export const groupUrl = (gid: string) => `/?group=${encodeURIComponent(gid)}`;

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

/** The hub's listing for the nav: the one the page has already loaded, or its own `GET /api/projects` (null when this page may not list them). */
function useListing(given: HubListing | null | undefined): HubListing | null {
  const [own, setOwn] = useState<HubListing | null>(null);
  const asked = useRef(false);
  useEffect(() => {
    if (given !== undefined || asked.current) return;
    asked.current = true;
    hubApi
      .projects()
      .then(setOwn)
      .catch(() => setOwn(null));
  }, [given]);
  return given !== undefined ? given : own;
}

/**
 * The hub's left nav, on every page of the hub: its home, then the projects
 * you can open by category, the one you used last first in each, by name
 * alone. The categories are the groups you have a role on, by name, each
 * headed by its name with buttons to open it and to start a project in it;
 * the projects in no group (or in one you have no role on) come after them,
 * then New group. Last, at its foot, the admin page (for an admin). It folds
 * to a rail of Home's and Admin's icons; the projects show when it is open.
 *
 * `listing` is the page's own when it has loaded one (the home and admin
 * pages); left out, the nav asks for it (the workbench), and shows nothing to
 * someone who may not list the hub's projects (a share link, a token not yet
 * entered).
 *
 * On the home page `onNewProject`, `onNewGroup` and `onOpenGroup` open the
 * page's own dialogs; elsewhere the same items are links to the home page
 * that open them there (`/?new`, `/?new=<group id>`, `/?newgroup`,
 * `/?group=<id>`).
 */
export function HubNav(props: {
  place: HubPlace;
  listing?: HubListing | null;
  onNewProject?: (group: string) => void;
  onNewGroup?: () => void;
  onOpenGroup?: (gid: string) => void;
}) {
  const { place } = props;
  const listing = useListing(props.listing);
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
  const { onOpenGroup, onNewProject } = props;

  const item = (p: HubProject) => (
    <SideNavItem
      key={p.id}
      label={p.name || p.id}
      href={workbenchUrl(p.id)}
      isSelected={p.id === current}
      endContent={p.requests ? <Badge variant="info" label={p.requests} /> : undefined}
    />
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
      {groups.map((g) => (
        <SideNavSection
          key={g.id}
          title={g.name}
          endContent={
            <HStack gap={0} vAlign="center">
              <IconButton
                variant="ghost"
                size="sm"
                label={`Open ${g.name}`}
                tooltip="Projects, variables and people"
                icon={<IconSliders />}
                {...(onOpenGroup ? { onClick: () => onOpenGroup(g.id) } : { href: groupUrl(g.id) })}
              />
              {g.access !== "viewer" && newProject(`New project in ${g.name}`, g.id)}
            </HStack>
          }
        >
          {(inGroup.get(g.id) ?? []).map(item)}
        </SideNavSection>
      ))}
      <SideNavSection title={groups.length ? "Other projects" : "Projects"} endContent={newProject("New project", "")}>
        {ungrouped.map(item)}
      </SideNavSection>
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
