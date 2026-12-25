/**
 * A cron in words ("Weekdays at 17:00"), for the ones people write most; null
 * for any other, which is shown as it is written. The time is on the
 * project's clock, as the cron is. Pure, so it is tested on its own
 * (cron.test.ts).
 */
export function cronWords(cron: string): string | null {
  const fields = cron.trim().split(/\s+/);
  if (fields.length !== 5) return null;
  const [minute, hour, day, month, weekday] = fields;
  if (month !== "*") return null;
  const everyDay = day === "*" && weekday === "*";

  if (hour === "*" && everyDay) {
    if (minute === "*") return "Every minute";
    const n = step(minute, 60);
    if (n) return n === 1 ? "Every minute" : `Every ${n} minutes`;
    const m = number(minute, 0, 59);
    return m === null ? null : m === 0 ? "Every hour" : `Every hour at :${two(m)}`;
  }

  const m = number(minute, 0, 59);
  if (m === null) return null;
  const hours = step(hour, 24);
  if (hours && everyDay) {
    const each = hours === 1 ? "Every hour" : `Every ${hours} hours`;
    return m ? `${each} at :${two(m)}` : each;
  }

  const at = hour.split(",").map((h) => number(h, 0, 23));
  if (at.length > 3 || at.some((h) => h === null)) return null;
  const times = `at ${and((at as number[]).map((h) => `${two(h)}:${two(m)}`))}`;
  if (everyDay) return `Every day ${times}`;
  if (weekday === "*") {
    const d = number(day, 1, 31);
    return d === null ? null : `Day ${d} of each month ${times}`;
  }
  // Both a day of the month and a weekday: cron runs on either, which no short phrase says.
  if (day !== "*") return null;
  const days = weekdays(weekday);
  if (!days) return null;
  const set = days.join();
  if (days.length === 7) return `Every day ${times}`;
  return `${set === "1,2,3,4,5" ? "Weekdays" : set === "0,6" ? "Weekends" : and(days.map((d) => `${DAYS[d]}s`))} ${times}`;
}

const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

const two = (n: number) => String(n).padStart(2, "0");
const and = (words: string[]) => (words.length < 2 ? words.join("") : `${words.slice(0, -1).join(", ")} and ${words[words.length - 1]}`);

/** A field that is one number in its range, else null. */
function number(field: string, least: number, most: number): number | null {
  if (!/^\d{1,2}$/.test(field)) return null;
  const n = Number(field);
  return n >= least && n <= most ? n : null;
}

/** `n` of a field "every n" that comes round evenly (every 15 minutes, not every 7), else null. */
function step(field: string, of: number): number | null {
  const n = Number(/^\*\/(\d{1,2})$/.exec(field)?.[1] ?? 0);
  return n && of % n === 0 && n < of ? n : null;
}

/** The days a weekday field names, Sunday (0) first: numbers (7 is Sunday too), names, lists and ranges. Null for any other. */
function weekdays(field: string): number[] | null {
  const one = (s: string) => (/^[0-7]$/.test(s) ? Number(s) : DAYS.findIndex((d) => d.slice(0, 3).toLowerCase() === s.toLowerCase()));
  const days = new Set<number>();
  for (const part of field.split(",")) {
    const ends = part.split("-").map(one);
    if (ends.length > 2 || ends.some((d) => d < 0)) return null;
    const [from, to = from] = ends;
    if (to < from) return null;
    for (let d = from; d <= to; d++) days.add(d % 7);
  }
  return [...days].sort((a, b) => a - b);
}
