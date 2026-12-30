/**
 * A stand-in for Kalshi's API with invented markets and an invented account, seeded, so every take shows the
 * same figures. Kalshi's Developer Agreement forbids sharing its data, so the video never shows any: not a
 * price, not a city, not an account.
 *
 * It answers the requests examples/kalshi/lib/kalshi.py makes. The account ones only with a signature that the
 * recording's own throwaway key made.
 */
import crypto from "node:crypto";
import http from "node:http";

export const CITIES = { HIGHCORAL: "Coral Bay", HIGHPINE: "Pinecrest", HIGHAMBER: "Amber Falls", HIGHFOX: "Foxglove", HIGHSALT: "Saltmarsh", HIGHELDER: "Elder Creek" };
const DAYS = 56;
const HOURS = 36;
const LAST = Date.UTC(2026, 10, 30, 5) / 1000; // the last market's close
const ROOT = "/trade-api/v2";

function mulberry(seed) {
  return () => {
    seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const cdf = (z) => {
  const t = 1 / (1 + 0.2316419 * Math.abs(z));
  const d = 0.3989423 * Math.exp((-z * z) / 2) * t * (0.3193815 + t * (-0.3565638 + t * (1.781478 + t * (-1.821256 + t * 1.330274))));
  return z > 0 ? 1 - d : d;
};

/** Forecasts that sharpen hour by hour, and prices that are the chance each forecast gives a market. */
function invent() {
  const random = mulberry(20261130);
  const normal = () => Math.sqrt(-2 * Math.log(1 - random())) * Math.cos(2 * Math.PI * random());
  const left = (h) => 0.35 + 0.085 * h; // degrees the high can still move, h hours before the close
  const markets = [];
  const candles = new Map();
  Object.entries(CITIES).forEach(([series, city], c) => {
    for (let day = 0; day < DAYS; day++) {
      const close = LAST - day * 86400;
      const date = new Date((close - 86400) * 1000);
      const usual = 58 + c * 5 + 6 * Math.sin(day / 9 + c);
      const forecast = [usual + normal() * 1.5];
      for (let h = HOURS; h > 0; h--) forecast.push(forecast.at(-1) + normal() * Math.sqrt(left(h) ** 2 - left(h - 1) ** 2));
      const high = forecast.at(-1) + normal() * left(0);
      const low = Math.round(usual) - 4;
      const event = `${series}-${date.toISOString().slice(2, 10).replaceAll("-", "")}`;
      const on = date.toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
      for (let b = 0; b < 6; b++) {
        const from = b === 0 ? -Infinity : low + 2 * (b - 1);
        const to = b === 5 ? Infinity : low + 2 * b;
        const ticker = `${event}-B${b}`;
        const range = b === 0 ? `below ${to}°` : b === 5 ? `${from}° or above` : `${from}–${to - 1}°`;
        markets.push({
          ticker, event_ticker: event, series, title: `Will the high in ${city} be ${range} on ${on}?`,
          close_time: new Date(close * 1000).toISOString(), result: high >= from && high < to ? "yes" : "no",
          volume_fp: (400 + random() * 9000).toFixed(2),
        });
        candles.set(ticker, forecast.slice(0, HOURS).map((f, i) => {
          const h = HOURS - i;
          const fair = cdf((to - f) / left(h)) - cdf((from - f) / left(h));
          const mid = Math.min(98, Math.max(2, Math.round(fair * 100 + normal() * 1.2)));
          return {
            end_period_ts: close - h * 3600, volume_fp: (random() * 300).toFixed(2),
            yes_bid: { close_dollars: ((mid - 1) / 100).toFixed(4) }, yes_ask: { close_dollars: ((mid + 1) / 100).toFixed(4) },
          };
        }));
      }
    }
  });
  return { markets, candles };
}

/** Series, markets traded, profit before fees, fees, and what is still held: [contracts, cost]. */
const TRADED = [
  ["HIGHCORAL", 14, 86.4, 9.12, [40, 12.8]],
  ["HIGHFOX", 9, 41.75, 5.36, [-25, 9.5]],
  ["HIGHPINE", 11, 23.1, 6.04, null],
  ["HIGHSALT", 6, 3.2, 4.18, [30, 6.6]],
  ["HIGHELDER", 8, -18.6, 4.72, null],
  ["HIGHAMBER", 12, -37.9, 7.45, null],
];

function positions() {
  const row = (ticker, n, cost, profit, fees) => ({
    ticker, position_fp: n.toFixed(2), market_exposure_dollars: cost.toFixed(6), realized_pnl_dollars: profit.toFixed(6), fees_paid_dollars: fees.toFixed(6),
  });
  return TRADED.flatMap(([series, count, profit, fees, held]) =>
    Array.from({ length: count }, (_, i) => {
      // One market carries what the even split of the others leaves over.
      const share = (total) => (i ? Math.round((total / count) * 100) / 100 : total - (count - 1) * (Math.round((total / count) * 100) / 100));
      return row(`${series}-T${i}`, held && i === 0 ? held[0] : 0, held && i === 0 ? held[1] : 0, share(profit), share(fees));
    }),
  );
}

/** Serves it on 127.0.0.1:port. `key` is { id, publicKey }, the only key whose account requests are answered. */
export async function serveMarket(port, key) {
  const { markets, candles } = invent();
  const answer = (url, headers) => {
    const path = url.pathname.slice(ROOT.length);
    if (path === "/markets") return { markets: markets.filter((m) => m.series === url.searchParams.get("series_ticker")), cursor: "" };
    if (path === "/markets/candlesticks")
      return { markets: url.searchParams.get("market_tickers").split(",").map((t) => ({ market_ticker: t, candlesticks: candles.get(t) ?? [] })) };
    const signed = Buffer.from(`${headers["kalshi-access-timestamp"]}GET${url.pathname}`);
    const signature = Buffer.from(headers["kalshi-access-signature"] ?? "", "base64");
    if (headers["kalshi-access-key"] !== key.id || !crypto.verify(null, signed, key.publicKey, signature)) return null;
    if (path === "/portfolio/balance") return { balance_dollars: "412.3600", portfolio_value_dollars: "31.4500" };
    if (path === "/portfolio/positions") return { market_positions: positions(), cursor: "" };
    if (path === "/historical/positions") return { market_positions: [], cursor: "" };
  };
  const server = http.createServer((req, res) => {
    const url = new URL(req.url, "http://127.0.0.1");
    const body = req.method === "GET" ? answer(url, req.headers) : undefined;
    const status = body ? 200 : body === null ? 401 : 404;
    // About as long as a request over the internet takes.
    setTimeout(() => res.writeHead(status, { "content-type": "application/json" }).end(JSON.stringify(body ?? {})), 120);
  });
  await new Promise((resolve) => server.listen(port, "127.0.0.1", resolve));
  return server;
}
