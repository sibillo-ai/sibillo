# ADR-0152: Signing in through an identity provider

- **Status:** Accepted
- **Date:** 2026-11-30
- **Deciders:** @tapionx
- **Related:** AUTH-002, AUTH-003, AUTH-004, AUTH-005, AUTH-006, AUTH-009, AUTH-010, AUTH-012, AUTH-013, AUTH-014, AUTH-015, UX-026, UX-050, ADR-0020, ADR-0025, ADR-0047, ADR-0067, ADR-0094, ADR-0100, ADR-0128, ADR-0131, T-14, T-57, T-58, T-59

## Context

Households that host their own services often run an identity provider,
such as Authelia, Authentik, Kanidm or Keycloak, so that each person has one
account and one second factor for all of them, and leaving the household
means disabling one account. ADR-0020 names OpenID Connect as Sibillo's
standard for identity, and AUTH-003 asked for signing in through such a
provider, mapped to existing accounts.

Sibillo already signs users in to remote MCP servers with the
authorization code flow and PKCE (ADR-0100), as a client of someone else's
authorization server. Here the provider vouches for who the person is, so
a mistake gives away a whole account: the questions are who configures the
provider, how a provider's identity becomes an account, and what it
replaces.

Matching identities to accounts by a claim, such as `email` or
`preferred_username`, is the common shortcut, and a known way to take over
accounts: whoever can set that claim on the provider, or on a second
provider, becomes the account with that name. The only claim a provider
promises never to reassign is its subject, `sub`, for its issuer.

## Decision

We will:

1. **Have one identity provider per instance, set by the instance admin.**
   `SIBILLO_OIDC_ISSUER`, `SIBILLO_OIDC_CLIENT_ID`, and optionally
   `SIBILLO_OIDC_CLIENT_SECRET` and `SIBILLO_OIDC_NAME` configure it
   ([configuration](../contracts/configuration.md)). The issuer is `https`,
   or `http` on a loopback host, as `SIBILLO_PUBLIC_ORIGIN` may be; a
   provider needs `SIBILLO_PUBLIC_ORIGIN`, and the API refuses to start with
   an issuer and no client ID or public origin. The name is what the app
   shows, "Sign in with Authelia", and defaults to the issuer's host. One
   tenant per household is the common case, and a provider per tenant
   waits for an instance that hosts several (ROADMAP, phase 5).
2. **Link identities by issuer and subject, and only by their user.** A user
   links an identity of the provider to their own account from their
   settings, after giving their password, by signing in to the provider
   once; Sibillo keeps the issuer and the `sub` of the ID token. An account
   has at most one linked identity, and an identity is linked to at most
   one account of the instance. No claim other than `sub` ever chooses an
   account. A link whose issuer is no longer the configured one is kept but
   never matches, until the user removes it.
3. **Create no accounts.** Accounts are created by administrators (AUTH-002),
   with an initial password that their user replaces (AUTH-012); a person
   whose identity is linked to no account cannot sign in through the
   provider, and is told to sign in with their password and link it.
4. **Let the provider alone sign a linked user in.** A sign-in through the
   provider opens a device session (AUTH-004), as a password and a passkey
   do, without asking for Sibillo's password or passkeys: the provider
   asks for its own factors. The password and the passkeys keep working,
   so a provider that is down locks nobody out. A disabled account is
   refused (AUTH-009), as for a password.
5. **Use the authorization code flow with PKCE, a nonce and a state, bound
   to the browser.** `POST /auth/identity-provider/sign-in` and `POST
   /me/identity/link` start a pending sign-in: 32 random bytes of `state`,
   a PKCE code verifier (`S256`), a `nonce`, and 32 random bytes set as the
   `__Host-sibillo_identity` cookie (`HttpOnly`, `Secure`, `SameSite=Lax`,
   10 minutes). Only hashes of the state and of the cookie are kept, with
   the purpose, `sign_in` or `link`, and for a link its user; a pending
   sign-in is valid for 10 minutes and used once. The answer is the
   provider's authorization address, with `response_type=code`, the client
   ID, the redirect address, the scope `openid profile email`, the state,
   the nonce and the code challenge. The redirect address is
   `SIBILLO_PUBLIC_ORIGIN` followed by `/identity-sign-in`, a page of the
   web app that sends what it received, with the cookie, to `POST
   /auth/identity-provider/complete`. That request is refused unless the
   state is a pending sign-in, the cookie is the one it was started with,
   the redirect carries no `error`, and, when the provider returns its
   issuer or said it would (RFC 9207), `iss` is the issuer; for a link, the
   request must also come from a session of the user who started it. The
   pending sign-in is deleted at once, and the cookie cleared. The cookie
   keeps an attacker from making a victim's browser complete a sign-in the
   attacker started, which would sign the victim in as the attacker (T-58).
6. **Exchange the code at the token endpoint, and check the ID token.**
   Sibillo sends the code, the code verifier and the redirect address, and
   authenticates with the client secret by `client_secret_basic`, or by
   `client_secret_post` when only that is offered, or as a public client
   when there is no secret. The ID token's `iss` must be the issuer, its
   `aud` must hold the client ID, with `azp` the client ID when `aud` holds
   others, `exp` must be in the future and `iat` in the past, give or take
   60 seconds, `nonce` must be the pending sign-in's, and `sub` must be 1 to
   255 characters. The ID token's signature is not checked: it comes
   straight from the token endpoint over TLS, which OpenID Connect Core
   (3.1.3.7, rule 6) accepts in its place, and the code is useless without
   the code verifier, which never left Sibillo (T-59).
7. **Read the provider's metadata when it is needed.** At the start of a
   sign-in Sibillo reads `/.well-known/openid-configuration` under the
   issuer, keeping it for 10 minutes. Its `issuer` must be the configured
   one, its authorization and token endpoints must follow the issuer's
   scheme rule, and it must offer the `code` response type and the `S256`
   code challenge method. A provider that cannot be read, or does not
   match, answers `auth.identity_provider_unavailable`. The requests
   Sibillo makes to the provider are bounded as every outbound request is
   (ADR-0128), follow no redirects, and may reach private addresses, since
   the instance admin chose the provider.
8. **Show a label of the identity.** When it links an identity, Sibillo
   keeps as its label the `preferred_username` of the ID token, or else its
   `email`, or else those of the provider's userinfo endpoint, read with the
   access token when the ID token has neither and whose `sub` must be the
   same, or else the `sub`. The label only tells the user which identity is
   linked; it is never compared. Tokens of the provider are not kept.
9. **Remove a link when a user may have lost control of the account.** The
   user removes their link after giving their password. A new initial
   password from an administrator (AUTH-013) removes the link in the same
   change, so that an identity linked by whoever took the account over
   does not let them back in (T-57); deleting the account (AUTH-014)
   removes it with everything else. Changing one's password keeps it: the
   user sees it in their settings.
10. **Count failures toward the limits of AUTH-006.** Starting a sign-in, a
   completion that fails, and a sign-in of an identity linked to no enabled
   account count as attempts of the source address, like an unknown
   passkey sign-in token (ADR-0094), and an attempt over the limits is
   refused with `auth.rate_limited`.

## Consequences

- A household that runs an identity provider gives each member one account
  and one second factor, and disables someone in one place for the next
  sign-in; sessions that are already open last until they expire or are
  revoked (ADR-0049), since Sibillo does not follow the provider's
  sign-outs.
- The security of a linked account is the provider's, and that of its
  password and passkeys: a provider weaker than a passkey weakens accounts
  whose users link it. Linking is the user's choice.
- Whoever controls the provider can sign in as every linked user, the
  instance admin's account included. The provider is the instance admin's
  own service.
- A new member signs in with their initial password once before linking.
- Changing the provider's issuer leaves every link unusable until each user
  removes it and links again.
- No JOSE library is needed: the ID token is only decoded.

## Alternatives considered

- **Match accounts by `email` or `preferred_username`:** no step for the
  user, and the takeover of any account whose name someone can set on the
  provider.
- **Create accounts at the first sign-in, perhaps for a group of the
  provider:** convenient, but it changes AUTH-002 and makes the provider's
  groups part of Sibillo's access control.
- **A provider per tenant, set in the app:** needed only by an instance
  that hosts several households, and a secret to store and a screen to
  build for each.
- **Sibillo's passkey as well as the provider:** two second factors in a
  row, which households would turn off.
- **Check the ID token's signature against the provider's keys:** a JOSE
  library and its algorithms, for a token that comes over TLS from the
  endpoint Sibillo called.
- **Follow the provider's sign-outs (back-channel logout):** the provider
  must reach Sibillo, which often only the household's network reaches.
