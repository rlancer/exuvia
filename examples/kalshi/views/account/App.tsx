import { useState } from "react";
import { rows, run, useParams, useRun, useSession, useTable } from "exuvia";
import { Setup } from "./Setup";
import { Results, type Account, type Position, type Series } from "./Results";
import "./styles.css";

export default function App() {
  const account = useTable("account");
  const positions = useTable("positions");
  const series = useTable("pnl_by_series");
  const { actions } = useSession();
  const [params] = useParams();
  const [request, setRequest] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const tracked = useRun(request);
  const busy = tracked?.status === "queued" || tracked?.status === "running";

  // The key is no input of a node's code, so a new one does not make its output stale: refresh runs them anyway.
  async function read() {
    setProblem(null);
    try {
      const started = await run(["account", "positions", "pnl_by_series"], { refresh: true });
      setRequest(started.requestId);
    } catch (e) {
      setProblem(e instanceof Error ? e.message : String(e));
    }
  }

  const error = problem || (tracked?.status === "failed" ? tracked.error || "The run failed. Its log says why." : null);
  const button = (label: string) =>
    actions.run && <button disabled={busy} onClick={read}>{busy ? "Reading your account…" : label}</button>;
  const me = account.data ? rows<Account>(account.data)[0] : null;

  return (
    <main>
      {error && <p role="alert">{error}</p>}
      {me?.connected ? (
        <Results
          account={me}
          positions={positions.data ? rows<Position>(positions.data) : []}
          series={series.data ? rows<Series>(series.data) : []}
          refresh={button("Refresh")}
        />
      ) : (
        <Setup environment={String(params.kalshi_env ?? "production")} check={button("Read my account")} />
      )}
    </main>
  );
}
