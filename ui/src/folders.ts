/**
 * Folders of files (exuvia/folders.py): what the browser does before and as
 * files are sent. Reading a drop, telling which files the folder has already
 * (by a hash made here, so nothing is sent to find out), and the words for it.
 */
import type { FileCheck, FolderFile, GraphNode, SourceFileInfo } from "./api";

/** The folder an upload goes to when the project has none. */
export const FIRST_FOLDER = "uploads";
/** A file is hashed in one piece in memory: a bigger one is compared once it is on the server. */
const HASH_MAX = 256 * 1024 * 1024;
/** What a folder holds at most (exuvia/folders.py). */
export const MAX_FILES = 5000;

export const folderNodes = (nodes: GraphNode[]) => nodes.filter((n) => n.files);

/** The address of one file of a folder on the Data tab: `contracts/rates.xlsx`. */
export const fileKey = (folder: string, file: string) => `${folder}/${file}`;
export function splitKey(key: string): { folder: string; file: string | null } {
  const at = key.indexOf("/");
  return at < 0 ? { folder: key, file: null } : { folder: key.slice(0, at), file: key.slice(at + 1) };
}

const ext = (name: string) => /\.([a-z0-9]+)$/i.exec(name)?.[1].toLowerCase() ?? "";
/** Whether `exuvia.read_table` reads it (exuvia/filetext.py). */
export const isSpreadsheet = (name: string) => ["xlsx", "xlsm", "csv", "tsv"].includes(ext(name));
const DOCUMENTS = ["pdf", "docx", "pptx", "eml", "msg", "html", "htm", "txt", "md"];
/** Whether there is text to read in it: a scan has none, and its `has_text` says so. */
export const isDocument = (f: { filename: string; has_text: boolean | null }) => DOCUMENTS.includes(ext(f.filename)) && f.has_text !== false;

/** A name for a node made of `text`: lower case, words joined by `_`, and one nothing has. */
export function freeName(text: string, taken: Iterable<string>): string {
  const base =
    text
      .toLowerCase()
      .replace(/[^a-z0-9_]+/g, "_")
      .replace(/^[^a-z]+|_+$/g, "") || "table";
  const has = new Set(taken);
  let name = base;
  for (let n = 2; has.has(name); n++) name = `${base}_${n}`;
  return name;
}
/** The table a spreadsheet is made into: named by the file, without what follows its last dot. */
export const tableName = (file: string, taken: Iterable<string>) => freeName(file.replace(/\.[^.]*$/, ""), taken);

/**
 * Where files go unless the person says otherwise: into the folder that has
 * the name of the one they dropped, else into the project's first. `name` is
 * what a new folder would be called.
 */
export function whereTo(dropped: string | null, folders: string[], taken: string[]): { to: string | null; name: string } {
  const own = dropped && /[a-z]/i.test(dropped) ? freeName(dropped, []) : null;
  return { to: own && folders.includes(own) ? own : (folders[0] ?? null), name: freeName(own ?? FIRST_FOLDER, taken) };
}

/** Ask for files with the browser's own dialog. */
export function pickFiles(onFiles: (files: File[]) => void) {
  const input = document.createElement("input");
  input.type = "file";
  input.multiple = true;
  input.onchange = () => input.files?.length && onFiles([...input.files]);
  input.click();
}

/** What an operating system leaves beside a person's files, and an editor's lock file: never what was meant. */
const isLitter = (name: string) => name.startsWith(".") || name.startsWith("~$") || /^(thumbs\.db|desktop\.ini)$/i.test(name);

/** A folder's own files before the folders in it, each by name: the browser reads them in no order. */
const inOrder = (a: FileSystemEntry, b: FileSystemEntry) => Number(b.isFile) - Number(a.isFile) || a.name.localeCompare(b.name, undefined, { numeric: true });

/** The files of an entry, those inside a folder too. */
async function inside(entry: FileSystemEntry): Promise<File[]> {
  if (isLitter(entry.name)) return [];
  if (entry.isFile) return [await new Promise<File>((ok, no) => (entry as FileSystemFileEntry).file(ok, no))];
  const reader = (entry as FileSystemDirectoryEntry).createReader();
  const all: FileSystemEntry[] = [];
  // Each read gives a hundred entries at most, and none once it is through.
  for (;;) {
    const some = await new Promise<FileSystemEntry[]>((ok, no) => reader.readEntries(ok, no));
    if (!some.length) break;
    all.push(...some);
  }
  const out: File[] = [];
  for (const e of all.sort(inOrder)) out.push(...(await inside(e)));
  return out;
}

/** The files of a drop, those inside dropped folders too, and the folder's name when one folder is all that was dropped. */
export async function droppedFiles(data: DataTransfer): Promise<{ files: File[]; folder: string | null }> {
  // Taken before the first await: the browser empties the drop once its event is over.
  const entries = [...data.items].filter((i) => i.kind === "file").map((i) => i.webkitGetAsEntry?.() ?? null);
  const plain = [...data.files];
  if (entries.some((e) => e === null)) return { files: plain.filter((f) => !isLitter(f.name)), folder: null };
  const folder = entries.length === 1 && entries[0]!.isDirectory ? entries[0]!.name : null;
  return { files: (await Promise.all((entries as FileSystemEntry[]).sort(inOrder).map(inside))).flat(), folder };
}

/** A file's SHA-256, or null where the page can't make one (plain http) or the file is too big to hold. */
export async function sha256(file: File): Promise<string | null> {
  if (!globalThis.crypto?.subtle || file.size > HASH_MAX) return null;
  const digest = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

/** A file chosen to be added, and what is known of it. */
export interface Chosen {
  id: number;
  file: File;
  sha: string | null;
  /** What adding it would do; null while that is asked. */
  check: FileCheck | null;
  /** The name is taken by other contents, and it is to be a file of its own. */
  keepBoth: boolean;
  /** Another file being added has its name (`name`) or its contents (`contents`, which `check` then says as `same`). */
  twin?: "name" | "contents";
}

/**
 * The files as they stand among themselves: folders inside a dropped one can
 * hold the same file twice (sent once), or two that share a name (both kept).
 */
export function amongThem(files: Chosen[]): Chosen[] {
  const names = new Set<string>();
  const contents = new Map<string, string>();
  return files.map((f) => {
    if (!f.check || f.check.status === "same") return f;
    const as = f.sha === null ? undefined : contents.get(f.sha);
    if (as !== undefined) return { ...f, check: { status: "same", as }, twin: "contents" };
    if (f.sha !== null) contents.set(f.sha, f.file.name);
    if (names.has(f.file.name)) return { ...f, check: { status: "new" }, keepBoth: true, twin: "name" };
    names.add(f.file.name);
    return f;
  });
}

/** The files a send would send: not what the folder has already, nor what is over the limit. */
export const toSend = (files: Chosen[], maxBytes: number) => files.filter((f) => f.file.size <= maxBytes && f.check !== null && f.check.status !== "same");

const count = (n: number, one: string) => `${n.toLocaleString()} ${one}${n === 1 ? "" : "s"}`;
export const filesText = (n: number) => count(n, "file");

/** What was done, in a line: "3 files added to contracts, 1 already there". */
export function addedText(files: { status: string }[], folder: string): string {
  const added = files.filter((f) => f.status === "new").length;
  const changed = files.filter((f) => f.status === "changed").length;
  const same = files.length - added - changed;
  const did = [added && `${filesText(added)} added to ${folder}`, changed && `${filesText(changed)} updated${added ? "" : ` in ${folder}`}`, same && `${same} already there`].filter(Boolean);
  return did.join(", ");
}

/** What can be done next with the files just added. */
export interface NextSteps {
  spreadsheets: string[];
  documents: number;
  /** No text can be read in these: scans, most likely. */
  scans: string[];
}
export function nextSteps(sent: SourceFileInfo[], done: { file_id: string | null; name: string; status: string }[]): NextSteps {
  const names = new Map(done.filter((d) => d.status === "new").map((d) => [d.file_id, d.name]));
  const fresh = sent.filter((s) => names.has(s.id));
  return {
    spreadsheets: fresh.map((s) => names.get(s.id)!).filter(isSpreadsheet),
    documents: fresh.filter(isDocument).length,
    scans: fresh.filter((s) => s.has_text === false).map((s) => names.get(s.id)!),
  };
}

/** What a file's row says of its length: its pages, and whether it is a scan. */
export function pagesText(f: Pick<FolderFile, "pages" | "has_text">): string {
  if (f.has_text === false) return `${f.pages ? count(f.pages, "page") : "No pages"}, no text`;
  return f.pages ? count(f.pages, "page") : "";
}

/** What the agent is asked for "Pull out key fields". */
export const fieldsPrompt = (folder: string) =>
  `Pull the key fields out of the files in \`${folder}\` into a table, one row per file. Read a few of them first with read_source_file, ` +
  `then tell me which fields you would take and wait for my answer before you build anything. ` +
  `Use exuvia.changed_files so that only new files are read from then on.`;

/** What the agent's box starts with after files were dropped on it. */
export const droppedPrompt = (folder: string, names: string[]) =>
  `In the folder \`${folder}\` I put ${names.length > 8 ? `${filesText(names.length)}, ${names[0]} among them` : names.join(", ")}. `;
