# MCP servers

Connect the assistant to other services: Home Assistant, GitHub, Notion, Linear and any other server that speaks MCP.

The assistant can use the tools of services that speak the Model Context
Protocol over Streamable HTTP, such as Home Assistant, GitHub, Notion or
Linear (AGT-019, ADR-0099). A household's administrator adds each one in
**Settings**, then **MCP servers**, with a name, a short prefix that its
tools carry for the model (`home` makes `home__HassTurnOn`), its address, and
how people sign in to it:

- **No sign-in**, for a server that needs no account;
- **Each person's own token**, such as a Home Assistant long-lived access
  token or a GitHub personal access token;
- **Each person signs in**, with OAuth, at the service's own sign-in page
  (ADR-0100). Sibillo finds the service's sign-in on its own. A service
  that reads Client ID Metadata Documents, such as Home Assistant, fetches
  Sibillo's own description of that service's client from
  `SIBILLO_PUBLIC_ORIGIN` followed by `/v1/mcp-client/` and the service's
  ID, so it must reach that address, over HTTPS; another service registers
  Sibillo when it allows it. Each service has its own callback, so that a
  sign-in to one cannot be finished as another (ADR-0122). For the rest,
  such as GitHub, create an OAuth app at the service, add the service in
  Sibillo with the app's client ID, then set the app's callback to the one
  Sibillo shows for that service.
  Signing in needs `SIBILLO_PUBLIC_ORIGIN` (see [Passkeys](household-accounts.md#passkeys)).

Nobody shares an account: each person connects their own in **Settings**,
then **Services**, and acts on the service as themselves, with what their
account may do there. Give a token the least rights it needs. Removing it
in Sibillo forgets it; revoke it at the service to end it there too.

The administrator then reviews the server's tools, one by one, and accepts
those the assistant may use: the model reads every word of a tool's
description, and a server could hide instructions in it. A tool that
changes afterwards is not offered until it is accepted again; **Refresh**
shows what changed. The assistant asks before every call, showing its
arguments and the server's address, and treats what comes back as content
from elsewhere: after a call, a request for internet access says so. In **Settings**, then **Tool permissions**, an administrator
can deny a server to a member, and each person switches a server on or off
for themselves or for a chat, beside the other tools. A server on the
household's network, such as `http://homeassistant.local:8123/api/mcp`, can
be added only by the instance's administrator; anyone else needs a public
`https` address. A call that takes longer than two minutes is stopped
(`SIBILLO_MCP_CALL_SECONDS`).
