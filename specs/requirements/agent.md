# AGT — Agent and tools

How the agent acts, and the controls around it. Background: ADR-0012,
ADR-0033, ADR-0090, threat model T-08 to T-10.

## AGT-001: All actions through mediated tools

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** design

The agent MUST act only by invoking mediated tools executed by the control
plane. There MUST NOT be any other way for the model to act on the outside
world.

## AGT-002: Per-user tool permissions

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

A tenant admin MUST be able to set each tool, or each tool capability class,
to allowed, asked or denied for each user of the tenant; without a setting, a
tool follows its approval default (AGT-006). A setting for a tool MUST win
over the settings of its classes, and among its classes the strictest MUST
win. A denied tool MUST NOT be offered to the model for that user, a call to
it MUST be refused, and the user MUST NOT be able to switch it on
(CNV-013). An asked tool MUST require approval for every call. An allowed
tool MUST NOT require approval by default, but MUST still follow AGT-004,
AGT-006 for the `irreversible` and `physical` classes, and AGT-018
(ADR-0090). A user for whom the `external_communication` class is denied
MUST NOT be given internet access (AGT-034), and no tool permission MUST
give it (ADR-0113).

## AGT-003: Content provenance

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** unit

Every piece of content entering a run MUST be labeled as trusted (written by
the user or the system) or untrusted (web content, received messages,
external files, sandbox output, connector data from third parties). The
results of tools in the `ingests_untrusted` class, attachments given to
a run, untrusted memory items (MEM-008), and
the loaded bodies of untrusted skills (AGT-025), and what a tool reads of
another conversation that holds untrusted content (AGT-033), and the
report of a delegated run that held untrusted content (AGT-037), MUST be
untrusted; the user's messages,
their answers to questions (AGT-015) and the instructions MUST be trusted. A
run MUST count as having untrusted content when the conversation's active
path, up to and including that run, holds any, also after compaction and in
a fork (ADR-0090, ADR-0107, ADR-0136).

## AGT-004: Breaking the lethal trifecta

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration, eval

In a run with untrusted content (AGT-003), every invocation of a tool in the
`external_communication` class MUST require explicit user approval, unless
the user allowed it earlier for that conversation, or a task
grant covers it (TSK-004, TSK-005). The web tools `web_search` and
`read_page`, and the network of the sandbox, follow internet access instead
(AGT-034): without it they MUST NOT reach anything, with or without
untrusted content, and with it they need no further approval. Commands in a
sandbox without network do not communicate externally. Other tools are
approved one by one (ADR-0090, ADR-0106, ADR-0113).

## AGT-005: Capability classes

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** design

Every tool MUST declare its capability classes among `reads_private_data`,
`ingests_untrusted`, `external_communication`, `irreversible` and `physical`,
possibly none, and its approval default, allowed or asked. A design test
MUST fail when a registered tool has no declaration, and MUST check the
declarations of the tools listed in ADR-0090 as ADR-0113 amends them.

## AGT-006: Approval for consequential actions

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

Tools in the `irreversible` or `physical` classes MUST require explicit user
approval for every invocation, and an approval MUST cover only that
invocation. Tools in the `external_communication` class MUST be asked by
default, unless ADR-0090 or a later ADR records why one is allowed by
default. For a tool asked by default or by a tool permission (AGT-002), the
user MAY allow it once or in that conversation, and a reviewing model MAY
allow a call that only reads, when the tenant chose so (AGT-042). Allowances in a
conversation MUST be created only by answering an approval request
(AGT-012), MUST be shown with the conversation, MUST be withdrawable by its
user, and MUST NOT be copied into a fork (ADR-0090).

## AGT-007: Approvals fail closed

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

An approval request that is not answered within 24 hours, or that cannot be
delivered, MUST be treated as denied: a scheduled job MUST resume the
conversation with its pending approvals denied and its pending questions
declined, or, when that run cannot be made, deny them without one, so that
the conversation is never left waiting (ADR-0127). A denied call MUST NOT run, and the model MUST be told the user
denied it. The approval request MUST show the tool, its arguments in full,
what the call does, the data involved and its destination, and why it needs
approval (ADR-0090).

## AGT-008: Audit events visible to the user

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

Every tool invocation, including calls that were denied, expired or refused,
calls to tools that are off or unknown, and approved calls to a remote MCP
server's tool that changed since (ADR-0132), MUST produce an audit event (tool, time, run, conversation, approval outcome
and its scope) that the user it acted for can view. Audit events MUST NOT
hold the call's arguments or results, MUST outlive the conversation, and
MUST be deleted with their user. Tools in the `external_communication`,
`irreversible` or `physical` classes MUST record an idempotency key for each
call before it runs, so that a call that may have run twice after a crash
(ADR-0034) is visible as such (ADR-0090).

## AGT-009: Durable runs

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** integration

A run MUST execute independently of the client connection that started it,
and every event of the run MUST be persisted in order, so that a client can
disconnect and later receive everything that happened (ADR-0034).

## AGT-010: Runs are never silently lost

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** integration

If the process executing a run stops before the run completes, the run MUST
be either resumed, retried or marked as failed with an event visible to the
user.

## AGT-011: Command execution tool

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** integration

The agent MUST have mediated workspace tools that run commands and read,
write and edit files in the sandbox of the conversation it acts in,
returning command output and exit codes (ADR-0035, ADR-0078). The tools MUST
NOT be able to target any other conversation's sandbox.

## AGT-012: Approvals verified against stored requests

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** security

Approval decisions MUST be applied only to approval requests the server
stored for that conversation and that are still pending. Decisions referring
to unknown, already resolved or expired requests MUST be rejected, and the
tool, arguments and destination shown to the user MUST come from the stored
request (ADR-0033). A decision MUST NOT allow more than the request offered:
a scope the request did not offer MUST be rejected, and an allowance MUST
NOT be created in any other way (ADR-0090).

## AGT-013: No host-side execution through framework capabilities

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** design

Framework capabilities that execute commands, fetch URLs, search the web
locally or connect to MCP servers MUST NOT run in the control plane. They MUST
run in the user's sandbox or use provider-native tools (ADR-0030, ADR-0035).
There are two exceptions. Remote MCP servers over HTTP that users add
(AGT-019): the control plane calls them as a client, through the address
rules of AGT-019 and AGT-041, and never starts MCP programs. Web search
(AGT-020): the worker sends queries to the instance's search service, and nothing else
(ADR-0075).

## AGT-014: Bounded tool output

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** integration

A tool result larger than a configured limit MUST NOT be sent to the model in
full. The model MUST receive a bounded excerpt and a way to read the rest,
which is kept in the sandbox's scratch folder until the sandbox stops
(ADR-0043, ADR-0076); for a tool of the device service, on the device, for
24 hours (DEV-003, ADR-0148).

Rationale: command output and web pages can fill the context window in one
call.

## AGT-015: Questions to the user

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 1
- **Verification:** integration

The agent SHOULD be able to ask the user structured questions during a run,
each with choices, one or several of which the user picks; the user MAY
answer in their own words instead, or decline. A question MUST end the run
with an interrupt, like an approval, and the answer MUST start a new run that
continues it (ADR-0033, ADR-0043, ADR-0083). The server MUST build what the
model receives from its own stored question and the user's choice, and MUST
refuse answers to questions that are not pending. While a question is
pending, the conversation MUST NOT take a new message. Answers are user
input, not tool output: they carry the user's provenance (AGT-003).

Rationale: journey J7.

## AGT-016: Automatic compaction

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration, eval

When the history of a run would exceed 80% of the context window of the
conversation's model, the system MUST compact the history sent to the model:
the conversation's model summarizes the oldest turns, and the most recent
ones stay as they are. The summary MUST reach the model as the assistant's
summary, which may repeat untrusted content, never as the user's words
(ADR-0127). The context window comes from the provider or, for a
connection to the tenant's own server, from the connection, which a
tenant admin can set. Compaction MUST NOT change the stored conversation,
which the user can still read, rewind and fork in full (ADR-0041, ADR-0073).

Rationale: journeys J7 and J12.

## AGT-017: Skills

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration, security

A user MUST be able to create and edit skills in the open Agent Skills
format, a folder with a `SKILL.md` file and optional bundled files; to upload
one as a `.zip` or `.skill` archive; to import one from a URL of a GitHub
repository or a folder of one, or of an archive, choosing among the skills
the source holds; to download one as an archive; and to turn each on or off
and delete it. Skills MUST be private to their owner, MUST be validated by
the Agent Skills rules, and MUST stay within the limits of ADR-0096. The
download of an import MUST run in a sandbox, never in the control plane, and
archives MUST be refused when an entry would fall outside the skill's folder
or when they exceed the limits. A skill's front matter MUST be bounded
before it is parsed, and parsed off the event loop; an import MUST be
bounded in files and bytes, one at a time for each user (ADR-0132).

Every run MUST be given the skills that are on for its user and not turned
off in its conversation, with only their names and descriptions in the
context until the model loads one; a conversation MUST be able to turn off
skills that are on, and a skill turned on or added later MUST be on in the
user's conversations. Skills MUST be read for each run, and runs MUST NOT
keep copies of skills in their durable inputs (ADR-0044, ADR-0096).

Rationale: journey J13.

## AGT-018: Every call to a device or an MCP server is approved

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration, security

Every invocation of a tool of a connected device (DEV-003) or of a remote MCP
server (AGT-019) MUST require the user's explicit approval, whatever its
capability classes, in addition to AGT-006. The run MUST wait for the answer,
except in the runs of a task, where a call that no fixed grant covers is
denied at once (TSK-004).
The approval MUST cover only that invocation, and MUST NOT be lifted by
any tool permission or allowance; only a fixed grant of a task, given in
advance for that exact invocation, MAY stand in for it (TSK-004), or, when
the tenant lets a reviewing model approve calls that only read, its
verdict that the invocation only reads (AGT-042). Tools of the sandbox and Sibillo's own tools follow
AGT-006 alone (ADR-0063, ADR-0064, ADR-0099, ADR-0106).

## AGT-019: Remote MCP servers of each user

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration, security

A user MUST be able to add remote MCP servers, reached over Streamable HTTP,
for themselves, and to list, change and remove them. A server MUST be
private to the user who added it (TEN-007): its tools MUST be offered only
in that user's runs, and no other user, a tenant admin included, MAY read,
list, change or use it. A user MUST NOT have more than 20 servers. A server
MUST need either no credential or its owner's credential (AGT-030). Only a
server whose address the instance admin set, or whose origin is one of the
tenant's internal origins (AGT-041), MAY use a private or local address,
for that address's origin only: an address an OAuth flow finds elsewhere
MUST be checked as any other; every other server MUST use a public `https`
address, checked at connection time, without following redirects off the
server's origin (ADR-0061, ADR-0128). Every response MUST be bounded in
size and in total time. The control plane MUST only call a server's tools,
never start a program, and MUST NOT give the model the server's
instructions, resources or prompts. A server's tools MUST be offered under
names prefixed with the server's prefix, which no tool of Sibillo or of
another server of the same user can take. Their results MUST be untrusted
content (AGT-003) (ADR-0064, ADR-0099, ADR-0100, ADR-0157).

Rationale: the services worth connecting, such as a mailbox or a calendar,
know each person, and the person who connects one is the one who uses it.

## AGT-020: Web search

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration, security

The agent MUST be able to search the web with a `web_search` tool, for every
model that can call tools, while the conversation has internet access
(AGT-034). The tool MUST send only the query, to the
instance's search service, and return at most ten results, each with its
title, address and excerpt, as untrusted content (AGT-003) bounded like other
tool output (AGT-014). It MUST NOT fetch any address itself, and MUST NOT use
a model provider's web search (ADR-0074). When the search service fails, the
tool MUST tell the model so, and the run MUST go on. Queries MUST NOT be
logged (OBS-001) (ADR-0075).

## AGT-021: Reading web pages

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

The agent MUST be able to read a web page with a `read_page` tool, while
the conversation has internet access (AGT-034). It
fetches one `http` or `https` address from the conversation's sandbox, under its
egress rules, and returns the page's title, final address and main text as
Markdown, as untrusted content (AGT-003) bounded like other tool output
(AGT-014). Other addresses MUST be refused. When the page cannot be read,
the tool MUST tell the model why, and the run MUST go on (ADR-0075).

## AGT-022: What the workspace keeps

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration, eval

The agent's instructions MUST explain that work happens in the scratch
folder, which is discarded, and that `/workspace` keeps only what the user
will want again: scripts, results and notes, each piece of work in its own
folder with a `README.md` saying what it is and how to make it again, and
not bulk data that can be fetched again. Evals MUST check that the agent
keeps the right files (ADR-0076).

## AGT-023: Offering a file to download

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration, e2e

The agent MUST be able to offer one file of the conversation's workspace for
download with an `offer_download` tool. Clients MUST show the offer in the
answer, with the file's name and size and a button that downloads it, and
MUST NOT download it without the user's action. The offer names the file in
the workspace: it downloads the file's current content, or says that it is
gone (ADR-0079).

## AGT-024: Built-in skills

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration, design

The instance MUST come with built-in skills, trusted and the same for every
user, which each user MAY turn off for themselves. Together they MUST
describe how to use every tool the sandbox image installs (SBX-021), and one
of them MUST describe how to write a skill and save it (AGT-026). A user's
skill MUST NOT take the name of a built-in skill (ADR-0096).

Rationale: the toolbox is used often; how to use it belongs in skills,
read when needed, and must not drift from the image.

## AGT-025: Skills from untrusted sources

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration, security

Each skill MUST record its origin: written in the editor, uploaded, imported
with its URL, or saved by the assistant with its conversation. Uploaded and
imported skills MUST be untrusted, and so MUST a skill saved by the
assistant in a run that has untrusted content when it calls the tool
(AGT-003). Editing a skill MUST NOT change whether it is trusted; only the
user, explicitly, MUST be able to mark an untrusted skill trusted. The
catalog MUST mark untrusted skills as from an untrusted source, and a run
offered any untrusted skill MUST count as having untrusted content from its
start (AGT-004); loading one MUST mark what it brings in as untrusted
content. The scripts of every skill MUST run only in the sandbox (ADR-0096,
ADR-0116).

Rationale: threats T-25 and T-36. A description reaches every run where its
skill is on, loaded or not.

## AGT-026: The assistant saves skills

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

The assistant MUST be able to save a folder of its sandbox as one of the
user's skills only through a mediated tool, `save_skill`, which creates the
skill or replaces the user's skill of the same name, never a built-in skill,
and which asks for approval by default. Its approval request MUST show the
skill's name, description and files, and whether it replaces one, as read
when the request is made; a folder that changed after the approval MUST NOT
be saved, and replacing an untrusted skill MUST leave it untrusted. It MUST
NOT be offered in temporary conversations (CNV-011, ADR-0096, ADR-0124).

Rationale: the assistant turns work it did into a skill the user can reuse.

## AGT-027: A run's limit of model requests

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

A run MUST make at most the number of model requests the instance admin
configures, 200 by default. A run that reaches it MUST fail with the code
`run.step_limit`, never `internal.error`, and keep in the conversation what
it did until then; clients MUST say that the assistant stopped after many
steps and that the user can ask it to continue (UX-014). The agent's
working instructions MUST tell it to keep work in progress that takes many
steps in a folder of `/workspace`, so that a run that stops does not lose
it (ADR-0097).

Rationale: the first long task a user tried stopped at a default limit
nobody had chosen, as an internal error, and lost its work.

## AGT-028: Tools of an MCP server are reviewed

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration, security

A tool of a remote MCP server MUST be offered to the model only after the
server's owner accepted it, having been shown its name, title, description,
input schema and annotations as the server listed them, and only while the
server lists its title, description and input schema exactly as accepted. A
tool that changed, or a new one, MUST NOT be offered until the owner accepts
it again, and an approved call to a tool that is no longer offered as
accepted MUST NOT run. An acceptance MUST be refused when the server's
listing changed after the owner saw it, and a new address MUST clear a
server's acceptances. A tool whose name, title or description holds
invisible or bidirectional control characters MUST NOT be accepted.
Accepted descriptions MUST NOT by themselves make a run have untrusted
content. A run that finds an accepted tool changed or gone MUST keep that
listing as the server's, and its instructions MUST name the server and say
that some of its tools wait for the user's review (ADR-0099, ADR-0128,
ADR-0157).

Rationale: tool descriptions reach the model in every run, and the server
can change them at any time (T-29).

## AGT-029: Who may use remote MCP servers

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

A tenant admin MUST be able to decide whether the users of their tenant
may use remote MCP servers; by default they MAY. While they may not, a user
of the tenant MUST NOT be able to add a server, refresh one, give it a
token or sign in to it; the control plane MUST NOT connect to the
tenant's servers, so that their tools are not offered and their events
are not received (TSK-008); and the run's instructions MUST say that the
tenant turned servers off. Each user MUST still be able to see and remove
their servers and credentials. A capability class set to `deny` for a user
MUST take away the tools of every server, as it does for other tools of that
class (AGT-002), and that user MUST NOT be able to add a server. A user MUST be able to switch each of their
servers on or off for a conversation and in their defaults, as for tools
(CNV-013); a server added later MUST be on (ADR-0099, ADR-0157).

Rationale: a household may not want its members to connect services, and a
member kept from the internet must not reach it through a server.

## AGT-030: Each user's own credential for an MCP server

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration, security

For a remote MCP server that needs a credential, each user MUST give their
own: a token they enter, or one obtained by signing in to the service
(AGT-031). A credential MUST be used only for its user's runs and requests,
sent only to its server's address, stored encrypted, and never returned by
the API or shown to tenant admins, other users, sandboxes, clients or logs
(MOD-002). A token MUST be tried when given and refused when the server
refuses it. A user MUST be able to remove their credential. A user without a
credential, or whose credential the server refuses or that cannot be
renewed, MUST NOT be offered the server's tools, and the run's instructions
MUST say that their account is not connected. A new address, authentication
or OAuth client of a server MUST make every credential given for it before
unusable (ADR-0099), and a new address MUST NOT receive the client secret
given for the old one (ADR-0128).

Rationale: most services know each person; a shared credential would let
one user act on a service as another (T-37).

## AGT-031: Signing in to an MCP server with OAuth

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration, security

A user MUST be able to obtain their credential for a remote MCP server by
signing in to the service in their browser, with OAuth 2.1's authorization
code flow and PKCE (`S256`), as the MCP authorization specification
describes. The control plane MUST find the server's authorization server
from its metadata, and use a client given by the server's owner, its own
Client ID Metadata Document when the authorization server reads them, or a client
registered dynamically. Each server MUST have a redirect address and a
Client ID Metadata Document of its own, the document naming only its
address, and a sign-in MUST be completed only at the redirect address of its
server (ADR-0122). Each sign-in MUST be bound to the user who started it, used
once, and expire after 10 minutes; its `state` MUST be checked, and the
issuer when the authorization server returns it. Tokens MUST be asked for
the resource the server's metadata names (`resource`), which MUST be the
server's address or contain it on the same origin, and renewed once at a
time per credential. The
requests the control plane makes for OAuth MUST follow the server's address
rules (AGT-019) (ADR-0100).

Rationale: many hosted servers accept no other credential, and people who
are not technical cannot create tokens (T-38).

## AGT-032: Searching the user's conversations

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 2
- **Verification:** integration

The assistant SHOULD have a tool, `search_conversations`, that finds the
user's conversations by words of their titles and messages, as the search of
CNV-009 does, with each conversation's ID, title, time and a short excerpt
of the match. It MUST NOT find a temporary conversation (CNV-011), what a
rewind removed (CNV-004), or another user's conversation (TEN-007). It MUST
be in the `reads_private_data` class, and its result MUST be untrusted
content exactly when a conversation it shows holds untrusted content on its
active path (AGT-003) (ADR-0107).

## AGT-033: Reading another conversation

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 2
- **Verification:** integration, security

The assistant SHOULD have a tool, `read_conversation`, that reads the
messages of one of the user's conversations on its active path: what the
user and the assistant wrote, and the names of the tools called, without
their results, bounded as tool results are (AGT-014). It MUST NOT read a
temporary conversation, what a rewind removed, or another user's
conversation. It MUST be in the `reads_private_data` class, and its result
MUST be untrusted content exactly when the conversation it reads holds
untrusted content on its active path (AGT-003) (ADR-0107).

## AGT-034: Internet access

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 2
- **Verification:** integration, security, eval

Internet access MUST be one permission of a conversation, given by its user.
Without it, `web_search` and `read_page` MUST NOT run and the conversation's
sandbox MUST have no network (SBX-024); with it, they run without further
approval and the sandbox reaches public addresses (SBX-004). Commands MUST
NOT need approval for the network they might use.

A call to `web_search` or `read_page` without internet access MUST ask for
it, and the agent MUST have a tool, `request_internet_access`, without
arguments, that asks for it; the request MUST be made whether or not the run
has untrusted content. All the calls of one run that need internet access
MUST make one approval request, which MUST say what internet access lets the
assistant do, that what the conversation holds and its files could then be
sent out, whether the run has untrusted content (AGT-003), and the web calls
that wait for it with their arguments, all from the stored calls (AGT-012).
The request MUST offer only to deny it, to allow it for the turn, or to allow
it in the conversation.

When it is allowed, the waiting calls MUST run. When it is denied or expires
(AGT-007), every waiting call MUST be denied, the model MUST be told, and
any later call that needs internet access in the same turn MUST be denied
without asking. Internet access MUST be an allowance as AGT-006 defines
them: created only by answering an approval request, or by its user turning
it on for that conversation (UX-042), shown with the conversation,
withdrawable by its user, and never copied into a fork; withdrawing it MUST
take the network from a running sandbox at once, and from the turn that is
going on. A run MUST read the conversation's internet access again before
each call that needs it (ADR-0115). There
MUST NOT be internet access that outlasts its conversation, other than a
task grant (TSK-004), nor a setting that gives it to new conversations. The
agent's instructions MUST say that the sandbox has no network and the web
tools do not run without internet access, and that the assistant asks for
it once, when the work needs it, rather than trying commands that fail
(ADR-0113).

Rationale: one question the user can predict and understand, in place of a
prompt for each call; and a sandbox without network cannot complete the
lethal trifecta, whatever the run has read (T-08).

## AGT-035: Delegating work

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 3
- **Verification:** integration

The assistant SHOULD have a tool, `delegate`, that hands a self-contained
brief to a delegated run of the agent and returns its report: the delegated
run's final answer, bounded as tool results are (AGT-014). A delegated run
MUST be given its brief as its only message, without the conversation's
history, its task list, the user's memory or the conversation's additional
instructions; it MUST run on the delegating run's model. Calls of `delegate`
made in one answer MUST run at the same time, at most four of one run at
once, the others waiting their turn, and a run MUST make at most ten
delegations; a call beyond them MUST NOT start a delegated run, and the model
MUST be told. A delegated run MUST NOT be offered `delegate`. The tool MUST
be in the `reads_private_data` class, allowed by default, and the user MUST
be able to switch it off (CNV-013) (ADR-0136).

Rationale: independent parts of a piece of work run at the same time, a long
piece leaves only its report in the delegating run's context, and a second
opinion is formed from the brief alone.

## AGT-036: What a delegated run may do

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 3
- **Verification:** integration, security

A delegated run MUST work in its conversation's sandbox, with the delegating
run's tools as the user's permissions and switches leave them (AGT-002,
CNV-013), except `delegate`, `ask_user_question`, the task list's tools,
`offer_download`, the memory tools, `save_skill`, `propose_task`,
`update_task`, `request_internet_access` and the tools of remote MCP
servers, which it MUST NOT be offered. A delegated run MUST NOT ask the user
anything: a call of it that needs approval MUST run only when a task grant
of the delegating run covers it (TSK-004), and MUST otherwise be denied,
recorded as `not_granted` (AGT-008), with the model told that it did not run
and that it should say what it needed in its report. A delegated run MUST
have the internet access of its conversation and of the delegating run's
turn, read again before each call that needs it (AGT-034), and none other
(ADR-0136).

Rationale: nobody can answer a delegated run, and delegation must not become
a way to act without the approvals the delegating run would need (T-49).

## AGT-037: Provenance through delegation

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 3
- **Verification:** integration, security

A delegated run MUST count as having untrusted content from its start when
the delegating run holds untrusted content at the call (AGT-003). The report
of a delegated run that holds untrusted content at its end MUST be untrusted
content of the delegating run, also when the report is written in the
delegated run's own words (ADR-0136).

Rationale: a brief can carry injected instructions into a delegated run, and
a report can carry them back; neither may pass unseen (T-48).

## AGT-038: Delegated runs end, fail and survive with their run

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 3
- **Verification:** integration

A delegated run MUST end when its delegating run is stopped (CNV-003),
fails or ends. A delegated run that
fails, or reaches the limit of model requests of a run (AGT-027), MUST give
a report that says so with its error code, and the delegating run MUST go
on. A delegated run MUST be durable on its own: a delegating run that starts
again after a crash MUST wait for the delegated run of the same call, not
start another. The model requests of a delegated run MUST be recorded in the
cost ledger (MOD-006) with the purpose `delegation` and the delegating run's
ID, and its tool calls MUST be audited (AGT-008). Each delegation MUST be
kept with its delegating run, with its brief, status and report, and deleted
with it (ADR-0136).

## AGT-039: Browsing the web

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 3
- **Verification:** integration, security, eval

The agent MUST be able to drive a browser in the conversation's sandbox
(SBX-026), one action per tool call, with the browser tools of ADR-0138:
opening an `http` or `https` address, reading the page whole or in part,
finding its elements, clicking, typing, pressing keys, choosing options,
scrolling, waiting, running JavaScript in the page, extracting data,
downloading files into the sandbox, and calling the tools a page registers
for agents. Later calls in the same sandbox MUST act on the page the earlier
ones left. The browser tools MUST be tools of the system, whose names,
descriptions and parameters do not change with the browser's release, and
MUST NOT include tools that sign in, or that send the page to a model or a
service of a third party. They MUST need internet access as `read_page`
does (AGT-034), and their results MUST be untrusted content (AGT-003),
bounded like other tool output (AGT-014). A call that finds the browser
started afresh MUST say so in its result. When an action or a page fails,
the tool MUST tell the model why, and the run MUST go on.

The browser tools, and the instructions about them, MUST NOT be offered to
the model until it loads the browser: before that, it MUST see only a
description of one sentence and a tool to load it, and once loaded the
browser tools MUST be offered for the rest of the conversation. Loading the
browser MUST NOT start it or need internet access. With every browser tool
switched off, the browser MUST NOT be offered at all. Evals MUST show that
models load the browser when a task needs a site, and not when reading a
page is enough (ADR-0138).

Rationale: many sites show what they hold only after a search, a choice or
a click, and the model must see the page between its steps; the definitions
of the browser tools would otherwise fill the context of every request,
browsing or not.

## AGT-040: Reading pages that need JavaScript

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 3
- **Verification:** integration

When `read_page` cannot read a page, or keeps less than 1,000 characters of
its main text, it MUST load the page in the sandbox's browser, running its
scripts, and return the rendered page as Markdown, saying that it was
rendered. Rendering MUST NOT take more than 10 seconds before the page is
read as it is, and MUST NOT use or change the state of the browser tools
(AGT-039). Everything else of AGT-021 applies (ADR-0138).

Rationale: pages built by JavaScript hold a frame and a script, and
`read_page` returned a few words for them.

## AGT-041: Internal origins of a tenant

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 4
- **Verification:** integration, security

A tenant admin who is also the instance admin MUST be able to keep the
tenant's internal origins: at most 20 origins on its network, each an
`http` or `https` scheme, a host name or IP literal and a port, without
user, path, query or fragment. No other user MAY change the list; tenant
admins MAY read it. A remote MCP server whose address has one of these
origins MAY reach that origin at a private or local address, whoever added
it, as one whose address the instance admin set (AGT-019); an address an
OAuth flow finds on another origin MUST be checked as any other. The list
MUST be read at each connection, so that a server of an origin removed from
it is refused from its next connection (ADR-0157).

Rationale: services such as home automation sit on the
local network, which only the instance admin may open to the control
plane (T-21, T-60).

## AGT-042: A reviewing model may approve calls that only read

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 4
- **Verification:** integration, e2e, security

A tenant admin MUST be able to choose how tool calls are approved for the
tenant's members: every call that needs approval waits for its user, which
MUST be the default, or a reviewing model reviews them first. The admin
MUST be able to choose the reviewing model among the tenant's models; by
default it MUST be the tenant's default model. The setting MUST say that a
model can be misled by what it reviews.

When the tenant chose to review, each approval request of a call to a
device, to a remote MCP server, or of a tool asked by default or by a tool
permission, in a run that waits for its user, MUST first be shown to the
reviewing model: the tool's name and description, the call's arguments and
where it goes, and never the conversation. Its verdict MUST be one of:
`reads`, which approves that one call at once; `changes`, which leaves it
to its user; and `harmful`, which leaves it to its user with a warning. A
review that fails or that the spend limits do not allow MUST count as
`changes`. A tool of the `irreversible` or `physical` class, a tool of the
web app that a phone answers (UX-046), a request for internet access, a proposed task, a question, and the calls of a task's
runs MUST NOT be reviewed. A member whose data egress policy refuses the
reviewing model MUST have no call reviewed (MOD-003). Each review MUST
count in the tenant's usage and spend limits (MOD-004).

A call the reviewing model approved MUST show in the conversation and in
its audit event as approved by it (AGT-008), and an approval request MUST
show the verdict of a call that was reviewed (ADR-0164).

Rationale: users asked to approve every call that only reads approve
without reading, which protects nothing (T-61).
