import type { CodeRevision } from "./api";

/*
 * Who else has the project open, and on which node (exuvia/presence.py).
 *
 * Each tab makes up a session id when it loads and opens the project's event
 * stream with it: the stream being open is the tab being here. The server
 * sends the whole list on every change (`{type: "presence", sessions}`), and
 * the tab says what it is on with `api.presence`.
 */

/** One open workbench tab, as the server lists it. */
export interface PresenceSession {
  session: string;
  /** The signed-in person, by name; null when nobody is signed in (or a share link let them in). */
  name: string | null;
  /** Their user id (exuvia/users.py). */
  user: string | null;
  /** Let in by a share link alone. */
  link: boolean;
  /** Unix seconds: when the tab came. */
  since: number;
  /** The node it has selected. */
  node: string | null;
  /** It has edits to `node` it has not saved. */
  editing: boolean;
}

/** What a save that was refused says the file is now (PUT /nodes/{name} with `base`, a 409). */
export interface SaveConflict {
  conflict: true;
  message: string;
  /** The file now; null when it was deleted. */
  source: string | null;
  source_hash: string | null;
  /** The revision that saved it, when one did: its `author` says who. */
  revision: CodeRevision | null;
}

export const isSaveConflict = (detail: unknown): detail is SaveConflict =>
  !!detail && typeof detail === "object" && (detail as { conflict?: unknown }).conflict === true;

/** An id nothing else has: `crypto.randomUUID` where the page is a secure context, else made up the same way. */
export function newId(): string {
  try {
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") return crypto.randomUUID();
  } catch {
    /* not a secure context */
  }
  // Unlike randomUUID, there on a page served over plain http too.
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
}

/** This tab's own id. */
export const SESSION_ID: string = newId();

/** Everyone else here: every session but this tab's. */
export const others = (sessions: PresenceSession[], self: string = SESSION_ID): PresenceSession[] =>
  sessions.filter((s) => s.session !== self);

/** Who a session is, to show: their name; "You" for the same person in another tab. */
export function who(s: PresenceSession, me: string | null): string {
  if (s.name) return me && s.name === me ? "You (another tab)" : s.name;
  return s.link ? "Someone with the share link" : "Another tab or person";
}

/** One person here, with each of their tabs. A person is their user id, else their name; nobody named is each tab alone. */
export interface Person {
  key: string;
  label: string;
  /** For initials: their name, when they have one. */
  name: string | null;
  sessions: PresenceSession[];
}

export function people(sessions: PresenceSession[], me: string | null): Person[] {
  const byKey = new Map<string, Person>();
  for (const s of sessions) {
    const key = s.user ? `u:${s.user}` : s.name ? `n:${s.name}` : `s:${s.session}`;
    const p = byKey.get(key);
    if (p) p.sessions.push(s);
    else byKey.set(key, { key, label: who(s, me), name: s.name, sessions: [s] });
  }
  return [...byKey.values()];
}

/** What a person is doing, for their tooltip: "alice · editing prices", "bob · on returns, universe". */
export function doing(p: Person): string {
  const editing = [...new Set(p.sessions.filter((s) => s.editing && s.node).map((s) => s.node!))];
  const on = [...new Set(p.sessions.filter((s) => s.node && !editing.includes(s.node)).map((s) => s.node!))];
  const parts = [editing.length ? `editing ${editing.join(", ")}` : "", on.length ? `on ${on.join(", ")}` : ""].filter(Boolean);
  return parts.length ? `${p.label} · ${parts.join(" · ")}` : `${p.label} · here`;
}

/** The others on `node`, those editing it first. */
export function onNode(sessions: PresenceSession[], node: string): PresenceSession[] {
  return sessions.filter((s) => s.node === node).sort((a, b) => Number(b.editing) - Number(a.editing));
}

/** "alice", "alice and bob", "alice, bob and 2 others": names from a list of sessions, each person once. */
export function names(sessions: PresenceSession[], me: string | null): string {
  const list = people(sessions, me).map((p) => p.label);
  if (list.length <= 1) return list[0] ?? "";
  if (list.length === 2) return `${list[0]} and ${list[1]}`;
  if (list.length === 3) return `${list[0]}, ${list[1]} and ${list[2]}`;
  return `${list[0]}, ${list[1]} and ${list.length - 2} others`;
}

/** Who saved a version (a conflict's, a reload's), to start a sentence: "bob", "The agent", "An editor outside exuvia", "Someone". */
export function savedBy(rev: Pick<CodeRevision, "author" | "origin"> | null | undefined): string {
  if (rev?.origin === "agent") return "The agent";
  if (rev?.author) return rev.author;
  if (rev?.origin === "file") return "An editor outside exuvia";
  return "Someone";
}
