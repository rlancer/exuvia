/**
 * The timeline's pure parts (exuvia/timeline.py on the server): posts grouped
 * by the day they were made, and what a run's trigger reads as. Tested in
 * timelinePosts.test.ts.
 */
import type { Post } from "./api";
import { movedFrom } from "./ui/usePersisted";

/**
 * Where this browser keeps when a project's timeline was last looked at, for
 * the Timeline tab's count of new posts: by the project's id, which a rename
 * leaves alone, after taking over what an earlier version kept under `was`
 * (its name; on a hub, its id already).
 */
export function seenKey(id: string, was: string): string {
  return movedFrom(`exuvia-timeline-seen:${id}`, `exuvia-timeline-seen:${was}`) ?? `exuvia-timeline-seen:${id}`;
}

export function readSeen(key: string): number | null {
  try {
    const v = Number(localStorage.getItem(key));
    return Number.isFinite(v) && v > 0 ? v : null;
  } catch {
    return null;
  }
}

export function writeSeen(key: string, at: number): void {
  try {
    localStorage.setItem(key, String(at));
  } catch {
    /* private mode: the count starts over */
  }
}

/** A day of posts: its heading and its posts, newest first as they came. */
export interface PostDay {
  key: string;
  label: string;
  posts: Post[];
}

const pad = (n: number) => String(n).padStart(2, "0");
const dayKey = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

/** Posts (newest first) in days, local time: "Today · Tuesday, December 1", "Yesterday · …", "Friday, November 27". */
export function byDay(posts: Post[], now: Date = new Date()): PostDay[] {
  const today = dayKey(now);
  const y = new Date(now);
  y.setDate(y.getDate() - 1);
  const yesterday = dayKey(y);
  const days: PostDay[] = [];
  for (const p of posts) {
    const d = new Date(p.created_at * 1000);
    const key = dayKey(d);
    let day = days[days.length - 1];
    if (!day || day.key !== key) {
      const sameYear = d.getFullYear() === now.getFullYear();
      const name = d.toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric", ...(sameYear ? {} : { year: "numeric" }) });
      const label = key === today ? `Today · ${name}` : key === yesterday ? `Yesterday · ${name}` : name;
      day = { key, label, posts: [] };
      days.push(day);
    }
    day.posts.push(p);
  }
  return days;
}

/** A post's time of day, local: "18:02". */
export const timeOf = (p: Post) => new Date(p.created_at * 1000).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });

/** What started the run that posted, in words. */
export function triggerText(trigger: string): string {
  return (
    {
      schedule: "scheduled",
      cascade: "cascade",
      live: "live refresh",
      backfill: "replay", // what the workbench calls a backfill: Replay… under Parameters
      manual: "by hand",
      agent: "by the agent",
      mcp: "over MCP",
      api: "over the API",
      cli: "exuvia run",
    }[trigger] ?? trigger
  );
}

/** A run's parameter values in a line, "as_of=2026-11-25, region=EU": which run of the node a post is from. Null when it had none. */
export function paramsText(params: Record<string, unknown> | null | undefined): string | null {
  const parts = Object.entries(params ?? {}).map(([name, value]) => `${name}=${typeof value === "string" ? value : JSON.stringify(value)}`);
  return parts.length ? parts.join(", ") : null;
}

/** "3 posts from runs someone asked for are hidden." for the filter's note; null when none are. */
export function hiddenText(n: number): string | null {
  if (!n) return null;
  return `${n} post${n === 1 ? "" : "s"} from runs someone started (by hand, the agent, the API) ${n === 1 ? "is" : "are"} hidden.`;
}
