# auth.exuvia.run: the shared sign-in client

exuvia's agent signs in to outside MCP servers with OAuth. A hub is its own
OAuth client, with a client document at its own address, and needs nothing
here. This one client, which every hub can share, is for what that leaves out,
with the providers listed in `PROVIDERS` in `public/signin.js`:

- a provider that accepts only clients it has approved, and can't approve
  every self-hosted hub (Alpaca);
- an exuvia on your own computer, whose document a provider can't read
  (Kalshi).

| Address | What it is |
| --- | --- |
| `/oauth/client.json` | the client document; its address is the client ID |
| `/start` | names the hub and the provider, and asks before going on to the provider |
| `/oauth/callback` | where the provider sends the browser back; hands the answer to the hub |

A hub opens

    https://auth.exuvia.run/start#provider=<id>&hub=<origin>&state=<state>&code_challenge=<S256 challenge>

and gets the provider's answer (`code`, `state` and `iss`, or `error`) at its
own `/api/me/mcp/oauth/callback`. The hub makes and keeps the PKCE verifier
and exchanges the code itself, with this client's ID and redirect URI, so no
token comes here.

The rules, which `../auth.test.mjs` holds:

- Only listed providers. The provider's address is built here, never taken
  from the link.
- `hub` is an origin: `https://`, or `http://` on the same computer
  (`localhost`, `127.0.0.1`, `[::1]`). The path is always the hub's callback.
- The person confirms the hub's address each time, before the provider's page.
- The callback goes on only for a sign-in confirmed in the same browser in the
  last 10 minutes, once, with the `iss` of the provider it was for.
- The details of a sign-in follow the `#`, so they are not in a request; the
  provider's answer is in the query string, as OAuth sends it.
- No analytics, no third-party files, and a Content-Security-Policy that
  allows only the files here (`public/_headers`).
- No Cross-Origin-Opener-Policy: the hub's callback page tells the page that
  opened the popup how it went.

To run your own copy, change the address in `public/oauth/client.json`,
`ORIGIN` in `public/signin.js` and the route in `wrangler.jsonc`. The provider
has to approve that client too.
