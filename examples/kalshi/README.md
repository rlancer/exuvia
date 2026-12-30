# Kalshi odds and your account

Two things to do with Kalshi in exuvia:

- **Do the odds hold up?** takes every daily high temperature market of seven US
  cities that settled in recent weeks, and compares its price before the close
  with what happened. It needs no key.
- **Your account** walks you through adding your API key, then shows your
  balance and what each series has made you after fees.

## Start without a key

From the repository root, with exuvia installed:

```sh
exuvia run examples/kalshi
exuvia serve examples/kalshi
```

Open the **odds** view and pick how long before the close to take the price.
Point at a dot to read it. To grade other markets, change `series` under
**Parameters** to the tickers of any Kalshi series and run the stale nodes.

Kalshi limits requests without a key by IP address. The nodes wait and try again,
so on a cloud machine, which shares its address, the first run can take minutes.

## Add your key

1. On [Kalshi](https://kalshi.com/account/profile), under **API Keys**, create a
   key with read access only. Kalshi shows the Key ID and downloads the private
   key once.
2. In the project, open **Settings → Manage variables** and add both as secrets:
   - `KALSHI_API_KEY_ID`: the Key ID
   - `KALSHI_PRIVATE_KEY`: the whole file, with **Or load it from a file**
3. Open the **account** view and press **Read my account**.

Or set them from a terminal. The first command asks for the value, and the
second reads it from the file:

```sh
exuvia env set KALSHI_API_KEY_ID examples/kalshi
exuvia env set KALSHI_PRIVATE_KEY examples/kalshi --from-file kalshi.key
```

Keys made on [demo.kalshi.co](https://demo.kalshi.co), where the money is not
real, work too: set `kalshi_env` to `demo` under **Parameters**. A key works only
where it was made.

Every node in the project can read the key, and everyone you share the project
with sees the balance and positions its nodes store. The nodes only send `GET`
requests, so they never place an order.

## Ask your agent for more

`lib/kalshi.py` signs the requests, so a new node is short:

```text
Add a node with my Kalshi fills from the last month, using lib/kalshi.py,
and compare what I paid with how each market came out.
```

## How the grading works

- A price is halfway between the best bid and ask on the hour. Hours with more
  than 10 cents between them are left out.
- One day has one high temperature, so that day's markets stand or fall together.
  The 90% range around each rate counts days, not markets.
- Kalshi keeps markets that settled more than about a month ago in a separate
  archive, which this example does not read.
- Matching the odds is not the same as making money. Fees and the gap between bid
  and ask are not part of the grade.
- Profit is what Kalshi reports as realized, minus its fees, for the primary
  subaccount.

## Keep it to yourself

Kalshi's [Developer Agreement](https://kalshi.com/developer-agreement) allows its
API for your own trading, and forbids sharing the data with others without its
written permission. Don't publish these views or share the project without it.
