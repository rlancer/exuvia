import type { ReactNode } from "react";

export interface Account {
  connected: boolean;
  environment: string;
  cash: number;
  in_positions: number;
}

export interface Position {
  ticker: string;
  contracts: number;
  cost: number;
  profit: number;
  fees: number;
}

export interface Series {
  series: string;
  markets: number;
  fees: number;
  profit: number;
}

const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const signed = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", signDisplay: "exceptZero" });

interface Props {
  account: Account;
  positions: Position[];
  series: Series[];
  refresh: ReactNode;
}

export function Results({ account, positions, series, refresh }: Props) {
  const open = positions.filter(p => p.contracts !== 0 && p.cost !== 0);
  const total = series.reduce((sum, s) => sum + s.profit, 0);
  const widest = Math.max(...series.map(s => Math.abs(s.profit)), 0.01);

  return (
    <>
      <header>
        <div>
          <h1>{series.length ? `${signed.format(total)} after fees` : "No trades yet"}</h1>
          <p>
            {account.environment === "demo" ? "Kalshi demo account, play money" : "Kalshi account"} · realized profit on{" "}
            {positions.length.toLocaleString()} {positions.length === 1 ? "market" : "markets"}
          </p>
        </div>
        {refresh}
      </header>

      <dl className="balance">
        <div><dt>Cash</dt><dd>{usd.format(account.cash)}</dd></div>
        <div><dt>In positions</dt><dd>{usd.format(account.in_positions)}</dd></div>
        <div><dt>Open markets</dt><dd>{open.length}</dd></div>
      </dl>

      {series.length > 0 && (
        <div className="table">
          <table>
            <thead>
              <tr><th>Series</th><th className="bar">Profit after fees</th><th aria-label="Amount" /><th>Fees</th><th>Markets</th></tr>
            </thead>
            <tbody>
              {series.map(s => (
                <tr key={s.series}>
                  <th>{s.series}</th>
                  <td className="bar">
                    <i className={s.profit < 0 ? "loss" : "gain"} style={{ width: `${(Math.abs(s.profit) / widest) * 50}%` }} />
                  </td>
                  <td>{signed.format(s.profit)}</td>
                  <td>{usd.format(s.fees)}</td>
                  <td>{s.markets}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
