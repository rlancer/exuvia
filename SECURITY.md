# Security policy

## Reporting a vulnerability

Please report security problems privately, not in a public issue: use
[private vulnerability reporting](https://github.com/rlancer/exuvia/security/advisories/new)
(this repository's **Security** tab, then **Report a vulnerability**). Only
the maintainers see the report.

A useful report says the exuvia version (`exuvia --version`), how it runs (a
laptop with `exuvia serve`, a hub, or the container image), the steps to
reproduce it, and what an attacker gains.

The maintainers acknowledge the report, fix it, and ship the fix as a new
release on PyPI and `ghcr.io/rlancer/exuvia`, with a GitHub security advisory
that credits you unless you would rather not be named. Fixes go to the latest
release only, so upgrading is how you get them.

## Scope

The exuvia package, its container image and the website at
https://exuvia.run/. On a hub, node code runs as the hub's own
operating-system user by design: the README's "Execution model" section says
what that means.

The same policy is at https://exuvia.run/security/ and
https://exuvia.run/.well-known/security.txt.
