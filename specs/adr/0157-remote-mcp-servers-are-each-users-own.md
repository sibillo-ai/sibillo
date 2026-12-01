# ADR-0157: Remote MCP servers are each user's own

- **Status:** Accepted
- **Date:** 2026-12-01
- **Deciders:** @tapionx
- **Related:** ADR-0011, ADR-0061, ADR-0064, ADR-0072, ADR-0099, ADR-0100, ADR-0106, ADR-0122, ADR-0128, ADR-0149, ADR-0153, ADR-0156, AGT-002, AGT-013, AGT-018, AGT-019, AGT-028, AGT-029, AGT-030, AGT-031, AGT-041, AUTH-014, TSK-008, TEN-007, UX-029, UX-031, T-21, T-29, T-60

## Context

Phase 4 promises connectors over open protocols: calendar, mail, files and
home automation. ADR-0106 point 9 already decided what a connector is in
Sibillo: a remote MCP server, run by the household or by a third party,
never code of the control plane. What remains is who connects one.

Today a remote MCP server belongs to the household (ADR-0064, ADR-0099).
Using one takes five steps across two people: a tenant admin adds it among
the household's settings; for a `token` or `oauth` server, the admin gives
their own credential in their personal settings, since a server is listed
with it; only then does Sibillo list its tools; the admin goes back to the
household's settings, with nothing to remind them, and accepts the tools;
and each user finally gives their own credential. The first household
that used servers found this path too long, and the review easy to
forget.

Meanwhile the reasons that kept servers with tenant admins have mostly
gone:

- ADR-0064 gave a server one credential of the household, so a server was
  the household's configuration. ADR-0099 and ADR-0100 replaced it with each
  user's own credential: what a user does on a service is already theirs.
- ADR-0099 feared that a user could point the control plane at any address.
  The address rules (ADR-0061, ADR-0128) now hold for whoever sets an
  address: only the instance admin opens the household's network.
- ADR-0099 also feared descriptions that nobody reviewed (T-29). That one
  remains, but a person who connects their own mail is the one to judge
  what its tools say, as they judge the skills they import (ADR-0096).

What servers do people connect? Mostly services where each person has
their own account: a mailbox, a calendar, a task list, a code host. A
shared household server makes sense mainly for home automation, which sits
on the household's network.

Sibillo has had only alpha pre-releases, which promise nothing across
versions: neither the API (ADR-0153 point 1) nor the database (ADR-0155,
ADR-0156).

## Decision

We will:

1. **Make every remote MCP server one user's own.** A user adds servers for
   themselves. A server is private to its owner, as their conversations are
   (TEN-007): only the owner lists, reads, changes, refreshes, uses and
   removes it, and its tools are offered only in the owner's runs. No
   server is shared, and tenant admins see none. A user has at most 20
   servers. A prefix is unique among the owner's servers, so no tool of
   Sibillo or of another of the owner's servers can take its names
   (ADR-0099 point 5). This supersedes ADR-0064 point 2 and the parts of
   ADR-0099 that give servers to the household: points 2, 6, 8 and 12.

2. **Let the household decide whether its users may.** A household has one
   setting, changed by its tenant admins: whether its users may use remote
   MCP servers. It is on by default. While it is off:
   - no user of the household can add a server;
   - no server of the household is connected to, so no tools are offered.
     The run's instructions say the household has turned servers off;
   - triggers on their events receive nothing;
   - nobody can refresh a server, give it a token or sign in to it;
   - each user still sees their servers, and can remove them and their
     credentials.

   For one user, the existing tool permissions are enough. Every tool of a
   server has the classes `reads_private_data`, `ingests_untrusted` and
   `external_communication` (ADR-0099 point 7), so a class among them set to
   `deny` for a user takes away every server's tools (AGT-029). That user
   also cannot add a server, since it would be of no use. Tool permissions
   lose servers as a kind of subject: nobody can deny one user's private
   server but its owner, who removes it.

3. **Add a server in one path.** The user gives a name, a prefix (which
   clients propose from the name) and an address. They may also give the
   authentication; otherwise Sibillo connects without a credential and
   finds it out:
   - a server that lists its tools is `none`;
   - one that answers 401 and whose authorization server discovery finds
     (ADR-0100 point 2) is `oauth`;
   - one that answers 401 otherwise is `token`.

   A server that cannot be reached is not saved (`mcp_server.unreachable`).
   A user who wants `token` for a server that also offers OAuth gives it.

   A `none` server is saved with its tools listed. A `token` or `oauth`
   server is saved, then listed when the owner gives their token or signs
   in. The listing that tries the credential is kept, since the owner is
   its reviewer; this changes ADR-0099 point 3, where nothing of it was
   kept. Clients go on from adding to connecting to the review, in one
   dialog, so that a server is ready when the user leaves it (UX-029).

4. **The owner reviews the tools.** AGT-028 holds with the owner in place of
   a tenant admin: the same listing, the same acceptance of each tool by the
   digest of what the owner saw, the same limits and problems, and the same
   pinning. Clients show every usable tool chosen to be accepted, and the
   owner accepts them all, or fewer. Accepted descriptions do not make a
   run untrusted (ADR-0099 point 7): the owner reviewed them, as they
   review the skills they import.

   Only the owner lists a server, so the listing a run makes is the owner's
   listing. A run that finds an accepted tool changed or gone records the
   listing, so that the server's settings show what changed without a
   refresh. The run's instructions also name the server and say that some
   of its tools changed and wait for the user's review, so that the model
   can tell them. Clients mark such a server as needing review, among the
   user's settings and in the tool switches.

5. **Open chosen origins of the household's network.** A household has a
   list of **internal origins**: origins on its network, such as
   `http://homeassistant.local:8123`. Only a tenant admin who is also the
   instance admin may change the list, since only the instance admin is
   trusted with the household's network (ADR-0011); tenant admins may read
   it.
   - An entry is an origin and nothing else: `http` or `https`, a host
     name or an IP literal, and a port, without user, path, query or
     fragment. There are at most 20.
   - A server whose address has one of these origins may reach it at
     whatever address its host resolves to, whoever added the server, as a
     server whose address the instance admin set may (ADR-0099 point 4,
     ADR-0128 point 2).
   - A request an OAuth flow makes to any other origin is checked as any
     other.
   - The list is read at each connection: a server of an origin removed
     from it fails from its next connection as an address that is not
     allowed.

   Servers whose address the instance admin set keep their exemption,
   whatever the list holds.

6. **Keep the rest.** These stay as ADR-0099 and ADR-0100 decided, with the
   owner in place of a tenant admin wherever one acted for the household:
   - Streamable HTTP and tools only;
   - credentials and their generations;
   - OAuth sign-in, with the client ID and secret given by the owner when
     the service needs one, and a redirect address and client document for
     each server (ADR-0122);
   - the names of tools, and the classes of every tool;
   - one switch per server in a conversation and in the user's defaults;
   - every call approved, with only fixed grants of a task standing in for
     an approval (TSK-004);
   - calls, failures and output limits;
   - the limit of connections outside runs, 20 a minute per tenant (T-31).

   The events of a server (TSK-008) follow its tools: the owner accepts
   its event types, and a trigger may name only one of the owner's
   servers.

7. **API.** The operations at `/tenant/mcp-servers` go. A user manages their
   servers at `/mcp-servers`:
   - add one, and list them with their tools and event types for review,
     and with whether the household allows servers;
   - read, change and remove one;
   - refresh one;
   - replace its accepted tools and accepted event types;
   - give and remove their credential, and sign in, as today.

   Tenant admins read and change the household's setting and internal
   origins at `/tenant/mcp-settings`; a change of the origins by anyone
   but the instance admin is refused with `permission.denied`.
   `ToolPermissions` loses `servers`, and `McpServer` loses `enabled`.
   These are breaking changes, made now because no release has promised
   the API yet (ADR-0153 point 1). For the same reason the initial
   migration changes (ADR-0156 point 3): the household servers of an alpha
   installation are not converted, and their users add again the servers
   they use.

8. **Tests.** The test MCP server (ADR-0099 point 13) is added by a test
   user who is the instance admin, as today, or by another user once its
   origin is one of their household's internal origins. Tests check that
   no other user, a tenant admin included, reaches a user's server, its
   tools, events or credential.

## Consequences

- Connecting a mailbox or a calendar takes one dialog, by the person who
  uses it, with the sign-in page they know.
- Tenant admins lose work rather than gain it: one switch, and the instance
  admin's list of internal origins.
- A user who accepts every tool without reading takes the risk of T-29 for
  their own runs only. The trifecta rule still applies from the first result
  of a server's tool (AGT-004), and every call is still approved.
- A service the whole household uses, such as home automation, is added by
  each member who wants it. Each gives their own token, which the service
  wanted anyway (ADR-0099), and one member's review is not another's.
- Internal origins let any member make MCP requests to any path of the
  listed services, with whatever the services answer kept to the steps of a
  failure (ADR-0099 point 4). The instance admin lists only services they
  are content for every member to reach that way (T-60).
- When tools change, no push notification is sent. The assistant says so in
  the conversation, and the settings mark the server.
- The schema loses the household's servers, the permissions that denied
  them and their switch for everyone. It gains an owner on every table of
  servers and a row of settings per household.
- Alpha installations lose their household servers on update.

## Alternatives considered

- **Personal servers beside the household's:** keeps a shared home
  automation server, but there are two kinds of server to explain, review
  and test, and the tenant admin's review path that proved too long.
- **A permission per user to add servers:** the classes of server tools
  already take servers away from a user, so another switch per user would
  say the same thing twice.
- **Private addresses for every user:** convenient for self-hosted servers,
  but any account could probe the household's network and the host from
  the control plane (T-21).
- **Internal origins for the whole instance:** simpler for one household,
  but in an instance that hosts several households (phase 5), one
  household's network would open to the others.
- **No review by the owner, with descriptions always untrusted:** every run
  with a server on would ask before every search and command, the approval
  fatigue ADR-0099 point 7 avoided, and a server could change its tools
  unseen.
- **Converting the household's servers into a copy for each user:** keeps
  alpha installations working, but costs a conversion that no release
  promises, for servers each user adds again in one dialog.
