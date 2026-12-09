# ADR-0158: Clients name no tenant

- **Status:** Accepted
- **Date:** 2026-12-09
- **Deciders:** @tapionx
- **Related:** UX-015, MOD-003, MOD-008, MOD-010, AGT-029, AGT-041, TEN-006, API-005, ADR-0069, ADR-0091

## Context

A tenant is typically a household, possibly a small company. Specs, code
and the interface called it a *household* everywhere: "Household admin",
"Household default model", "your words leave the household", a settings
section named **Household**, and a `household` property in the public API.
They also spoke of models that run *at home* and of the *home network*.
The words read well for a family and badly for a small company, which the
data model was built to serve as well: labels should not tell an office
that Sibillo is not for it.

The glossary names the concept *tenant*, a word for operators, not for the
people who use the app. With one tenant per instance, which is how every
installation runs today, users never need to tell tenants apart: they need
to know what applies to everyone, who may change it, and what stays on the
server.

## Decision

We will name no tenant in the clients:

- Settings that apply to the whole tenant are shown as the settings of
  **everyone**, and say so; their section is named **Everyone**.
- A tenant admin is an **admin**. The instance admin keeps the name the
  clients give it.
- Where a model runs and what leaves is said in terms of **the server** and
  **the local network**: a local model runs on your own server, and your
  words never leave your network; a remote one sends them off it.
- Specs, contracts and code say *tenant*, as the glossary does. The public
  API's `EgressPolicies.household` becomes `tenant`, and the operation
  `setHouseholdEgressPolicy` becomes `setTenantEgressPolicy`. No release has
  kept a contract yet (alpha pre-releases keep none), so the rename needs no
  deprecation (API-005).
- Docs and the site may still name the people who use Sibillo in plain
  words, such as a family, flatmates or a small team: there they describe
  who it is for, not a concept.

Past ADRs and the changelog keep their wording, as records.

## Consequences

- One installation reads the same for a family and for a small company.
- The model-translated languages lose the strings whose English changed
  until they are translated again; their glossaries name *admin* and
  *runs on your server* instead of *household* and *runs at home*.
- If operators ever host several tenants (ROADMAP, Later), their interface
  needs a noun for a tenant; *organization* is the candidate, as other
  self-hosted software uses it for families and companies alike.

## Alternatives considered

- **Home.** Fits the household and the *at home* wording the clients
  already had, and reads oddly for a company.
- **Family.** Warm, and leaves out flatmates and companies.
- **Team, organization.** Natural for a company, cold for a family, and a
  noun users do not need while one instance serves one tenant.
- **Workspace, group, space.** Already other concepts of the glossary
  (a conversation's workspace, tool groups, shared spaces).
