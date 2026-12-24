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

## Checking a release

Every release is built by this repository's workflows on GitHub and signed
with their identity (Sigstore; no signing key is stored anywhere). Releases
up to v0.4.171 are not signed.

```bash
# The image: that this repository's workflow built it, from which commit.
gh attestation verify oci://ghcr.io/rlancer/exuvia:<version> --repo rlancer/exuvia
# What is in it (SPDX): its Debian and Python packages.
docker buildx imagetools inspect ghcr.io/rlancer/exuvia:<version> \
  --format '{{ json (index .SBOM "linux/amd64").SPDX }}'
```

On PyPI, each file's page shows its provenance: the workflow, commit and tag
it came from.

## Scope

The exuvia package, its container image and the website at
https://exuvia.run/. On a hub, node code runs as the hub's own
operating-system user by design: [the execution model](docs/execution-model.md)
says what that means.

The same policy is at https://exuvia.run/security/ and
https://exuvia.run/.well-known/security.txt.
