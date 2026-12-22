# MOD — Models and data egress

How the assistant reaches language models, and what may leave the local network.
Background: ADR-0017, ADR-0036, ADR-0042, ADR-0057, ADR-0066, ADR-0069, ADR-0091.

## MOD-001: Provider-agnostic model gateway

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** integration

Every model call MUST go through the model gateway, which MUST support at
least one local provider through an OpenAI-compatible API (e.g. Ollama,
llama.cpp) and at least one remote provider (e.g. OpenRouter).

## MOD-002: Provider credentials stay in the control plane

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** security

Model provider credentials MUST be held only by the model gateway. They MUST
NOT be exposed to sandboxes, clients or logs.

## MOD-003: Data egress policy

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

The model gateway MUST enforce a data egress policy, which allows any model
(`any`) or only models whose inference runs locally (`local_only`, MOD-010).
A tenant admin MUST be able to set the policy of the tenant and of each
user, and each user MUST be able to choose `local_only` for themself; the
policy that applies to a user MUST be the strictest of the three, `any` when
none is set. A tenant admin MUST NOT be able to read or change a user's own
choice.

Every model request the gateway makes for a user, for any purpose (MOD-006),
MUST be checked against the policy that applies to them just before it is
sent, so that a change applies from the next request, also during a run. A
request the policy refuses, or one whose policy cannot be read, MUST be
refused before any data leaves the instance, with the code
`model.egress_refused`: a run fails with it, and the server MUST NOT use
another model instead (MOD-012) (ADR-0017, ADR-0091).

## MOD-004: Budgets per user

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 3
- **Verification:** integration

A tenant admin MUST be able to give each user of their tenant a budget of
up to two limits: a cost limit, an amount in a currency, on the user's
requests to remote models, and a token limit, on the input and output
tokens of their requests to local models (MOD-010). Each limit MUST count
a calendar day, a week from Monday or a month, in a time zone the admin
chooses. The cost counted MUST be that of the user's entries in the cost
ledger in the limit's currency since the period started; the tokens, those
of their entries of local models (ADR-0145).

Before each model request made for the user, the model gateway MUST check
the limit for where the model runs: once the current period's use reaches
it, the request MUST NOT be sent. A new run on such a model MUST then be
refused with `budget.exhausted` before it is created, and so MUST speech; a
run in progress, a task's included, MUST fail with `budget.exhausted`
before its next model request, never during a tool call; and a
conversation's title MUST NOT be asked for.

Rationale: a household that pays a provider learns what a member spent
only at the end of the month, and one that runs its own models has a
machine that one member can keep busy.

## MOD-005: Model attribution

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 1
- **Verification:** e2e

The system SHOULD record which provider and model produced each assistant
message and show it to the user.

## MOD-006: Cost ledger

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** integration

Every model request the gateway makes MUST add an entry to the cost ledger of
the user it was made for, with the provider, the model, the purpose (a run,
a title, a compaction, speech), the conversation and run when there is one,
the input, cached and output tokens, and the cost. Requests to providers that
are not paid per token MUST be recorded with their tokens and a cost of zero.
Ledger entries MUST NOT contain message content (ADR-0042).

Rationale: journey J12.

## MOD-008: Connections managed by tenant admins

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

A tenant admin MUST be able to manage the connections of their tenant through
the public API, and choose the tenant's default model among the models they
offer. The instance MUST NOT have models of its own. Credentials of a
connection MUST be write-only in the API and stored only encrypted (MOD-002,
ADR-0069), and MUST be sent only to the address they were given for: a
change of address of a connection with a key MUST give a new key or remove
it, and MUST be refused otherwise, before any request is made (ADR-0117).

## MOD-009: Connections reach only public addresses

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** security

A request of the model gateway, or a connection test (MOD-013), MUST connect
only to public internet addresses, over `https`, checked when the connection
is made and not only when the address is saved, and MUST NOT follow
redirects, unless the connection's address was set by a user who is the
instance admin. A tenant admin can choose the address, and the request leaves
from the control plane, so anything else would let them reach the
local network (ADR-0061, ADR-0069). Every response MUST be bounded in
size and in total time, and a connection test MUST show resolved addresses
and excerpts of an answer only to the instance admin (ADR-0128).

## MOD-010: Where inference runs

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

Every connection MUST state whether its inference runs locally, on hardware
of the tenant, or remotely, at a provider. Clients MUST show which kind a
conversation uses wherever its model is shown or chosen: a sign beside the
model's name, a server or a cloud, that is also given in words, to assistive
technologies and as a tooltip, with the connection of a remote model. The sign
of a remote model is the warning that the conversation's data leaves the
tenant. The data egress policy (MOD-003) relies on the same statement
(ADR-0066, ADR-0069), so only a connection whose address the instance admin
set MAY be stated as local (ADR-0128).

## MOD-007: Live usage reporting

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

During a run, the server MUST send clients, after each model response, the
context window size of the model, the tokens the context uses, and the
tokens and cost of the run so far. The API MUST provide the cost of each
message and conversation, and the requesting user's spend over the last 24
hours and the last 30 days (ADR-0073).

Rationale: journey J12.

## MOD-011: A connection offers all its models

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

A connection MUST offer every model its provider lists that answers with
text, without models being configured one by one, and say for each whether
it can call tools when the provider tells. OpenRouter's models MUST be
ordered by their use in the past week, most used first (ADR-0069).

## MOD-012: The model of a conversation

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

A new conversation MUST start with its user's default model, or the tenant's
default model when the user has none or theirs is no longer offered
(CNV-013). When a tenant without a default model gets a working connection,
the default model MUST become one of its models: for OpenRouter, its most
used free model that can call tools; for another server, the first model it
lists. A user MUST be able to choose, for a conversation, any model offered by the connections
of their tenant; the choice applies from the conversation's next run. When
the conversation's model is no longer offered, a run MUST fail instead of
using another model. For a user, a model their data egress policy refuses
MUST count as not offered when a new conversation chooses its model, and the
conversation MUST start without a model when both defaults are refused
(ADR-0069, ADR-0091).

## MOD-013: Testing a connection

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration, security

A tenant admin MUST be able to test a connection, saved or not, and the
server MUST test a connection before saving a new address or new
credentials, refusing to save it when the test fails. The result MUST give
each step of the test with its outcome and duration, and for a failure a
reason from a documented list: the name was not found, the connection was
refused, the server did not answer in time, its certificate is not trusted,
the address is not allowed, the server answered with an HTTP error, the
credentials were rejected, or the answer is not a model list. Technical
details MUST NOT contain the credentials (ADR-0069).

## MOD-014: Models without tools

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration, e2e

A run with a model known not to call tools MUST run without tools, answering
from the conversation alone, and clients MUST say so when the model is
chosen and while the conversation uses it. When a model's server refuses
tools that it was given, the run MUST fail with that reason instead of
continuing without them (ADR-0069).

## MOD-015: Requests a model refuses

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration, e2e

When a model or its provider refuses to answer a request, for example
because a content filter flagged it, the run MUST fail with the code
`model.refused` and the reason the provider gave, if any, and clients MUST
show both to the user in the conversation, also after it is reloaded
(UX-014). The conversation MUST stay usable: the user can rephrase the
message or choose another model.

Rationale: a refusal is the model's decision, not a fault of the system,
and the user can only act on it if they see it.

## MOD-017: A model that cannot go on

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration, e2e

A model MUST be given three consecutive retries of each tool, with the
error each failed call caused, before its run gives up. When a model keeps
calling a tool in a way that fails, the run MUST fail with the code
`model.tool_misuse`; when a model's answer stops at its length or context
limit before it says or calls anything, with `model.context_exceeded`.
Neither MUST fail as `internal.error`. Clients MUST say that the model, not
Sibillo, could not go on, and what the user can do: choose another model,
or, for `model.context_exceeded`, give the model's server a larger context
window, such as Ollama's `num_ctx`, or start a new conversation, and that a
new conversation does not help where the first message already fails
(UX-014, ADR-0168).

Rationale: small local models do both, and an internal error sends the
user, or a tenant admin, looking for a fault of the system. Found by
the first eval suite (ADR-0092).

## MOD-018: A cut prompt fails the run

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

When a model's server reports that the prompt of a request reached the
model's context window, less one token, the run MUST fail with
`model.context_exceeded` (MOD-017) and MUST NOT keep that answer: the server
cut the prompt, and the model did not see all of it (ADR-0093). The window
that a connection has until an admin sets it MUST be at least twice what
the first request of a conversation takes, with every built-in tool on
(ADR-0168).

Rationale: a server such as Ollama drops the oldest part of a prompt that
is too large, instructions and the user's message first, and the answer
reads as if nobody had asked anything.

## MOD-019: Ollama servers are recognized

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 1
- **Verification:** integration, e2e

A connection to an Ollama server SHOULD be recognized when it is added, its
address changes or its models are listed again, and its models' tools and
reasoning SHOULD come from the capabilities the server lists (MOD-014,
CNV-013). When its test has asked a model, and after every response from such
a connection, the window the server runs the model with SHOULD be recorded,
and the context window used for the model SHOULD be the smaller of it and the connection's (MOD-007,
AGT-016, MOD-018). Where a model's window is smaller than its connection's,
clients SHOULD tell tenant admins in the connection's settings, with both
windows and how to raise the server's (ADR-0093).

## MOD-016: Data egress policy of a shared space

- **Status:** deprecated
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

A tenant admin MUST be able to set the data egress policy of a shared space
(TEN-007), and a model request carrying data of a shared space MUST follow
the strictest of the space's policy and the policy that applies to the user
(MOD-003, ADR-0091).

Set aside: sharing data between users, and the file library, are a possible
later evolution, not planned (ROADMAP, Later).

## MOD-020: Which models see images

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 2
- **Verification:** integration

The model gateway SHOULD know, for each model of a connection, whether it
accepts images: from OpenRouter's `input_modalities`, from an Ollama
server's capabilities or another provider's model list, and, for a model
whose provider does not say, from what a tenant admin says of the model.
Clients SHOULD show it where a model is chosen (UX-015) (ADR-0110,
ADR-0159).

## MOD-021: Usage over time

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 3
- **Verification:** integration, security

The API MUST give a user, and the tenant admins of their tenant, the
user's usage: their cost per currency, the tokens of their requests to
local and to remote models, and the number of their requests, since their
account was created, per month, per day over the last 30 days in a time
zone the client gives, and per model; the number of their requests whose
price is unknown; and, for each limit of their budget, its use in the
current period, its share of the limit, and when the period started and
ends. A tenant admin MUST receive only these sums, never an entry of the
cost ledger nor anything per conversation or per run (TEN-007, ADR-0145).

Rationale: an admin who sets a budget needs to see what a member uses, and
the member what is left of it.

## MOD-022: Connections to the main providers

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 4
- **Verification:** integration

A tenant admin MUST be able to add a connection to each provider of a
documented list, by its kind, giving only what the provider needs: an API
key for a remote provider, whose address is documented and need not be
given; an address for a local server; and a context window where the
server does not report one. The list MUST include OpenRouter, OpenAI,
Anthropic, Google Gemini, Mistral, DeepSeek, xAI, Groq, Cerebras, Together
AI, Fireworks AI, Moonshot AI, Z.ai and Alibaba Cloud as remote providers,
Ollama, DwarfStar, LM Studio, llama.cpp and vLLM as local servers, and any
other server with an OpenAI-compatible API. A connection to a remote
provider MUST be remote (MOD-010). Where the provider lists what its models
can do, the connection MUST take from there each model's context window,
whether it calls tools and whether it sees images, and otherwise its
context window from the price catalog Sibillo ships, leaving unknown what
neither says (MOD-011, MOD-014, MOD-020, ADR-0159).

Rationale: an admin knows which provider they use, not its address, its
protocol or where it says what its models can do.

## MOD-023: Each provider's own protocol

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 4
- **Verification:** integration

The model gateway MUST reach OpenAI through its Responses API, Anthropic
through its Messages API, Google Gemini through the Gemini API and Mistral
through its own API, and other providers through Chat Completions. It MUST
send back the reasoning of earlier turns in the form the provider requires,
such as DeepSeek's `reasoning_content`, and MUST NOT ask a provider to
store conversations (ADR-0159).

Rationale: thinking, prompt caching and reasoning kept across tool calls
exist only in the providers' own APIs, and a DeepSeek model refuses a
request that drops its reasoning.

## MOD-024: The status of a connection

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 4
- **Verification:** integration

The API MUST give, for each connection, its status: working, failing since
a time and why, or untested. A connection test MUST set it, and so MUST
every model request of a run: a response makes the connection working, and
a failure of the connection itself, as listed for its test (MOD-013), makes
it failing. A model's refusal of a request (MOD-015) MUST NOT change it
(ADR-0159).

Rationale: a connection that stopped working should be found by its admin,
not by the next person whose run fails.

## MOD-025: A connection test asks a model

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 4
- **Verification:** integration

A connection test (MOD-013) MUST end with a short request to a model of the
connection that offers it one tool: the tenant's default model when it is
the connection's, else the model the tenant would get as its default from
the connection (MOD-012); a connection without chat models skips it. The
test MUST pass only when the model answers, and its
result MUST say which model answered, whether it called the tool, and the
reason the provider gave for a refusal. Where the provider did not say
whether the model calls tools, the result MUST become what Sibillo knows of
it (MOD-014). The request MUST be bounded to a few hundred tokens and
recorded in the cost ledger of the admin who asked (MOD-006). A refused
connection to a loopback address MUST fail with its own reason (ADR-0159).

Rationale: a connection whose models cannot answer, or cannot call tools,
used to pass its test and fail every run.
