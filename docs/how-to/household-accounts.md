# Household accounts

Members, passwords, budgets, passkeys and signing in through your own identity provider.

## Passwords

A household's administrator adds each member in **Settings**, then
**Members**, with a username, a name and a first password (AUTH-002,
UX-044). That password only signs them in the first time: the
app then asks them to choose their own and shows nothing else until they do,
so that the administrator never knows the password they use (AUTH-012,
ADR-0105). Through the API, such an account is answered `403` with
`auth.password_change_required` until it calls `POST /v1/me/password`.

Anyone changes their password in **Settings**, then **Security**, with their
current one; their other devices are then signed out (AUTH-011). Nobody else
can choose it, not even an administrator. A member who forgot theirs asks an
administrator, who gives them a new first password on their page in
**Members**: every device of theirs is signed out, they choose their own at
the next sign-in, and their passkeys stay, so that they still need one
(AUTH-013, ADR-0144).

## Members who leave

On a member's page, an administrator changes their role and disables their
account, which signs them out everywhere and keeps their data (AUTH-008,
AUTH-009). A disabled account can then be deleted, for good: its
conversations, files, memory, skills, tasks, settings and usage go with it,
and only a backup made before keeps them (AUTH-014, ADR-0144). Nobody
deletes their own account or the instance administrator's.

## Budgets

On a member's page, an administrator also limits what the member's requests
use: a cost, such as 5 US dollars a week, on remote models, and a number of
tokens, such as two million a month, on the household's own models, each
per day, week from Monday or month, starting at midnight in the
administrator's time zone (MOD-004, ADR-0145). Once a limit is reached, no
request of that kind is sent until the period ends: a new message is
refused, and an answer in progress stops before its next request. The page
shows the member's usage since their account was created, per month, per day
and per model, never what they asked; each person sees the same of their own
in **Settings**, then **Usage**, and is warned where they write from 80% of
a limit (MOD-021, UX-045).

## Passkeys

Each person can protect their account with passkeys, so that signing in
needs their phone or laptop, unlocked with a fingerprint, a face or a PIN,
on top of their password (AUTH-010, ADR-0094). Passkeys belong to the
address people open, so tell the API what it is, in `deploy/.env`, and run
`docker compose up --detach --wait` again:

```bash
SIBILLO_PUBLIC_ORIGIN=https://sibillo.example.org
```

Use the HTTPS address of your reverse proxy, or `http://localhost:8080` when
the app is only opened on the server itself. Passkeys work only at that
address: opened at another one, such as the server's address on your
network, the app signs in with passwords alone for accounts without
passkeys, and refuses the others. Then each person adds a passkey in
**Settings**, then **Security**, once on each device they use.

A passkey that is lost, with the phone it was on, never locks anyone out: a
household's administrator removes a member's passkeys in **Settings**, then
**Members**, and the member signs in with their password again. An
administrator cannot remove their own passkeys there, nor the instance
administrator's, so that a stolen session cannot weaken them (ADR-0131). The
instance administrator's own are removed on the server:

```bash
docker compose run --rm setup sibillo_server remove-passkeys YOUR-USERNAME
```

## Your household's identity provider

A household that runs an identity provider, such as Authelia, Authentik,
Kanidm or Keycloak, can let each person sign in through it, with the
factors it asks for (AUTH-003, AUTH-015, ADR-0152). Register Sibillo there
as an OpenID Connect client with the authorization code flow, the redirect
address `SIBILLO_PUBLIC_ORIGIN` followed by `/identity-sign-in`, and the
scopes `openid profile email`; then give its details to the API in
`deploy/.env` and run `docker compose up --detach --wait` again:

```bash
SIBILLO_OIDC_ISSUER=https://auth.example.org
SIBILLO_OIDC_CLIENT_ID=sibillo
SIBILLO_OIDC_CLIENT_SECRET=the-client-secret
SIBILLO_OIDC_NAME=Authelia
```

The issuer is exactly what the provider's ID tokens name, often its own
address. Without a secret, Sibillo signs in as a public client, protected by
PKCE. The provider needs `SIBILLO_PUBLIC_ORIGIN` (see [Passkeys](#passkeys)).

Nobody gets an account by signing in: an administrator still adds each
member. Each person signs in once with their password, then links their
account at the provider in **Settings**, then **Security**; from then on,
**Continue with Authelia** signs them in without the password, which keeps
working, as do their passkeys. A new initial password from an
administrator removes the link. Whoever controls the provider can sign in
as every linked member, the instance administrator included, so protect it
as well as the server; and disabling someone at the provider stops their
next sign-in, not the sessions they already have, which an administrator
ends by disabling the account here.
