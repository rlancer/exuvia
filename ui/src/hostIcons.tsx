import type { ReactNode } from "react";
import type { HostNavItem } from "./api";
import {
  IconActivity,
  IconClock,
  IconCode,
  IconDisk,
  IconDoc,
  IconFolder,
  IconGraph,
  IconHome,
  IconKey,
  IconLayers,
  IconLink,
  IconLock,
  IconPlug,
  IconSliders,
  IconSpark,
  IconWindow,
} from "./icons";

/** Resolve a host-configured icon name (exuvia/hosting.py `NAV_ICONS`) to a built-in 16px icon. */
export function hostIcon(name: string | null | undefined): ReactNode {
  switch (name) {
    case "home":
      return <IconHome />;
    case "graph":
      return <IconGraph />;
    case "activity":
      return <IconActivity />;
    case "disk":
      return <IconDisk />;
    case "layers":
      return <IconLayers />;
    case "sliders":
      return <IconSliders />;
    case "plug":
      return <IconPlug />;
    case "code":
      return <IconCode />;
    case "doc":
      return <IconDoc />;
    case "folder":
      return <IconFolder />;
    case "lock":
      return <IconLock />;
    case "spark":
      return <IconSpark />;
    case "link":
      return <IconLink />;
    case "clock":
      return <IconClock />;
    case "key":
      return <IconKey />;
    default:
      return <IconWindow />;
  }
}

/** Whether `pathname` belongs to a host nav item (its `match_prefix`, else its href's pathname). */
export function hostNavMatches(item: Pick<HostNavItem, "href" | "match_prefix">, pathname: string): boolean {
  if (item.match_prefix) {
    if (pathname === item.match_prefix) return true;
    const prefix = item.match_prefix.endsWith("/") ? item.match_prefix : `${item.match_prefix}/`;
    return pathname.startsWith(prefix);
  }
  if (!item.href.startsWith("/")) return false;
  try {
    const target = new URL(item.href, "https://host.invalid").pathname;
    if (target === "/") return pathname === "/";
    const norm = target.endsWith("/") ? target : `${target}/`;
    return pathname === target || pathname === norm.slice(0, -1) || pathname.startsWith(norm);
  } catch {
    return false;
  }
}
