import type { Extension } from "@uiw/react-codemirror";
import { css } from "@codemirror/lang-css";
import { javascript } from "@codemirror/lang-javascript";
import { json } from "@codemirror/lang-json";
import { python } from "@codemirror/lang-python";
import { duckdbSql } from "./sqlComplete";

// One set of extensions per file extension, made once: an editor handed a new
// one on every render reconfigures, which closes a completion list it shows.
const made = new Map<string, Extension[]>();

/** A code file's editor language, by extension (none for TOML, Markdown, …). */
export function language(path: string): Extension[] {
  const ext = path.slice(path.lastIndexOf(".") + 1).toLowerCase();
  let found = made.get(ext);
  if (!found) {
    found = make(ext);
    made.set(ext, found);
  }
  return found;
}

function make(ext: string): Extension[] {
  if (["tsx", "ts", "jsx", "js"].includes(ext)) return [javascript({ jsx: ext.endsWith("x"), typescript: ext.startsWith("t") })];
  if (ext === "py") return [python()];
  if (ext === "sql") return [duckdbSql()];
  if (ext === "css") return [css()];
  if (ext === "json") return [json()];
  return [];
}
