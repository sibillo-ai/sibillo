# MCP servers

Connect the assistant to your own services: your mail, your calendar, Home Assistant, GitHub and any other server that speaks MCP.

The assistant can use the tools of services that speak the Model Context
Protocol over Streamable HTTP (AGT-019, ADR-0157). Each person adds the
servers they use, for themselves alone: nobody else sees them, uses them or
reads their account, the household's administrators included.

## Adding a server

In **Settings**, then **Services**, choose **Add a server** and give it a
name and its address. Sibillo proposes a short prefix from the name, which
its tools carry for the model (`home` makes `home__HassTurnOn`), and finds
out on its own whether the server needs an account. The same dialog then
goes on:

1. **Your account**, when the server needs one: a token you paste, such as
   a Home Assistant long-lived access token or a GitHub personal access
   token, with the least rights it needs; or a sign-in at the service's own
   page, with OAuth (ADR-0100). A server that offers both is signed in to;
   choose **A token of yours** under **Sign-in** to use a token instead.
2. **Its tools**, every one the server lists, with its description, its
   input and the hints the server gives. Every usable tool is chosen:
   leave out those you do not want, and **Use the chosen tools**. The model
   reads every word of a tool's description, and a server could hide
   instructions in it, so read them.

The server is then ready, and appears beside the other tools, where you
switch it on or off for yourself or for a chat. The assistant asks before
every call, showing its arguments and the server's address, and treats
what comes back as content from elsewhere: after a call, a request for
internet access says so. A call that takes longer than two minutes is
stopped (`SIBILLO_MCP_CALL_SECONDS`).

A tool that changes afterwards is not offered until you accept it again:
when a conversation finds one, the assistant says so, and the server shows
**Needs review**. **Refresh** lists the tools again, and **Review tools**
shows what changed. **Disconnect** makes Sibillo forget your token or
sign-in; revoke it at the service to end it there too.

A server that offers the MCP Events extension, such as a mail server that
reports new mail, also lists its **events** in the same review, each with
the settings a task gives it and the data it brings. Accept those your
tasks should start on (see [Tasks](tasks.md)); an event that changes is
reviewed again, as a tool is.

### Signing in with OAuth

Signing in needs `SIBILLO_PUBLIC_ORIGIN` (see
[Passkeys](household-accounts.md#passkeys)). Sibillo finds the service's
sign-in on its own. A service that reads Client ID Metadata Documents, such
as Home Assistant, fetches Sibillo's own description of that server's
client from `SIBILLO_PUBLIC_ORIGIN` followed by `/v1/mcp-client/` and the
server's ID, so it must reach that address, over HTTPS; another service
registers Sibillo when it allows it. Each server has its own callback, so
that a sign-in to one cannot be finished as another (ADR-0122). For the
rest, such as GitHub, create an OAuth app at the service, add the server
with **Sign in to the service** and the app's client ID, then set the app's
callback to the one Sibillo shows for that server.

## For the household's administrators

In **Settings**, then **MCP servers**, a tenant administrator decides
whether the household's members may use MCP servers at all (AGT-029). When
off, nobody's servers are used, their events start no task, and none can be
added; each person still sees and removes their own. To keep one member
from servers, deny them **External communication** in **Tool permissions**:
it takes away every server's tools, and adding one.

A server's address is a public `https` one, checked when Sibillo connects,
unless the instance's administrator added it. Services on the household's
network, such as `http://homeassistant.local:8123`, are opened to every
member by the instance's administrator, who lists their origins under
**Internal origins** (AGT-041): an origin is `http` or `https`, a host and a
port, and nothing else. Any member may then add a server at that origin,
and Sibillo sends it MCP requests on their behalf; list only services you
are happy for every member to reach that way.
