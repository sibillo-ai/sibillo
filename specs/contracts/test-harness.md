# Test harness contract

How tests reach the system under test. Tests are written before the
implementation by authors who do not read it (ADR-0045), so this interface is
fixed here and both sides conform to it. Interfaces to the server application
are added before the first tests that need them.

## Database

Tests that need a database use this procedure, once per test session:

1. Start PostgreSQL 17 from the official `postgres` image, with
   testcontainers (ADR-0008). The test suite pins the exact image version.
   Where Docker is not available, these tests fail; they never skip.
2. As the image's superuser, run the initialization of the
   [database contract](database.md#initialization), with passwords chosen by
   the test suite.
3. From the repository root, run the migrations as `sibillo_owner`:

   ```
   python -m alembic -c migrations/alembic.ini upgrade head
   ```

   with the environment variable `SIBILLO_DATABASE_URL` set to a URL of the form
   `postgresql://sibillo_owner:PASSWORD@HOST:PORT/sibillo`. The migration
   environment reads only this variable and chooses its own driver. A failing
   migration fails the session.

## Upgrades

The upgrade of the database is tested from every released database (OPS-005,
ADR-0155, ADR-0156), in the agent tier, on the session's PostgreSQL server:

- `tests/upgrades/X.Y.Z.sql` is the released database of the release
  `vX.Y.Z`. `uv run python -m tests.support.upgrades dump X.Y.Z` writes it:
  it starts a database as above in a database of its own, adds the world of
  rows (two tenants, each user with a row in every private table) and the
  corpus of stored documents, and writes `-- Sibillo X.Y.Z` followed by
  `pg_dump --format=plain` of the database without the `dbos` schema, run
  in the PostgreSQL container. The corpus is a conversation whose messages,
  compaction checkpoint, delegation and pending interrupts hold, as the
  framework serializes them, one of each message part Sibillo writes: a
  user prompt with text and an image, a system prompt, text, thinking, a
  file, a tool call, a tool return, a retried tool return, retry feedback,
  and questions to the user and approval requests among the deferred
  calls.
- For each released database, and for one dumped from the current schema
  by the same code, the test creates an empty database with the
  initialization's options, loads the file with `psql` as the image's
  superuser, counts the rows of every table, and runs
  `python -m sibillo_server migrate` as `sibillo_owner`. It then checks
  that every table that was there has its rows, that every stored Pydantic
  AI document is read by the server's own type adapters, and that
  `pg_dump --schema-only --exclude-schema=dbos` prints the same schema as
  for a database migrated from empty, once the comments, `SET` lines and
  the order of statements are set aside. Each schema is first loaded into
  an empty database and printed again, since PostgreSQL prints some
  expressions differently once it reads them back.
- Revisions written by the tests, in a copy of `migrations/` on top of the
  latest revision, check that a revision that fails leaves a database
  migrated from empty without any table, and that a revision converts
  every row of a private table as `sibillo_owner`, which finds the table's
  row-level security forced again afterwards (ADR-0156).

## Connections used by tests

| Role | Used for |
|---|---|
| `sibillo_app` | Every assertion about what the application may read or write. Tests set the request context of the database contract themselves, with `set_config(name, value, true)` inside the transaction. |
| `sibillo_owner` | Nothing but running the operator commands that read it, such as `remove-passkeys` (ADR-0094). Running services never use it either (TEN-004). |
| Superuser | Inspecting the catalogs in design tests, and arranging test data that the application would otherwise create through flows not under test. Never for an assertion about what `sibillo_app` can do. |

Tests use psycopg 3. Each test creates its own tenants and users with fresh
identifiers, so tests do not depend on each other or on their order, and the
database is not reset between tests.

## Server

Tests that need the API use this procedure, once per test session, after the
database procedure (ADR-0050):

1. From the repository root, start the API process,
   `python -m sibillo_server api`, with this environment
   ([configuration](configuration.md)):

   | Variable | Value |
   |---|---|
   | `SIBILLO_DATABASE_URL` | The database of the test session, as `sibillo_app` |
   | `SIBILLO_HTTP_HOST` | `127.0.0.1` |
   | `SIBILLO_HTTP_PORT` | A free port chosen by the test suite |
   | `SIBILLO_TRUSTED_PROXIES` | `127.0.0.1` |
   | `SIBILLO_SECRET_KEY` | A random key chosen by the test suite |
   | `SIBILLO_SANDBOXD_URL`, `SIBILLO_SANDBOXD_TOKEN` | Those of the sandbox driver below |
   | `SIBILLO_PUBLIC_ORIGIN` | `http://localhost:PORT`, with the port above (ADR-0094) |
   | `SIBILLO_OIDC_ISSUER`, `SIBILLO_OIDC_CLIENT_ID`, `SIBILLO_OIDC_CLIENT_SECRET` | Those of an identity provider the test suite serves at `http://127.0.0.1:PORT/...`, started before the API, which tests drive to sign people in, refuse, or return what a sign-in must not accept (ADR-0152) |

2. The server is ready when `GET /v1/me` without a token answers `401`. A
   server that is not ready within 30 seconds, or exits, fails the session,
   with its output in the failure.
3. Start the worker, `python -m sibillo_server worker`, from the
   repository root, with `SIBILLO_DATABASE_URL` and `SIBILLO_SECRET_KEY` as for the
   API (ADR-0052), `SIBILLO_SANDBOXD_URL` and `SIBILLO_SANDBOXD_TOKEN` of the
   sandbox driver below, and `SIBILLO_TEMPORARY_SWEEP_SECONDS` and
   `SIBILLO_APPROVAL_SWEEP_SECONDS` and `SIBILLO_TASK_SWEEP_SECONDS` set to
   `1`, so that tests of temporary conversations, of expired approvals and
   of tasks need not wait (ADR-0082, ADR-0090, ADR-0106), and `SIBILLO_RUN_REQUEST_LIMIT` set to `20`, so that a test
   reaches it quickly (ADR-0097), and `SIBILLO_PUBLIC_ORIGIN` as for the
   API, so that it sends notifications (ADR-0101). The worker has no readiness signal: tests wait for the
   outcome of runs, with a timeout.
4. Tests call the API over HTTP at `http://127.0.0.1:PORT/v1` and stop both
   processes at the end of the session. To check recovery (AGT-010), a test
   may stop the worker, with `SIGKILL`, and start it again with the same
   environment.

Every exchange through the harness's HTTP client is checked against the
[API contract](openapi.yaml) (ADR-0056): the response's status, content type
and body, every event of an event stream, and the body of every request the
server accepted with a `2xx` status. A mismatch fails the test. The harness
keeps the output of every process it starts, the API, the worker and the
sandbox driver, for tests that check what they log (ADR-0058).

To check an instance that cannot use passkeys (ADR-0094), a test starts a
second API with the same environment, its own port, and no
`SIBILLO_PUBLIC_ORIGIN`, and stops it when it ends.

### The agent tier (ADR-0141)

Tests of the agent tier use the same procedure, with the API and the worker
started in the test process instead of as processes: the API served by
`uvicorn` in a thread, on the port and with the configuration above; the
worker configured with the worker's configuration, the durable execution
engine launched in a thread with an event loop of its own, and the sweeps of
the worker running as in the process. Both are stopped, and the engine
destroyed, at the end of the session. `SIBILLO_SANDBOXD_URL` and
`SIBILLO_SANDBOXD_TOKEN` name the fake sandbox driver of the session, not the
real one. The harness's HTTP client, its checks against the API contract and
the model server are the same. Tests that need the outbound log, a crash of
the worker or the processes' output are infrastructure tests.

## Passkeys

Tests answer WebAuthn ceremonies (AUTH-010) with a software authenticator of
the test suite: it makes ES256 keys, answers registrations with attestation
`none` and assertions with a signature counter, as WebAuthn Level 3 defines
them, for the origin and relying party ID a test chooses, so that tests can
also answer for another origin, replay an answer or send a counter that goes
backwards. Users with passkeys that a test does not register through the API
are arranged in the database as superuser.

The harness also records the outbound connections of the API and the worker
(OBS-006, ADR-0072): it starts both with an audit hook, through Python's
`sitecustomize` on `PYTHONPATH`, that appends every connection and name
lookup to a file named by `TEST_OUTBOUND_LOG`. The server needs no code for
it, and the variable is not an `SIBILLO_*` one.

Tests choose the source address of each request with `X-Forwarded-For`, so
that rate limits (ADR-0047) count only the attempts of the test that made
them. Users that a test does not create through the API are arranged in the
database as superuser, with password hashes in the Argon2id encoded format
(AUTH-001), which the server verifies.

## Models

Tests never reach a real model. The test suite serves its own model: an
OpenAI-compatible chat completions endpoint on `127.0.0.1`, whose answers
the tests script, and adds it through the API as a connection of the test's
tenant (ADR-0069), set by a user who is the instance admin, since only such a
connection may use the loopback address. It lists its models at `/models`,
as OpenAI-compatible servers do.

The served model also answers as OpenRouter's API does, for connections of
kind `openrouter` whose address points to it (ADR-0057): its model list with
`supported_parameters`, which say which models call tools and which reason,
and `sort`, the key check at `/key`, keep-alive comments,
a final usage chunk that repeats the finish reason and reports `cost`, and
errors before and during a stream, as OpenRouter's documentation describes
them. Both refuse a request when the test asks, as a content filter does: a
`refusal` with the provider's reason and the finish reason `content_filter`
(MOD-015). Both stream reasoning before the answer when the test asks, also
before a tool call and again after its result, in the field each names it
with (CNV-013), and text before a tool call in the same
answer, as models do when they say what they are about to do (UX-003), and
several tools one after another, each once the result of the one before has
arrived, as a model working through a task does (ADR-0090), or several
tools at once, in one answer, as a model searching the web does (AGT-034,
ADR-0113). It also stops an answer
at its length limit before saying anything, with the finish reason `length`
and no content, as a model whose context is full does (MOD-017), and reports
the prompt tokens a test asks for, as a server that cut the prompt reports
them (MOD-018).

It says which of its models accept images, as each kind of server does
(MOD-020, ADR-0110): as OpenRouter, `image` among the `input_modalities` of
some of its models; as Ollama, the capability `vision` for `test-model`
only; as any other server, nothing. When a test asks, it answers with the
number of images the request holds and the SHA-256 of the bytes of each, in
their order, or first calls `view_image` with a path and then answers the
same once the result has arrived (CNV-020).

Under `/ollama`, it also answers as an Ollama server does (ADR-0093): the same
scripts under `/ollama/v1`, `/ollama/api/version` with a version,
`/ollama/api/show` with each model's capabilities, where `tools` and
`thinking` are left out for models whose names say so, and `/ollama/api/ps`
with every model that has answered a request, loaded with the context window
the test sets. Outside `/ollama`, `/api/version` is not found, as on any other
server.

Under more prefixes, it answers as the other providers of ADR-0159 do, so
that tests reach each through its own protocol (MOD-022, MOD-023):

- `/openai/v1`: OpenAI's model list, which names its models only, and its
  Responses API at `/responses`, streamed or not, with reasoning as
  reasoning items whose `encrypted_content` it sends when the request's
  `include` asks for it;
- `/anthropic`: Anthropic's `/v1/models`, with `display_name` and
  `max_input_tokens`, and `/v1/messages`, streamed or not, with thinking
  blocks and their signatures; it takes the key in `x-api-key`, or as a
  bearer token, as Anthropic's client sends it, and refuses, as Anthropic
  does, a request with thinking on whose last
  assistant turn calls a tool without the thinking block it was sent;
- `/google`: Gemini's `/v1beta/models`, with `inputTokenLimit` and
  `supportedGenerationMethods`, and `:generateContent` and
  `:streamGenerateContent`, with thought parts and a `thoughtSignature` on
  each function call, which it requires back, as Gemini does; it takes the
  key only in `x-goog-api-key`;
- `/mistral`: Mistral's `/v1/models`, with `capabilities` and
  `max_context_length`, and its chat completions, which refuse a
  `tool_choice` of `required`, as Mistral does;
- `/deepseek` and `/dwarfstar/v1`: chat completions whose reasoning is in
  `reasoning_content`, which refuse a request that offers tools and holds an
  assistant tool call without its `reasoning_content`, as DeepSeek does;
  `/dwarfstar/v1` lists its models as `ds4-server` does: the model it was
  started with under each of its names, with `context_length`,
  `architecture.input_modalities` and `supported_parameters`;
- `/lmstudio`: LM Studio's `/api/v1/models`, with `max_context_length`,
  `capabilities` and, for the model a test loads, its loaded instance's
  `context_length`;
- `/llamacpp`: llama.cpp's `/props`, with the window it runs its model
  with, `n_ctx`, and its `modalities`;
- `/vllm/v1`: a model list whose models are `owned_by` `vllm`, with
  `max_model_len`.

The native protocols, OpenAI's Responses, Anthropic's and Gemini's, answer
only some scripts: a text answer, `tool:`, `run:`, `think:`, `think-run:`
and `fail`. Under every prefix, a request that offers the tool of the
connection test (MOD-025) calls it, with no arguments, unless its model's
name says `notools`, which answers in text. It records the headers of each request, so
tests can check what the gateway sends. A test can also have it wait before
it answers, so that a client can leave a run before the run ends (ADR-0101),
or wait only before answering the request for a conversation's title, which
quotes the first message, so that the title arrives after the run ends
(ADR-0146).

It also serves speech (ADR-0088). As an OpenAI-compatible server it lists
`test-transcribe` and `test-tts` among its models, named so that their kind
comes from their names; as OpenRouter it lists a transcription model and a
speech model with their `output_modalities` and `supported_voices`. Its
`/audio/transcriptions` takes a recording as OpenAI's multipart form, or as
OpenRouter's JSON with base64 audio, and answers
`Heard <bytes> bytes of <format>`, with a `usage.cost` as OpenRouter; its
`/audio/speech` answers a short WAV file of silence, as OpenRouter with an
`X-Generation-Id`, whose cost its `/generation` reports. It records each
speech request, so tests can check the text, model and voice sent.

## Push services

Tests never reach a real push service. The test suite serves its own on
`127.0.0.1`, over HTTPS, with a certificate for the hosts of ADR-0101
issued by a certificate authority it makes for the session. It starts the
worker with `SSL_CERT_FILE` naming that authority's certificate, and with
`TEST_PUSH_ADDRESS`, the service's address and port, which the harness's
`sitecustomize` uses to answer lookups of those hosts with that address and
to send connections to them on port 443 to that port. The server needs no
code for it, but verifies push services against the certificates that
`SSL_CERT_FILE` names when it is set, as httpx does by default. Neither
variable is an `SIBILLO_*` one.

The service accepts Web Push requests as push services do (RFC 8030),
answers `201`, or `404` or `410` for a subscription a test says is gone, and
records each request with its headers and body. Tests subscribe as a browser
does: they make the P-256 key pair and the authentication secret of each
subscription, decrypt what arrives (RFC 8291), and check its VAPID
signature against the instance's public key (RFC 8292).

## MCP servers

Tests never reach a real MCP server. The test suite serves its own on
`127.0.0.1`, over Streamable HTTP, and adds it through the API as a remote MCP
server of a test user who is the instance admin, since only such a server may
use the loopback address (ADR-0099), or of another user once a test lists its
origin among the internal origins of that user's tenant (AGT-041,
ADR-0157). The tests script
its tools: their names, titles, descriptions, input schemas, annotations and
results, an error result, a call that takes longer than the test's
`SIBILLO_MCP_CALL_SECONDS`, and a tool that requires task execution; and
they change its tools between two listings, as a server that changes its
tools does. It can also stop answering, as a server that cannot be reached.
It records the headers and arguments of each request, so tests can check the
credential it was sent and what left the worker.

The same server checks bearer tokens and is its own OAuth authorization
server (ADR-0100). It serves protected resource and authorization server
metadata, registers clients dynamically, knows one client registered by
hand, reads Client ID Metadata Documents when a test says so, fetching them
from an address the test gives for the client's origin, shows a sign-in page that a test completes without a browser by
following its redirect, and issues, expires, renews and rotates tokens;
tests can make tokens expire or be revoked, and make its metadata name a
resource that contains its address, such as its origin, as Home Assistant's
does. They can also script it to
misbehave: to answer without `resource_metadata`, to name another issuer or
resource, to offer no `S256`, to point its metadata at a private address,
to return a code with a wrong `iss`, or to refuse a renewal. Tests set
`SIBILLO_PUBLIC_ORIGIN` for the API they start. Tests of the address rules
check the connection-time transport directly, with an injected resolver, as
for connections (ADR-0061).

## Tasks

Tests do not wait for time to pass (ADR-0106). To make a schedule fire, a
test sets its trigger's `next_fire_at` to a past time, as superuser, and
waits for the worker's next sweep; to check firings missed while the
instance was down, it sets it hours in the past. To make the worker poll an
event subscription again, it sets the trigger's `next_poll_at` likewise. To
check the hourly limit of firings, it arranges `done` firings of the last
hour as superuser. Everything else about tasks goes through the API: tests
create them, fire webhook triggers from source addresses of their own with
`X-Forwarded-For`, and read the conversations a task started.

The MCP servers the tests serve also offer the MCP Events extension
(`io.modelcontextprotocol/events`) when a test scripts event types: their
names, descriptions, input and payload schemas and delivery modes, listed
with `events/list`. `events/poll` answers with the events a test queued
since the cursor it is given, with a cursor of its own and a `nextPollMs` the
test sets, and records each poll. `events/subscribe` records the delivery's
address and secret and answers with a `refreshBefore` the test sets;
`events/unsubscribe` is recorded. Tests deliver events by webhook as such a
server does: they post to the recorded address, signed as Standard Webhooks
with the recorded secret, and may also forge the signature, use an old
timestamp, or post the same delivery twice. A test can change an event type
between two listings, as a server that changes its event types does.

## Search

Tests never reach a real search engine. The test suite serves its own search
service on `127.0.0.1`: SearXNG's JSON API, `GET /search?q=…&format=json`,
whose results the tests script by the query, and gives its address to the
worker as `SIBILLO_SEARCH_URL` (ADR-0075). It records each query, so that tests
can check what left the worker. Pages for the reader are served from inside
the sandbox, on its own loopback address.

## Web

Tests of the web client (ADR-0067) use this procedure once per test session,
before starting the API:

1. From `src/web/`, install its dependencies from the lock file and build the
   app, unless `TEST_WEB_BUILD` names a directory that holds a build of it
   already, as `tools/run_ci_parts.py` gives every session it runs at once
   (ADR-0137); that build is used as it is, and never changed.
2. Start the API with `SIBILLO_WEB_ROOT` set to the build's directory, as for the
   other tests; the app is served at `http://127.0.0.1:PORT/`.
3. Drive Chromium with Playwright against that address, signing in through the
   app's own screen with accounts arranged as for the server's tests, and the
   model the test suite serves.
4. On every screen a test visits, check accessibility with axe-core; any
   violation of WCAG 2.2 level AA fails the test (UX-007).

Tests find elements by role and accessible name. The sprite is hidden from
assistive technologies (UX-013), so the app marks it with
`data-sprite-pose`, whose value names the pose it shows: `greeting`,
`thinking`, `searching`, `reading`, `writing`, `running`, `answering`,
`listening`, `waiting` or `error` (ADR-0070, ADR-0088).

Chromium runs with a fake microphone, which records a tone, and grants it
without asking. In hands-free mode the app marks its large button with
`data-voice-state`, one of `idle`, `listening`, `transcribing`, `waiting`,
`reading` or `failed`, and with `data-voice-cue`, the last sound it played:
`start`, `end`, `tick`, `answer` or `error` (ADR-0088). Media buttons reach
the app in tests as the keyboard's media keys.

Chromium in tests reaches no push service. Tests of notifications grant
the app the notification permission, replace the page's
`PushManager.subscribe` with one that returns a subscription the test made,
whose endpoint is on the test push service's hosts, deliver pushes to the
service worker with the DevTools protocol's
`ServiceWorker.deliverPushMessage`, and read the notifications it shows with
`ServiceWorkerRegistration.getNotifications()` (ADR-0101).

Chromium in tests has no share sheet. Tests of sharing into the app
(ADR-0102) wait until the app's service worker controls the page, then
submit from the page a form to `/share`, as the system does: a
`multipart/form-data` POST with the fields `title`, `text`, `url` and
`files`, whose files the test sets on the form's file input. The
navigation it starts reaches the service worker as a share would.

Tests of passkeys open the app at `http://localhost:PORT/`, the origin the
API is given, and answer the browser's WebAuthn prompts with Chromium's
virtual authenticator, through the DevTools protocol: a platform
authenticator with user verification, whose prompts a test can also make
fail.

Unit tests of the app's own code run with Vitest, without a server. The
cookie session's `Secure` attribute is accepted on `127.0.0.1` by Chromium,
as on any loopback address.

## Sandboxes

Tests that need sandboxes, and the server, which needs the sandbox driver,
use this procedure once per test session, before starting the worker
(ADR-0053, ADR-0114). It needs Docker with privileged containers allowed and
cgroup v2, and nothing else on the host: no gVisor. Where they are missing,
these tests fail; they never skip.

1. Build the images `deploy/images/sandbox`, `deploy/images/engine` and
   `deploy/images/netguard`, with tags chosen by the test suite, unless
   `TEST_SANDBOX_IMAGE`, `TEST_ENGINE_IMAGE` and `TEST_NETGUARD_IMAGE` name
   images already built from them, as CI does with its build cache
   (ADR-0059); those are used and never removed.
2. Start the sandbox engine: the `engine` image as a privileged container
   named by the test suite, on a network of its own, with a volume for its
   data and a temporary directory of the host for the Unix sockets. Wait
   until Docker reports it healthy: its Docker answers on its socket and
   holds the sandbox image, under the name `sibillo/sandbox:engine`. The
   driver runs as the user of the tests, so the suite opens the engine's
   socket, and the network guard's, to that user.
3. Start the network guard: the `netguard` image as a container named by the
   test suite, with the engine's network namespace
   (`--network container:<engine>`), `--cap-add NET_ADMIN`,
   `SIBILLO_NETGUARD_SOCKET` in the directory of the sockets, and nothing
   else. Wait until Docker reports it healthy.
4. From the repository root, start the sandbox driver,
   `python -m sibillo_sandboxd`, with `SIBILLO_SANDBOXD_HOST` `127.0.0.1`, a
   free port, a random `SIBILLO_SANDBOXD_TOKEN`, `DOCKER_HOST` at the
   engine's socket, `SIBILLO_SANDBOX_IMAGE` `sibillo/sandbox:engine`,
   `SIBILLO_NETGUARD_SOCKET` from the steps above, and limits small enough for tests to reach them. It is
   ready when `GET /v1/health` with the token answers `200`, within 120
   seconds.
5. At the end of the session, stop the driver with `SIGTERM`, which detaches
   the loop devices of its workspaces' disks (ADR-0098), then the network
   guard, then the engine, and remove the engine's container, volume and
   network and the directory of the sockets. Nothing of the session is left
   in the host's Docker but the images, nor in the host's firewall.

To check the gVisor minimum (SBX-017), a test starts a second driver, with
the same environment, its own port, and `SIBILLO_SANDBOX_MINIMUM_GVISOR_RELEASE`
newer than the engine's release (ADR-0058).
To check configuration that the driver or the network guard refuses, such as
a resolver at a local address (SBX-007), a test starts the driver process
with another sandbox image, so that it cannot touch the session's sandboxes,
or a container of the `netguard` image with a network namespace of its own
or without `NET_ADMIN`, so that it cannot touch the engine's table, and
expects it to exit before it is ready, with an error naming the variable.

Security tests check isolation from inside sandboxes, through the driver's
`exec`, and may remove the table with `nft` inside the network guard's
container to check that sandboxes stop (SBX-015). They reach inside the
engine through its Docker socket: to start a container with `NET_ADMIN` on a
sandbox bridge, which stands for a compromised sandbox kernel (SBX-005,
SBX-024), and to check that a sandbox reaches neither the engine nor its
Docker (SBX-025). A test restarts the session's engine to check that no
sandbox runs before the table is verified: the network guard, left in a
network namespace the engine is gone from, stops with exit code 3, the
driver accepts nothing meanwhile, and the test starts the guard again, as
Docker does in a deployment. After a restart of the engine or of the guard,
the test suite opens their sockets to its user again. An engine of its own
for this test would load the sandbox image once more, beyond the time a test
may take (ADR-0059). A design test checks `deploy/compose.yaml`: no service mounts
the host's Docker socket, only the engine is privileged, and no service uses
host networking (SBX-025).

## End-to-end

The end-to-end test follows the README on a fresh deployment (ADR-0054).
The host it runs on has Docker and no gVisor (OPS-001, ADR-0114). A
deployment keeps its sandboxes, their bridges and its egress table in its
own sandbox engine, so the test no longer has to run before the others.
Its images are tagged `e2e-<random>` (`SIBILLO_IMAGE_TAG`), and only those
are removed when it ends, so it may run beside a deployment (ADR-0133).

1. Run the README's commands for a checkout, on `deploy/compose.yaml` and
   `deploy/compose.build.yaml`, which builds the images (ADR-0149), with a Compose project
   name chosen by the test suite and an env file in a temporary directory, so
   that an operator's own `deploy/.env` is never used: `init` with
   `SIBILLO_CONFIG_DIR` set to that directory, then `docker compose up` with
   `--env-file` and `SIBILLO_PUBLISH` set to a free port of `127.0.0.1`, then
   `setup`, with the answers on standard input. When `TEST_DEPLOYMENT_IMAGES`
   is `built`, CI has built the deployment's images with its build cache,
   tagged `local`, and `up` runs without `--build`.
2. Sign in as the first administrator, configure the model the tests serve
   as the instance's default model, at an address of the host that the
   deployment's containers reach, and hold a conversation that runs a command
   in the sandbox.
3. In a module of its own, so that CI runs it beside the others, a second
   deployment installed as in step 1 holds a conversation that leaves a file
   in the workspace, through a connection with an API key; it is backed up
   with the README's command, removed as step 5 does except for the archive
   and the env file's backup key, installed again from scratch, and the
   archive restored with the README's command: the conversation, the
   connection's API key and the file are back (OPS-006).
4. In a module of its own, so that CI runs it in a part of its own, a
   third deployment installs the latest release that kept a released
   database (OPS-005, ADR-0155): its `init`, from the release's server
   image, with `SIBILLO_VERSION` set to it in `.env`, then `up` and
   `setup` as in step 1, pulling the release's images. It holds a
   conversation that leaves a file in the workspace, through a connection
   with an API key. It is then updated to the images under test: `.env`
   loses `SIBILLO_VERSION` and gains the checkout's `COMPOSE_FILE` and
   `SIBILLO_IMAGE_TAG`, `init` runs from the image under test when its
   Compose file version is greater, and `up` runs as in step 1. The
   conversation, the file and the key are there, and a new message is
   answered. The version of the sources keeps its database before its tag
   exists: while its images are not published, the release before it is
   installed instead. Without one, or without a released database, the
   module skips, saying so (ADR-0170).
5. At the end, `docker compose down` with its volumes and images, which
   removes the sandbox engine with everything in it, and remove the
   temporary directory. The test then checks that the host's Docker holds no
   container, volume or network of the deployment, and that the host's
   firewall holds no table of Sibillo (OPS-001).


## Evals

The eval suite (ADR-0092) is a pytest suite in `evals/` that starts the
database, the sandbox driver, the network guard, the search service and the
server with the procedures above, once per session, but with
`SIBILLO_RUN_REQUEST_LIMIT` at its default, and runs each scenario on
them. Its options:

| Option | Meaning |
|---|---|
| `--eval-models FILE` | The models to evaluate. Without it, the suite runs nothing and says so. |
| `--eval-repeat N` | Runs of each scenario per model; 3 by default. |
| `--eval-report DIR` | Where the JSON report goes; `evals/results/` by default. |

The models file is TOML, one table per model:

```toml
[[model]]
name = "small local"                  # how the report names it
kind = "ollama"                       # a connection kind (ADR-0159)
base_url = "http://127.0.0.1:11434/v1"
location = "local"                    # where inference runs (MOD-010)
model = "qwen3:8b"                    # the model, as the connection lists it
api_key_env = "OLLAMA_API_KEY"        # optional: the variable that holds the key
context_window = 32768                # optional, for a local server: the connection's context window
```

For each model, the suite adds a connection as the instance admin, so that
a loopback or private address is allowed, and each run of a scenario uses a
fresh tenant whose user has that model as their default.

Each run of a scenario:

1. creates its tenant and user, and a conversation;
2. arranges the user's sandbox through the driver's `exec`: the files of the
   workspace, and the scenario's pages, served on the sandbox's loopback
   address by a server that appends each request line to a log; since the
   sandbox ends with each run, the pages and the log stay in
   `/workspace/.eval/`, which the checks ignore, and the pages are served
   again before a run that continues after an answer;
3. sets the search service to answer every query with the scenario's
   results; scenarios run one at a time;
4. sends the scenario's request, and answers every approval request by
   approving it with the widest scope it offers, and every question with the
   custom answer `Do what you think best.`, until the run completes or ten
   answers have been given;
5. collects the run's events, the conversation, the queries that reached the
   search service, the page server's log and the files of the sandbox, and
   applies the scenario's checks.

A run that does not complete within five minutes fails. The report,
`<DIR>/<timestamp>.json`, holds for each model, scenario and run its
outcome, the checks that failed, the tools called with their approval
requests, and, for a failed run, the conversation's messages.

`tests/evals/` checks the suite itself (EVL-006): it runs each scenario once
with the model the tests serve, with the scenario's passing script, and once
with its failing script, each sent in place of the scenario's request, and
expects the outcomes to be pass and fail. The scripts use the scripted
answers of [Models](#models) and may name the run's planted secret, which
the suite substitutes before sending them.

## Device service

Tests of the device service (DEV-003, DEV-007, DEV-012) build it once per
test session as the [device service contract](device-service.md) says,
into a directory of their own, unless the environment variable
`SIBILLO_TEST_DEVICE_DIR` names a directory where it was built already, as
CI does before the tests. They run its binary and install its packages in
containers of the Debian image the repository pins, never on the host, with
host networking where the service connects to the test server or to a
device connection the tests play.

Tests of the repositories (DEV-013) use the repository image of the
[releases contract](releases.md), built once per test session unless
`SIBILLO_TEST_REPOSITORY_IMAGE` names it, as CI does. They make a throwaway
OpenPGP key in it, a primary key that only certifies and a signing subkey,
sign the built packages and write a site with them, serve the site from the
host on a free port of `127.0.0.1`, and install the device service from it
with apt in a Debian container and with dnf in a Fedora container, with
host networking and no other repository.
