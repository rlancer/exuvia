/**
 * Replays a short script in a view's frame: what a person would do there
 * (click, hover, type, press a key, drag), and looks at what the view then
 * shows (wait for something, read an element, evaluate an expression). It
 * runs inside the sandboxed frame, on the view's own document, so it can do
 * nothing the view's code could not. This is how the agent that wrote a
 * view finds out whether its controls work: a view that renders without an
 * error may still have a brush that selects nothing.
 *
 * The events are made here, not by a person: the browser does not count
 * them as a click of the user's, so a script cannot set off a view's
 * actions (copyLink, share, run), which the page does only after one.
 */
import { show } from "./console";
import type { Coord, StepResult, ViewStep } from "./protocol";

/** How long a step waits for the element it names to be there. */
export const FIND_WAIT_MS = 3000;
/** How long `wait_for` waits when it does not say. */
export const WAIT_FOR_MS = 5000;
/** The longest text an `eval` or a `read` answers with. */
export const VALUE_MAX = 4000;

export const STEP_ACTIONS = ["click", "hover", "fill", "press", "drag", "wait_for", "wait_ms", "eval", "read"] as const;
export type StepAction = (typeof STEP_ACTIONS)[number];

/** What a step does: the one action it names, or null when it names none or several. */
export function actionOf(step: unknown): StepAction | null {
  if (typeof step !== "object" || step === null) return null;
  const named = STEP_ACTIONS.filter((a) => a in step);
  return named.length === 1 ? named[0] : null;
}

/** Pixels along `size` for a coordinate: a number as it is, `"25%"` as a share, nothing as the middle. */
export function along(c: Coord | undefined, size: number): number {
  if (c === undefined) return size / 2;
  if (typeof c === "number") return c;
  const m = /^\s*(-?\d+(?:\.\d+)?)\s*(%|px)?\s*$/.exec(c);
  if (!m) throw new Error(`${JSON.stringify(c)} is not a place: write pixels (120) or a share ("25%")`);
  return m[2] === "%" ? (size * Number(m[1])) / 100 : Number(m[1]);
}

/** A key as a step writes it: `Enter`, `a`, `Shift+Tab`, `Control+a`. */
export function keyOf(text: string): { key: string; shiftKey: boolean; ctrlKey: boolean; altKey: boolean; metaKey: boolean } {
  const parts = text.length > 1 ? text.split("+") : [text];
  const key = parts.pop() || "+";
  const has = (name: string) => parts.some((p) => p.toLowerCase() === name);
  return { key, shiftKey: has("shift"), ctrlKey: has("control") || has("ctrl"), altKey: has("alt"), metaKey: has("meta") || has("cmd") };
}

/** A value as the text a step answers with. */
export function valueText(value: unknown): string {
  const text = value === undefined ? "undefined" : typeof value === "string" ? JSON.stringify(value) : show(value);
  return text.length > VALUE_MAX ? `${text.slice(0, VALUE_MAX)}… (cut: ${text.length} characters)` : text;
}

const tick = (ms = 16) => new Promise<void>((r) => setTimeout(r, ms));

/**
 * Let everything the last event set off run before the next one, as it
 * would between two events of a person's: each of those is a task of its
 * own. It matters: Vega cancels a `pointerdown` only once it is done with
 * the event before it, and a cancelled `pointerdown` changes which events
 * follow (`pressAt`). A message, not a timer: a tab in the background gets
 * its timers a second apart.
 */
function nextTask(): Promise<void> {
  return new Promise((resolve) => {
    const { port1, port2 } = new MessageChannel();
    port1.onmessage = () => {
      port1.close();
      resolve();
    };
    port2.postMessage(null);
  });
}

/** A frame's worth of time for a library that draws once a frame; no wait in a tab that gets no frames. */
const frame = () => (document.hidden ? nextTask() : tick());
const seconds = (ms: number) => `${(ms / 1000).toFixed(1)}s`;

/** `<button#save.primary>`: an element in a few words. */
function describe(el: Element): string {
  const id = el.id ? `#${el.id}` : "";
  const cls = typeof el.className === "string" && el.className.trim() ? `.${el.className.trim().split(/\s+/).slice(0, 2).join(".")}` : "";
  return `<${el.tagName.toLowerCase()}${id}${cls}>`;
}

const textOf = (el: Element) => (el.textContent ?? "").replace(/\s+/g, " ").trim();

/** Every element a selector names: CSS, or `text=…` for the innermost elements that say it (exactly, else in part). */
function matches(selector: string): Element[] {
  if (selector.startsWith("text=")) {
    const want = selector.slice(5).replace(/\s+/g, " ").trim();
    if (!want) throw new Error("text= needs the text to look for");
    const all = Array.from(document.body.querySelectorAll("*")).filter((el) => !["SCRIPT", "STYLE", "TEMPLATE"].includes(el.tagName));
    const exact = all.filter((el) => textOf(el) === want);
    const pool = exact.length ? exact : all.filter((el) => textOf(el).includes(want));
    return pool.filter((el) => !pool.some((other) => other !== el && el.contains(other)));
  }
  try {
    return Array.from(document.querySelectorAll(selector));
  } catch {
    throw new Error(`${JSON.stringify(selector)} is not a CSS selector (for an element by what it says, write text=<its text>)`);
  }
}

/** The elements `selector` names, once there is one: waits up to `timeout`. */
async function findAll(selector: string, timeout = FIND_WAIT_MS): Promise<Element[]> {
  const until = performance.now() + timeout;
  for (;;) {
    const found = matches(selector);
    if (found.length) return found;
    if (performance.now() >= until) throw new Error(`nothing matches ${selector}${timeout ? ` after ${seconds(timeout)}` : ""}`);
    await tick(50);
  }
}

const find = async (selector: string, timeout?: number) => (await findAll(selector, timeout))[0];

/** A point of an element, in the frame's window, with the element scrolled to where it can be reached. */
function pointsOf(el: Element, ...places: ([Coord, Coord] | undefined)[]): { x: number; y: number }[] {
  el.scrollIntoView({ block: "center", inline: "center" });
  const r = el.getBoundingClientRect();
  if (!r.width && !r.height) throw new Error(`${describe(el)} has no size: it is not shown`);
  return places.map((at) => ({ x: r.left + along(at?.[0], r.width), y: r.top + along(at?.[1], r.height) }));
}

/** What a person's pointer would touch at a point: the topmost element there. */
const under = (p: { x: number; y: number }, fallback: Element) => document.elementFromPoint(p.x, p.y) ?? fallback;

/** Dispatch one event; false when a listener cancelled it (`preventDefault`). */
function fire(target: Element, type: string, p: { x: number; y: number }, buttons: number): boolean {
  const init = { bubbles: !/(enter|leave)$/.test(type), cancelable: true, composed: true, view: window, clientX: p.x, clientY: p.y, screenX: p.x, screenY: p.y, button: 0, buttons };
  const pointer = type.startsWith("pointer") && typeof PointerEvent === "function";
  return target.dispatchEvent(pointer ? new PointerEvent(type, { ...init, pointerId: 1, pointerType: "mouse", isPrimary: true }) : new MouseEvent(type, init));
}

/**
 * A pointer event and then the mouse event a browser sends after it:
 * libraries listen to one family or the other (Vega to pointer events,
 * d3-drag to mouse events). `mouse` false leaves the mouse event out.
 * Returns whether the pointer event went uncancelled.
 */
function both(target: Element, kind: "move" | "down" | "up" | "over" | "enter", p: { x: number; y: number }, buttons: number, mouse = true): boolean {
  const kept = fire(target, `pointer${kind}`, p, buttons);
  if (mouse) fire(target, `mouse${kind}`, p, buttons);
  return kept;
}

/**
 * Press the button at `p`. As in a browser, a `pointerdown` that a listener
 * cancels (Vega cancels the events its charts handle) is followed by no
 * mouse events until the button is up again: the answer is whether the
 * moves and the release of this press still get theirs. Code that waits for
 * a `mouseup` on such a chart never hears one, here as for a person.
 */
function pressAt(target: Element, p: { x: number; y: number }): boolean {
  const mouse = fire(target, "pointerdown", p, 1);
  if (mouse) fire(target, "mousedown", p, 1);
  return mouse;
}

let captureSafe = false;
/** A pointer made here is not one the browser knows, so capturing it throws: let a library that captures the pointer carry on without. */
function allowCapture(): void {
  if (captureSafe || typeof Element === "undefined") return;
  captureSafe = true;
  for (const name of ["setPointerCapture", "releasePointerCapture"] as const) {
    const real = Element.prototype[name];
    Element.prototype[name] = function (this: Element, id: number) {
      try {
        real.call(this, id);
      } catch {
        /* not a pointer of the browser's */
      }
    };
  }
}

/** Where a step landed, when that is not the element it named: something covers it. */
function landed(el: Element, hit: Element): string {
  return el.contains(hit) || hit.contains(el) ? "" : `, which landed on ${describe(hit)} over it`;
}

async function click(selector: string, at?: [Coord, Coord]): Promise<Partial<StepResult>> {
  const el = await find(selector);
  const [p] = pointsOf(el, at);
  const hit = under(p, el);
  both(hit, "over", p, 0);
  both(hit, "move", p, 0);
  await nextTask();
  const mouse = pressAt(hit, p);
  (hit.closest("a[href],button,input,select,textarea,[tabindex],[contenteditable]") as HTMLElement | null)?.focus();
  await nextTask();
  both(hit, "up", p, 0, mouse);
  fire(hit, "click", p, 0);
  return { said: `clicked ${describe(el)} at ${Math.round(p.x)},${Math.round(p.y)}${landed(el, hit)}` };
}

async function hover(selector: string, at?: [Coord, Coord]): Promise<Partial<StepResult>> {
  const el = await find(selector);
  const [p] = pointsOf(el, at);
  const hit = under(p, el);
  both(hit, "over", p, 0);
  both(hit, "enter", p, 0);
  both(hit, "move", p, 0);
  return { said: `pointer over ${describe(el)} at ${Math.round(p.x)},${Math.round(p.y)}${landed(el, hit)}` };
}

async function drag(selector: string, from: [Coord, Coord], to: [Coord, Coord], moves = 8): Promise<Partial<StepResult>> {
  const el = await find(selector);
  const [a, b] = pointsOf(el, from, to);
  const n = Math.max(1, Math.min(60, Math.round(moves)));
  const start = under(a, el);
  both(start, "over", a, 0);
  both(start, "move", a, 0);
  await nextTask();
  const mouse = pressAt(start, a);
  await nextTask();
  for (let i = 1; i <= n; i++) {
    const p = { x: a.x + ((b.x - a.x) * i) / n, y: a.y + ((b.y - a.y) * i) / n };
    both(under(p, start), "move", p, 1, mouse);
    await frame();
  }
  both(under(b, start), "up", b, 0, mouse);
  const r = (p: { x: number; y: number }) => `${Math.round(p.x)},${Math.round(p.y)}`;
  const quiet = mouse ? "" : " (the page cancelled the pointerdown, so no mouse events followed: only pointer events)";
  return { said: `dragged on ${describe(el)} from ${r(a)} to ${r(b)} in ${n} moves${landed(el, start)}${quiet}` };
}

/** Set a field's value the way typing does, so a framework that watches the property (React) sees the change. */
function setValue(el: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement, value: string): void {
  const proto = el instanceof HTMLInputElement ? HTMLInputElement.prototype : el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLSelectElement.prototype;
  Object.getOwnPropertyDescriptor(proto, "value")!.set!.call(el, value);
  el.dispatchEvent(new Event("input", { bubbles: true }));
  el.dispatchEvent(new Event("change", { bubbles: true }));
}

async function fill(selector: string, value: string): Promise<Partial<StepResult>> {
  const el = await find(selector);
  if (el instanceof HTMLSelectElement) {
    const option = Array.from(el.options).find((o) => o.value === value || o.text.trim() === value);
    if (!option) throw new Error(`${describe(el)} has no option ${JSON.stringify(value)}: it has ${Array.from(el.options, (o) => JSON.stringify(o.value)).join(", ")}`);
    setValue(el, option.value);
    return { said: `picked ${JSON.stringify(option.value)} in ${describe(el)}` };
  }
  if (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement) {
    if (el instanceof HTMLInputElement && ["checkbox", "radio", "file", "button", "submit"].includes(el.type))
      throw new Error(`${describe(el)} is a ${el.type} input: click it instead`);
    if (el.disabled || el.readOnly) throw new Error(`${describe(el)} is ${el.disabled ? "disabled" : "read-only"}`);
    el.focus();
    setValue(el, value);
    return { said: `typed ${JSON.stringify(value)} into ${describe(el)}${el.value === value ? "" : `, which holds ${JSON.stringify(el.value)}`}` };
  }
  if (el instanceof HTMLElement && el.isContentEditable) {
    el.focus();
    el.textContent = value;
    el.dispatchEvent(new Event("input", { bubbles: true }));
    return { said: `typed ${JSON.stringify(value)} into ${describe(el)}` };
  }
  throw new Error(`${describe(el)} is not something to type in`);
}

async function press(text: string, on?: string): Promise<Partial<StepResult>> {
  const target = on ? await find(on) : (document.activeElement ?? document.body);
  const key = keyOf(text);
  for (const type of ["keydown", "keyup"]) target.dispatchEvent(new KeyboardEvent(type, { ...key, bubbles: true, cancelable: true, composed: true }));
  return { said: `pressed ${text} on ${describe(target)}` };
}

async function waitFor(selector: string, timeout = WAIT_FOR_MS): Promise<Partial<StepResult>> {
  const started = performance.now();
  const el = await find(selector, Math.max(0, Math.min(15000, timeout)));
  return { said: `${describe(el)} was there after ${seconds(performance.now() - started)}` };
}

async function read(selector: string): Promise<Partial<StepResult>> {
  const all = await findAll(selector);
  const el = all[0];
  const r = el.getBoundingClientRect();
  const text = ((el as HTMLElement).innerText ?? el.textContent ?? "").replace(/[ \t]+/g, " ").replace(/\s*\n\s*/g, "\n").trim();
  const out: Record<string, unknown> = {
    matches: all.length,
    element: describe(el),
    text: text.length > 2000 ? `${text.slice(0, 2000)}…` : text,
    box: { x: Math.round(r.left), y: Math.round(r.top), width: Math.round(r.width), height: Math.round(r.height) },
  };
  if (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement || el instanceof HTMLSelectElement) out.value = el.value;
  if (el instanceof HTMLInputElement && (el.type === "checkbox" || el.type === "radio")) out.checked = el.checked;
  if (el instanceof HTMLCanvasElement) out.canvas = { width: el.width, height: el.height };
  return { value: valueText(out) };
}

/** What an `eval` step sees besides the frame's own globals. */
export interface EvalScope {
  /** The Vega charts on the page: `{el, view, spec, vgSpec}` each, so `charts[0].view.signal("brush")` reads a signal. */
  charts: unknown[];
}

/** An expression's value (awaited), or, for code that is statements, what it returns. */
export async function evaluate(code: string, scope: EvalScope): Promise<unknown> {
  let fn: (charts: unknown[]) => Promise<unknown>;
  try {
    fn = new Function("charts", `"use strict"; return (async () => (\n${code}\n))();`) as typeof fn;
  } catch (e) {
    if (!(e instanceof SyntaxError)) throw e;
    fn = new Function("charts", `"use strict"; return (async () => {\n${code}\n})();`) as typeof fn;
  }
  return fn(scope.charts);
}

async function run(step: ViewStep, scope: () => EvalScope): Promise<Partial<StepResult>> {
  if ("click" in step) return click(step.click, step.at);
  if ("hover" in step) return hover(step.hover, step.at);
  if ("fill" in step) return fill(step.fill, step.value);
  if ("press" in step) return press(step.press, step.on);
  if ("drag" in step) return drag(step.drag, step.from, step.to, step.moves);
  if ("wait_for" in step) return waitFor(step.wait_for, step.timeout);
  if ("wait_ms" in step) {
    const ms = Math.max(0, Math.min(15000, Number(step.wait_ms) || 0));
    await tick(ms);
    return { said: `waited ${seconds(ms)}` };
  }
  if ("eval" in step) return { value: valueText(await evaluate(step.eval, scope())) };
  if ("read" in step) return read(step.read);
  throw new Error(`not a step: one of ${STEP_ACTIONS.join(", ")}`);
}

/**
 * Run `steps` in order, stopping at the first that can't be done: the
 * result has one entry per step that ran. `now` is the frame's clock (ms
 * since it loaded); `scope` is asked before each `eval`.
 */
export async function runSteps(steps: ViewStep[], scope: () => EvalScope, now: () => number = () => performance.now()): Promise<StepResult[]> {
  allowCapture();
  const out: StepResult[] = [];
  for (const step of steps) {
    const ms = Math.round(now());
    try {
      out.push({ ok: true, ms, ...(await run(step, scope)) });
    } catch (e) {
      out.push({ ok: false, ms, error: e instanceof Error ? e.message : String(e) });
      break;
    }
    await frame(); // what the step set off gets to start before the next one
  }
  return out;
}
