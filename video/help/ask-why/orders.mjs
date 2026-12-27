/**
 * The shop's orders, all invented: seeded, so every take has the same numbers.
 *
 * In the South about as many items are sold each month, but from April on more and more
 * of them are espresso sets, the dearest thing in the shop, so revenue climbs. The other
 * regions stay about where they were. That is what the video's narration says.
 */
const PRICES = { mug: 14, teapot: 38, "espresso set": 120 };
const ITEMS = { North: 330, East: 260, South: 300, West: 210 }; // a month

export function ordersCsv(months) {
  let seed = 20261;
  const random = () => ((seed = (seed * 48271) % 2147483647) / 2147483647);
  const lines = ["order_id,date,region,product,units,unit_price"];
  let id = 1000;
  for (let m = 1; m <= months; m++) {
    const days = new Date(Date.UTC(2026, m, 0)).getUTCDate();
    for (const [region, items] of Object.entries(ITEMS)) {
      const espresso = region === "South" ? 0.05 + Math.max(0, m - 3) * 0.045 : 0.06;
      for (let left = Math.round(items * (0.97 + random() * 0.06)); left > 0; ) {
        const units = Math.min(left, 1 + Math.floor(random() * 3));
        const r = random();
        const product = r < espresso ? "espresso set" : r < espresso + 0.22 ? "teapot" : "mug";
        const day = `2026-${String(m).padStart(2, "0")}-${String(1 + Math.floor(random() * days)).padStart(2, "0")}`;
        lines.push([id++, day, region, product, units, PRICES[product]].join(","));
        left -= units;
      }
    }
  }
  return lines.join("\n") + "\n";
}
