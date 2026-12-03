/**
 * A console call as one line of text, as the browser's console would print
 * it: what a view's frame passes on to the page (runtime.tsx `watchConsole`).
 */

/** The longest text one console call is passed on as. */
export const CONSOLE_TEXT_MAX = 4000;

/** One argument of a console call: a string as it is, an Error as its name and message, anything else as JSON. */
export function show(value: unknown): string {
  if (typeof value === "string") return value;
  if (value instanceof Error) return `${value.name}: ${value.message}`;
  if (typeof value === "function") return `[function ${value.name || "anonymous"}]`;
  if (typeof value === "bigint") return `${value}n`;
  if (typeof value !== "object" || value === null) return String(value);
  if (typeof Element !== "undefined" && value instanceof Element) return `<${value.tagName.toLowerCase()}>`;
  const seen = new WeakSet<object>();
  try {
    const text = JSON.stringify(value, (_k, v: unknown) => {
      if (typeof v === "bigint") return `${v}n`;
      if (typeof v === "function") return `[function ${v.name || "anonymous"}]`;
      if (v instanceof Error) return `${v.name}: ${v.message}`;
      if (typeof v === "object" && v !== null) {
        if (seen.has(v)) return "[circular]";
        seen.add(v);
      }
      return v;
    });
    return text ?? String(value);
  } catch {
    return Object.prototype.toString.call(value);
  }
}

/**
 * The arguments of a console call as text: a first string's `%s`, `%d`,
 * `%i`, `%f`, `%o` and `%O` take the arguments after it (`%c` takes one and
 * shows nothing), and what is left follows, space separated.
 */
export function consoleText(args: unknown[]): string {
  let rest = args;
  const parts: string[] = [];
  if (typeof args[0] === "string" && args.length > 1 && args[0].includes("%")) {
    let next = 1;
    parts.push(
      args[0].replace(/%([sdifoOc%])/g, (whole, kind: string) => {
        if (kind === "%") return "%";
        if (next >= args.length) return whole;
        const arg = args[next++];
        if (kind === "c") return "";
        if (kind === "d" || kind === "i") return String(Math.trunc(Number(arg)));
        if (kind === "f") return String(Number(arg));
        return show(arg);
      }),
    );
    rest = args.slice(next);
  }
  for (const a of rest) parts.push(show(a));
  const text = parts.join(" ");
  return text.length > CONSOLE_TEXT_MAX ? `${text.slice(0, CONSOLE_TEXT_MAX)}…` : text;
}
