import { describe, expect, it } from "vitest";
import { cronWords } from "./cron";

describe("a cron in words", () => {
  it.each([
    ["0 17 * * 1-5", "Weekdays at 17:00"],
    ["0 17 * * MON-FRI", "Weekdays at 17:00"],
    ["0 6 * * 1", "Mondays at 06:00"],
    ["30 9,16 * * 1,3", "Mondays and Wednesdays at 09:30 and 16:30"],
    ["0 8 * * 6,0", "Weekends at 08:00"],
    ["0 8 * * 6-7", "Weekends at 08:00"],
    ["15 6 * * *", "Every day at 06:15"],
    ["0 9 1 * *", "Day 1 of each month at 09:00"],
    ["*/15 * * * *", "Every 15 minutes"],
    ["0 * * * *", "Every hour"],
    ["5 * * * *", "Every hour at :05"],
    ["0 */4 * * *", "Every 4 hours"],
  ])("%s: %s", (cron, words) => expect(cronWords(cron)).toBe(words));

  it.each(["*/7 * * * *", "0 9 1 * 1", "0 9 * 6 *", "0 9-17 * * *", "0 9 * * 1#2", "0 9 L * *", "@daily", "99 9 * * *", "* 9 * * *", "0 9 * * 5-1", "0 0 6 * * 1"])(
    "%s is left as it is written",
    (cron) => expect(cronWords(cron)).toBeNull(),
  );
});
