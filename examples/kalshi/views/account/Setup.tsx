import type { ReactNode } from "react";

export function Setup({ environment, check }: { environment: string; check: ReactNode }) {
  const demo = environment === "demo";
  return (
    <>
      <h1>Connect your Kalshi account</h1>
      <p>Your key stays in this project's variables, encrypted. The nodes here only read.</p>
      <ol>
        <li>
          <h2>Make a key on Kalshi</h2>
          <p>
            Sign in at <b>{demo ? "demo.kalshi.co" : "kalshi.com"}</b>, open <b>Account &amp; security → API Keys</b> and
            create a key with read access only. Kalshi shows the Key ID and downloads the private key once, so keep the file.
          </p>
        </li>
        <li>
          <h2>Add both halves to this project</h2>
          <p>In exuvia, open <b>Settings</b> (the gear), then <b>Manage variables</b>. Leave <b>Secret</b> ticked for both.</p>
          <dl>
            <dt>KALSHI_API_KEY_ID</dt>
            <dd>the Key ID</dd>
            <dt>KALSHI_PRIVATE_KEY</dt>
            <dd>the whole file, with <b>Or load it from a file</b></dd>
          </dl>
        </li>
        <li>
          <h2>Read your account</h2>
          <p>
            {demo
              ? "This project expects a key made on Kalshi's demo site."
              : "This project expects a key made on kalshi.com. For one made on demo.kalshi.co, set kalshi_env to demo under Parameters."}
          </p>
          {check}
        </li>
      </ol>
    </>
  );
}
