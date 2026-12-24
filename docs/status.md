# Status

Prototype. Not yet: SCIM, or giving a project to an SSO group (native OIDC
sign-in works, with rules for who gets in and who is an admin, and sign-in
proxy headers still work too; for SAML, put a provider that speaks both, such
as Keycloak, in front), sharing one project with
several groups (a project is in at most one), executor autoscaling, non-Python
runtimes, reading secrets from an external secret manager (Vault, a cloud's).

Found a bug, or something missing? Open an issue at
[github.com/rlancer/exuvia/issues](https://github.com/rlancer/exuvia/issues). Your agent can draft one
for you with `report_issue` (see "MCP").
