// Plays the compare page's two servers (src/components/Servers.astro).
//
// Each has five scenes. Where a server is, is a scene and how far through it is
// (0 to 1), and `before` and `after` draw it for any such place, so a scene can
// be gone to directly and never depends on what was drawn earlier. Time moves it
// along while the server is on the screen, once through, and then it stays at
// the end. Picking a scene plays that one and stops there. Under
// prefers-reduced-motion nothing plays: picking a scene shows its end.
//
// Adding an app to the first server is the reader's own: from then until a scene
// is picked, what is on it is kept in `mine`.
import firm from "../assets/firm.json";

export const SERVER_GB = 8;
export const DOT_MB = 16;
/** An app's dots, across. */
export const COLUMNS = 14;
export const dots = (mb: number) => Math.round(mb / DOT_MB);
export const gb = (mb: number) => (mb / 1024).toFixed(1);

const { rows: ROWS, service, hub } = firm;
const APPS = hub.apps;
/** How many apps that each hold a copy of the data the server has room for. */
export const FIT = Math.min(APPS.length - 1, Math.floor((SERVER_GB * 1024) / service.table_mb));

const clamp = (v: number) => Math.min(1, Math.max(0, v));
/** How far v is from a to b, 0 to 1. */
const part = (v: number, a: number, b: number) => clamp((v - a) / (b - a));
const number = (n: number) => Math.round(n).toLocaleString("en-US");
const name = (app: number) => APPS[app].name;
/** Seconds an app the reader adds takes to fill. */
const FILL = 1.3;

type Draw = {
  /** Seconds each scene takes. */
  lengths: number[];
  render(scene: number, p: number): void;
  /** The reader's own doing, drawn again while it moves; false once it is over. */
  moving?(now: number): boolean;
  /** Forget it, as a scene is picked. */
  release?(): void;
};

/** Text and attributes are only written when they change. */
const text = (el: Element, value: string) => void (el.textContent !== value && (el.textContent = value));
const flag = (el: Element, attribute: string, on: boolean) => void (el.hasAttribute(attribute) !== on && el.toggleAttribute(attribute, on));

function gauge(root: HTMLElement) {
  const [label, bar] = [root.querySelector("[data-memory]")!, root.querySelector<HTMLElement>("[data-gauge]")!];
  return (mb: number) => {
    text(label, `Memory: ${gb(mb)} of ${SERVER_GB} GB`);
    bar.style.setProperty("--part", (mb / 1024 / SERVER_GB).toFixed(4));
  };
}

// ---- a service per app -----------------------------------------------------------

/** An app in a box, and how much of its data it has read. */
type Tenant = { app: number; full: number };
type House = { boxes: (Tenant | null)[]; outside: { app: number; killed: boolean }[] };

/** The first `count` apps, all read; the last of them only `last` of the way. */
const housed = (count: number, last = 1): House => ({
  boxes: Array.from({ length: FIT }, (_, i) => (i < count ? { app: i, full: i === count - 1 ? last : 1 } : null)),
  outside: [],
});

function before(root: HTMLElement, touched: () => void): Draw {
  const { doors, homes } = JSON.parse(root.dataset.facts!) as { doors: string[]; homes: string[] };
  const boxes = [...root.querySelectorAll<HTMLElement>("[data-box]")].map((el) => ({
    el,
    name: el.querySelector("[data-name]")!,
    dots: el.querySelector<HTMLElement>("[data-dots]")!,
    foot: el.querySelector("[data-foot]")!,
  }));
  const [queue, log, said] = [root.querySelector<HTMLElement>("[data-outside]")!, root.querySelector("[data-log]")!, root.querySelector("[data-said]")!];
  const [server, room] = [root.querySelector(".server")!, root.querySelector("[data-room]")!];
  const [left, leftFoot] = [room.querySelector("[data-name]")!, room.querySelector("[data-foot]")!];
  const add = root.querySelector<HTMLButtonElement>("[data-add]")!;
  const memory = gauge(root);
  const each = dots(service.table_mb);

  /** The box whose app has just been killed, while that is news. */
  let hit = -1;

  /** `foot` says what is under an app's dots, and whether it is something to be done. */
  function draw(house: House, line: string, foot?: (app: number) => [string, boolean]) {
    let held = 0;
    boxes.forEach(({ el, name: title, dots: grid, foot: under }, i) => {
      const tenant = house.boxes[i];
      flag(el, "data-on", !!tenant);
      const lit = tenant ? Math.round(each * tenant.full) : 0;
      grid.style.setProperty("--full", String(Math.floor(lit / COLUMNS)));
      grid.style.setProperty("--rest", String(lit % COLUMNS));
      held += tenant ? tenant.full * service.table_mb : 0;
      const [says, ask] = !tenant ? ["", false] : tenant.full < 1 ? ["reading…", false] : (foot?.(tenant.app) ?? [`holds ${gb(service.table_mb)} GB`, false]);
      if (tenant) text(title, name(tenant.app));
      text(under, says);
      flag(el, "data-ask", ask);
      flag(el, "data-hit", i === hit);
    });
    const key = house.outside.map((o) => `${o.app}${o.killed}`).join();
    if (queue.dataset.key !== key) {
      queue.dataset.key = key;
      queue.replaceChildren(
        ...house.outside.map(({ app, killed }) => {
          const li = document.createElement("li");
          li.textContent = name(app);
          li.toggleAttribute("data-killed", killed);
          return li;
        }),
      );
      flag(queue.parentElement!, "data-none", !house.outside.length);
    }
    memory(held);
    text(log, line);
    flag(server, "data-oom", hit >= 0);
    const packed = !house.boxes.includes(null);
    text(left, packed ? "What is left" : "A dot of light");
    text(leftFoot, packed ? `${gb(SERVER_GB * 1024 - FIT * service.table_mb)} GB, not enough` : `is ${DOT_MB} MB of memory in use`);
    const count = house.boxes.filter(Boolean).length + house.outside.length;
    text(add, count < APPS.length ? "Add an app" : `Restart ${name(house.outside[0].app)}`);
  }

  /** The third app was killed for the first one that didn't fit. */
  const VICTIM = 2;
  const swapped = (full: number): House => {
    const house = housed(FIT);
    house.boxes[VICTIM] = { app: FIT, full };
    house.outside = [{ app: VICTIM, killed: true }];
    return house;
  };

  let shown: House = housed(FIT);
  let mine: { house: House; box: number; since: number; line: string; killed: boolean } | null = null;
  let kills = 0;

  add.hidden = false;
  add.addEventListener("click", () => {
    touched();
    const now = performance.now() / 1000;
    const house: House = { boxes: shown.boxes.map((t) => t && { ...t, full: 1 }), outside: [...shown.outside] };
    const here = [...house.boxes.map((t) => t?.app), ...house.outside.map((o) => o.app)];
    // An app nobody has seen yet, or else the one that has been down the longest.
    const next = APPS.findIndex((_, app) => !here.includes(app));
    const app = next >= 0 ? next : house.outside.shift()!.app;
    let box = house.boxes.indexOf(null);
    let line = `${name(app)} reads ${number(ROWS)} orders into a copy of its own.`;
    const killed = box < 0;
    if (killed) {
      box = (VICTIM + kills++ * 3) % FIT;
      const victim = house.boxes[box]!.app;
      house.outside.push({ app: victim, killed: true });
      line = `Out of memory. The system killed ${name(victim)} to make room for ${name(app)}.`;
    }
    house.boxes[box] = { app, full: 0 };
    mine = { house, box, since: now, line, killed };
    shown = house;
    draw(shown, line);
    text(said, line);
  });

  return {
    lengths: [6.5, 5.5, 8, 5.5, 6],
    release: () => void ((mine = null), (kills = 0)),
    moving(now) {
      if (!mine) return false;
      const full = calm() ? 1 : clamp((now - mine.since) / FILL);
      mine.house.boxes[mine.box]!.full = full;
      shown = mine.house;
      hit = mine.killed && full < 1 ? mine.box : -1;
      draw(shown, mine.line);
      return full < 1;
    },
    render(scene, p) {
      hit = scene === 2 && p >= 0.6 && p < 0.78 ? VICTIM : -1;
      if (scene === 0) {
        const read = part(p, 0.04, 0.74);
        shown = housed(1, read);
        const seconds = (read * service.read_s).toFixed(1);
        draw(shown, read < 1 ? `Somebody opens ${name(0)}. Reading order ${number(read * ROWS)} of ${number(ROWS)}: ${seconds} seconds.` : `${seconds} seconds later it draws its ${APPS[0].rows} bars. The next person waits as long.`, () => [`${APPS[0].rows} bars`, false]);
      } else if (scene === 1) {
        const count = 1 + +(p > 0.3) + +(p > 0.58);
        shown = housed(count, count === 1 ? 1 : part(p, count === 2 ? 0.3 : 0.58, count === 2 ? 0.5 : 0.78));
        draw(shown, count === 1 ? `Kept in memory, it opens at once. It holds ${gb(service.table_mb)} GB to do it.` : `${count === 2 ? "Two" : "Three"} apps, and ${count === 2 ? "two" : "three"} copies of the same orders.`);
      } else if (scene === 2) {
        const come = part(p, 0, 0.42) * (FIT - 3);
        const count = Math.min(FIT, 3 + Math.ceil(come));
        if (p < 0.6) {
          shown = housed(count, come % 1 || 1);
          if (p > 0.48) shown.outside = [{ app: FIT, killed: false }];
          draw(shown, p > 0.48 ? `${name(FIT)} is next, and there is no room for it.` : `${count} apps, ${count} Docker images, ${count} services running all day.`);
        } else {
          shown = swapped(part(p, 0.62, 0.85));
          draw(shown, `Out of memory. The system killed ${name(VICTIM)} to make room for ${name(FIT)}.`);
        }
      } else if (scene === 3) {
        shown = swapped(1);
        // First how each one decides who gets in, then what has to change.
        const asked = part(p, 0.4, 0.8) * FIT;
        draw(shown, p < 0.4 ? "Every app has its own idea of who may open it." : `Ada joins the company. That is ${FIT + 1} apps to change, each in its own way.`, (app) =>
          shown.boxes.findIndex((t) => t?.app === app) < asked ? ["+ add Ada", true] : [doors[app], false],
        );
      } else {
        shown = swapped(1);
        draw(shown, p < 0.5 ? "The code is wherever the person who wrote it left it." : "The person who wrote Price bands has left. Which file is the one that runs?", (app) => [homes[app], p >= 0.5 && app === 7]);
      }
    },
  };
}

// ---- one hub -----------------------------------------------------------------------

function after(root: HTMLElement, touched: () => void): Draw {
  const { savers } = JSON.parse(root.dataset.facts!) as { savers: string[] };
  const tiles = [...root.querySelectorAll<HTMLButtonElement>("[data-tile]")].map((el) => ({ el, foot: el.querySelector("[data-foot]")! }));
  const used = [...root.querySelectorAll<HTMLElement>("[data-used] i")];
  const [log, said, free, disk] = [root.querySelector("[data-log]")!, root.querySelector("[data-said]")!, root.querySelector("[data-free]")!, root.querySelector(".disk")!];
  const memory = gauge(root);
  const answer = (app: number) => `${APPS[app].rows} rows, ${APPS[app].open_s.toFixed(2)} s`;

  /** With the first `open` apps opened. Memory is the most the hub has held by then. */
  function draw(open: number, now: number, line: string, foot: (app: number) => string = answer, onDisk = false) {
    tiles.forEach(({ el, foot: under }, i) => {
      flag(el, "data-on", i < open);
      flag(el, "data-now", now === i || now === ALL);
      text(under, foot(i));
    });
    const held = Math.max(...hub.held_mb.slice(0, open + 1));
    const lit = dots(held);
    used.forEach((dot, i) => flag(dot, "data-off", i >= lit));
    memory(held);
    text(free, `${gb(SERVER_GB * 1024 - held)} GB free`);
    flag(disk, "data-now", onDisk);
    text(log, line);
  }
  const [ALL, NONE] = [-2, -1];
  const opened = (app: number) => `${name(app)} asked for its answer. It got ${APPS[app].rows} rows out of ${number(ROWS)} in ${APPS[app].open_s.toFixed(2)} seconds.`;

  let mine: number | null = null;
  tiles.forEach(({ el }, i) =>
    el.addEventListener("click", () => {
      touched();
      mine = i;
      text(said, opened(i));
    }),
  );
  return {
    lengths: [9, 4.5, 4.5, 5, 5],
    release: () => void (mine = null),
    moving() {
      if (mine !== null) draw(APPS.length, mine, opened(mine));
      return false;
    },
    render(scene, p) {
      const all = APPS.length;
      if (scene === 0) {
        const at = Math.floor(part(p, 0.06, 0.94) * all);
        if (p < 0.06) draw(0, NONE, "The data was read before anybody came in.");
        else draw(Math.min(all, at + 1), at < all ? at : NONE, opened(Math.min(all - 1, at)));
      } else if (scene === 1) draw(all, NONE, `${all} tables, all on disk. Opening an app reads the part it asks for.`, answer, true);
      else if (scene === 2) draw(all, NONE, `All ${all} apps have been opened. The hub never held more than ${gb(hub.peak_mb)} GB.`);
      else if (scene === 3) {
        const added = p > 0.4;
        draw(all, added ? ALL : NONE, added ? `Ada joins the company. That is one group to change, and all ${all} apps open for Ada.` : `The ${all} apps are in one group, and the group says who can open them.`, () => (added ? "Ada can open it" : "Sales can open it"));
      } else draw(all, NONE, "Each save has an author, a diff and a Restore button.", (app) => `saved by ${savers[app % savers.length]}`);
    },
  };
}

// ---- time --------------------------------------------------------------------------

const reduced = typeof matchMedia === "undefined" ? null : matchMedia("(prefers-reduced-motion: reduce)");
const calm = () => !!reduced?.matches;

export function start(root: HTMLElement) {
  const pause = root.querySelector<HTMLButtonElement>("[data-pause]")!;
  const beats = [...root.querySelectorAll<HTMLElement>("[data-beat]")];
  const buttons = beats.map((beat) => beat.querySelector("button")!);

  /** Where it is; -1 is as the page came, before it has begun. */
  let [scene, p] = [-1, 0];
  /** `tour` goes on to the next scene; `play` ends with this one. */
  let mode: "wait" | "tour" | "play" | "paused" | "still" = calm() ? "still" : "wait";
  let resume: "tour" | "play" = "tour";
  let [seen, frame, last] = [false, 0, 0];

  const touched = () => {
    mode = "still";
    scene = -1;
    mark();
    wake();
  };
  const draw = root.dataset.servers === "before" ? before(root, touched) : after(root, touched);

  function mark() {
    beats.forEach((beat, i) => {
      flag(beat, "data-on", i === scene);
      buttons[i].setAttribute("aria-pressed", String(i === scene));
    });
    pause.hidden = mode === "still" || mode === "wait";
    text(pause, mode === "paused" ? "Play" : "Pause");
  }

  function tick(ms: number) {
    frame = 0;
    if (!seen || document.hidden) return;
    const dt = Math.min(0.1, last ? (ms - last) / 1000 : 0);
    last = ms;
    if (scene < 0) {
      if (draw.moving?.(ms / 1000)) wake();
      return;
    }
    if (mode === "tour" || mode === "play") p += dt / draw.lengths[scene];
    if (p >= 1) {
      if (mode === "tour" && scene < beats.length - 1) [scene, p] = [scene + 1, 0];
      else [mode, p] = ["still", 1];
      mark();
    }
    beats[scene].style.setProperty("--spent", p.toFixed(3));
    draw.render(scene, p);
    if (mode === "tour" || mode === "play") wake();
  }
  function wake() {
    if (!frame && seen && !document.hidden) frame = requestAnimationFrame(tick);
  }

  function go(to: number, how: "tour" | "play") {
    draw.release?.();
    [scene, p, last] = [to, calm() ? 1 : 0, 0];
    mode = calm() ? "still" : how;
    mark();
    wake();
  }
  buttons.forEach((button, i) => button.addEventListener("click", () => go(i, "play")));
  pause.addEventListener("click", () => {
    if (mode === "paused") mode = resume;
    else if (mode === "tour" || mode === "play") [resume, mode] = [mode, "paused"];
    last = 0;
    mark();
    wake();
  });

  // Before it begins there is one empty server, not the full one the page came with.
  if (mode === "wait") draw.render(0, 0);

  const server = root.querySelector(".server")!;
  new IntersectionObserver(
    ([entry]) => {
      seen = entry.isIntersecting;
      last = 0;
      wake();
    },
  ).observe(root);
  // It begins once most of the server can be seen, so that nobody misses the first app.
  const begin = new IntersectionObserver(
    ([entry]) => {
      if (entry.intersectionRatio < Math.min(0.6, (innerHeight * 0.7) / entry.boundingClientRect.height)) return;
      begin.disconnect();
      if (mode === "wait") go(0, "tour");
    },
    { threshold: Array.from({ length: 11 }, (_, i) => i / 10) },
  );
  begin.observe(server);
  document.addEventListener("visibilitychange", () => {
    last = 0;
    wake();
  });
}
