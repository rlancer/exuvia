/**
 * What the command menu (Ctrl/⌘K, CommandMenu.tsx) lists of the hub, on every
 * page of it: its home and admin pages, its groups and its projects, so any
 * project is a few keys away from wherever you are.
 */
import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";
import { useHotkeys } from "@astryxdesign/core/hooks";
import type { HostInfo, HubListing } from "./api";
import type { CommandMenuProps } from "./CommandMenu";
import type { Command } from "./commands";
import { hostIcon } from "./hostIcons";
import { workbenchUrl } from "./hubUrls";
import { IconFolder, IconGraph, IconHome, IconSliders } from "./icons";
import { sortProjects } from "./projectOrder";

/** How many of the projects show before anything is typed, from inside a project: the ones used last. */
export const RECENT_PROJECTS = 5;

export function hubCommands(
  listing: HubListing,
  opts: {
    /** Where the menu is open: that place is not offered. */
    place: { page: "home" } | { page: "admin" } | { page: "app"; id: string } | { page: "project"; id: string };
    isAdmin: boolean;
    /** Host shell config (EXUVIA_HOST_CONFIG): pinned nav items and admin links. */
    host?: HostInfo | null;
    /** Open a group's page here (the home page); left out, the home page is opened on it. */
    onGroup?: (id: string) => void;
    /** List only this many projects until something is typed; left out, all of them. */
    recent?: number;
  },
): Command[] {
  const { place } = opts;
  const out: Command[] = [];
  if (place.page !== "home")
    out.push({ id: "go:home", label: "All projects", group: "Go to", icon: <IconHome />, keywords: ["home", "hub"], run: () => location.assign("/") });
  for (const n of opts.host?.nav ?? []) {
    if (n.admin_only && !opts.isAdmin) continue;
    out.push({
      id: `host-nav:${n.id}`,
      label: n.label,
      group: "Go to",
      detail: n.description ?? undefined,
      icon: hostIcon(n.icon),
      keywords: [n.id, n.label, n.description ?? ""],
      run: () => location.assign(n.href),
    });
  }
  if (opts.isAdmin && place.page !== "admin")
    out.push({ id: "go:admin", label: "Admin", group: "Go to", icon: <IconSliders />, keywords: ["hub", "users", "settings"], run: () => location.assign("/admin") });
  if (opts.isAdmin) {
    for (const a of opts.host?.admin_links ?? []) {
      out.push({
        id: `host-admin:${a.id}`,
        label: a.label,
        group: "Go to",
        detail: a.group ? `Admin · ${a.group}` : "Admin",
        icon: hostIcon(a.icon),
        keywords: ["admin", a.id, a.label, a.group ?? "", a.description ?? ""],
        run: () => location.assign(a.href),
      });
    }
  }
  const current = place.page === "project" || place.page === "app" ? place.id : null;
  // The person's own first (sorting keeps the order within each).
  sortProjects(listing.projects, "used")
    .filter((p) => p.id !== current)
    .sort((a, b) => Number(a.named === false) - Number(b.named === false))
    .forEach((p, i) =>
      out.push({
        id: `project:${p.id}`,
        label: p.name || p.id,
        group: "Projects",
        // Its id where its name differs (two projects can share a name), and its group.
        detail: [p.name && p.name !== p.id ? p.id : "", p.group ? `in ${p.group.name}` : ""].filter(Boolean).join(" · ") || undefined,
        keywords: [p.id, p.group?.name ?? "", p.owner?.name ?? "", p.description ?? "", ...(p.tags ?? []), "project", "switch"],
        icon: <IconGraph />,
        // What is only open to everyone on the hub waits to be asked for.
        isTypedOnly: p.named === false || (opts.recent !== undefined && i >= opts.recent),
        run: () => location.assign(workbenchUrl(p.id)),
      }),
    );
  for (const g of [...(listing.groups ?? [])].sort((a, b) => a.name.localeCompare(b.name))) {
    out.push({
      id: `group:${g.id}`,
      label: g.name,
      group: "Groups",
      detail: `${g.projects} project${g.projects === 1 ? "" : "s"}`,
      keywords: ["group", "folder"],
      icon: <IconFolder />,
      run: opts.onGroup ? () => opts.onGroup!(g.id) : () => location.assign(`/?group=${encodeURIComponent(g.id)}`),
    });
  }
  return out;
}

const LoadedCommandMenu = lazy(() => import("./CommandMenu").then((m) => ({ default: m.CommandMenu })));

/**
 * What a key typed before the menu's field has focus does to what is kept
 * for it: the text it comes to, or null for a key that is not typing.
 */
export function typedAhead(kept: string, e: Pick<KeyboardEvent, "key" | "ctrlKey" | "metaKey" | "altKey" | "isComposing">): string | null {
  if (e.ctrlKey || e.metaKey || e.altKey || e.isComposing) return null;
  if (e.key === "Backspace") return kept.slice(0, -1);
  return e.key.length === 1 ? kept + e.key : null;
}

/**
 * The command menu, loaded when it is first opened. What is typed between
 * Ctrl+K and its field taking focus (the load, then a frame) is kept and
 * handed to the field, rather than lost or typed into what had focus before.
 */
export function LazyCommandMenu(props: Omit<CommandMenuProps, "takeTyped">) {
  const typed = useRef("");
  const focused = useRef(false);
  const { onOpenChange } = props;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (focused.current) return;
      if (e.key === "Escape") {
        onOpenChange(false);
        return;
      }
      // Shortcuts (Ctrl+K again shuts the menu) go on as they would.
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      // Typing is kept; any other key (Enter, Tab, an arrow) is the menu's, and goes to nothing else.
      typed.current = typedAhead(typed.current, e) ?? typed.current;
      e.preventDefault();
      e.stopPropagation();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [onOpenChange]);
  const takeTyped = useCallback(() => {
    focused.current = true;
    const t = typed.current;
    typed.current = "";
    return t;
  }, []);
  // Its own boundary, so this part is mounted, and keeps the keys, while the menu loads.
  return (
    <Suspense fallback={null}>
      <LoadedCommandMenu {...props} takeTyped={takeTyped} />
    </Suspense>
  );
}

/** Whether the command menu is open, and Ctrl+K (⌘K on a Mac) to open and shut it, anywhere on the page, even while typing. */
export function useCommandMenuOpen(): [boolean, (open: boolean) => void] {
  const [open, setOpen] = useState(false);
  useHotkeys([{ keys: "mod+k", allowInInputs: true, onPress: () => setOpen((o) => !o) }]);
  return [open, setOpen];
}

/** The order of the menu's sections on the hub's own pages, before anything is typed: its projects first. */
export const HUB_ORDER = ["Projects", "Groups", "Actions", "Go to"] as const;
export const HUB_PLACEHOLDER = "Go to a project or group, or run a command";
