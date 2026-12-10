# ADR-0159: Providers, each with its own protocol

- **Status:** Accepted
- **Date:** 2026-12-09
- **Deciders:** @tapionx
- **Related:** MOD-001, MOD-008, MOD-009, MOD-010, MOD-011, MOD-013, MOD-014, MOD-019, MOD-022, MOD-023, MOD-024, MOD-025, UX-016, UX-051, UX-052, ADR-0027, ADR-0042, ADR-0057, ADR-0066, ADR-0069, ADR-0073, ADR-0081, ADR-0088, ADR-0093

## Context

A connection has one of two kinds (ADR-0069): `openrouter`, and `openai`
for any server with an OpenAI-compatible API, among which Sibillo
recognizes Ollama (ADR-0093). Every model is called through Chat
Completions. That reaches almost every provider, but an admin has to know
the address and the protocol, and "compatible" differs in what Sibillo
needs:

- **What a model can do.** `GET /models` usually gives names only. Context
  windows, tool support, images and prices come from elsewhere, and each
  provider puts them somewhere else: Anthropic's `max_input_tokens` and
  `capabilities`, Gemini's `inputTokenLimit`, Mistral's
  `max_context_length`, vLLM's `max_model_len`, llama.cpp's `/props`,
  LM Studio's `/api/v1/models`, Ollama's `/api/show`.
- **Reasoning.** DeepSeek's thinking models require the `reasoning_content`
  of earlier turns to be sent back on every request that offers tools, and
  answer 400 otherwise. Anthropic's thinking, with its signatures, and
  OpenAI's reasoning kept across tool calls exist only in their own APIs:
  Anthropic calls its OpenAI-compatible layer a way to test models, without
  thinking or prompt caching; Gemini's is in beta; and from GPT-5.4 on,
  Chat Completions does not call tools with reasoning on.
- **Tools.** Mistral takes `any` where OpenAI takes `required`; llama.cpp
  calls tools only when started with `--jinja`, vLLM only with
  `--enable-auto-tool-choice` and a parser; many local models list well and
  cannot call tools at all.
- **Keys.** Most take a bearer token; Anthropic takes `x-api-key` and a
  version header; local servers usually take none.
- **Reaching a local server.** Ollama, LM Studio and DwarfStar listen on
  `127.0.0.1` by default. Sibillo runs in containers, where that address is
  the container itself, so the first try of nearly every admin is refused,
  with nothing to say why.

A connection that passes its test (MOD-013) can still fail every run: the
test lists models and never asks one anything. And once saved, nothing
tells an admin that a connection stopped working until someone's run fails.

Pydantic AI, the model gateway's framework (ADR-0027), has clients for the
native APIs of OpenAI (Responses), Anthropic, Google and Mistral, and
profiles for the reasoning of DeepSeek and others.

## Decision

1. **A connection names its provider.** The kind of a connection is its
   provider, from a fixed list; `openai_compatible` is any other server
   with an OpenAI-compatible API, as `openai` is today. Each provider
   defines its address, how a key is sent, the protocol, where it reads
   what models can do, and whether it runs locally or remotely:

   | Kind | Provider | Protocol | What models can do |
   |---|---|---|---|
   | `openrouter` | OpenRouter | Chat Completions, as today | its model list (ADR-0069) |
   | `openai` | OpenAI | Responses | the catalog |
   | `anthropic` | Anthropic | Messages | its model list, prices from the catalog |
   | `google` | Google Gemini | Gemini API | its model list, prices from the catalog |
   | `mistral` | Mistral | Mistral API | its model list, prices from the catalog |
   | `deepseek` | DeepSeek | Chat Completions, DeepSeek's reasoning | the catalog |
   | `xai`, `groq`, `cerebras`, `together`, `fireworks`, `moonshot`, `zai`, `alibaba` | xAI, Groq, Cerebras, Together AI, Fireworks AI, Moonshot AI, Z.ai, Alibaba Cloud | Chat Completions | their model lists where they say, and the catalog |
   | `ollama` | Ollama | Chat Completions | `/api/show` and `/api/ps` (ADR-0093) |
   | `dwarfstar` | DwarfStar | Chat Completions, DeepSeek's reasoning | its model list: `context_length`, the `--ctx` it runs with, `input_modalities` and `supported_parameters`, as OpenRouter's |
   | `lmstudio` | LM Studio | Chat Completions | `/api/v1/models` |
   | `llamacpp` | llama.cpp | Chat Completions | `/props` |
   | `vllm` | vLLM | Chat Completions | `max_model_len` in its model list |
   | `openai_compatible` | any other | Chat Completions | the admin, and Ollama recognized (ADR-0093) |

   Remote providers have a documented address, which clients do not ask
   for; the API accepts another, for proxies and tests, as for OpenRouter
   (ADR-0057). Local providers have a usual port, which clients suggest.
   Remote providers are always `remote`; local providers are `local`, which
   only an address the instance admin set may be (MOD-010). The catalog is
   the price catalog Sibillo ships and updates with its releases
   (ADR-0042), which also holds the context windows of most remote models;
   what neither the provider nor the catalog says stays unknown, as
   ADR-0069 point 4 treats it. A window a local server reports is the one
   it runs the model with, and is used before the connection's. A tenant
   admin may name the models that accept images on any connection: the
   names count for the models whose provider does not say (MOD-020).

2. **Each provider is spoken to in its own protocol.** The gateway uses the
   native client Pydantic AI has for the provider, and Chat Completions
   otherwise. It sends back the reasoning of earlier turns in the form the
   provider requires: DeepSeek's `reasoning_content`, Anthropic's thinking
   with its signatures, OpenAI's encrypted reasoning items. It never asks a
   provider to store conversations: OpenAI's Responses are made with
   `store: false`. Speech models still come from providers with
   OpenAI-compatible audio endpoints (ADR-0088), and the list says which.

3. **A connection test asks a model.** After the model list, the test
   (MOD-013) makes one short request to a model of the connection, offering
   it one tool and asking it to call it: the tenant's default model when it
   is the connection's, else the model the tenant would get as its default
   from this connection (MOD-012). The request has a budget of a few
   hundred tokens and is recorded in the admin's cost ledger. The test
   passes when the model answers; the result says whether it called the
   tool, which becomes what Sibillo knows of that model when its provider
   did not say. A refused request fails the test with the provider's
   reason. A connection that offers no chat model skips the step. The
   daily listing of a connection's models (ADR-0069) makes no request.

4. **Loopback addresses are explained.** A connection whose address is a
   loopback address (`127.0.0.1`, `::1`, `localhost`) and is refused fails
   with its own reason: the server runs on the host, Sibillo in its
   containers, so the admin must use the host's address on the network and
   start the server listening on it. Clients say how for each local
   provider.

5. **Every connection has a status.** A connection is `working`,
   `failing` since a time, with the reason, or `untested`. Its test sets
   the status, and so does every model request of a run: a response makes
   it `working`, a failure of the connection itself makes it `failing`,
   that is an address not found, a refused or timed out connection, an
   untrusted certificate, rejected credentials or a server error. A model's
   refusal of one request (MOD-015) does not. Any user's run sets it, so the
   status has a table of its own that every user of the tenant may write,
   as the served context windows do (ADR-0093). Clients show the status in
   the connection list, and for a failing one the reason and how to fix it.

6. **Adding a connection starts from the provider.** Clients show the
   providers in two groups, remote and on your network, with each one's
   name and mark, and for the one chosen, a few steps that say what to do:
   where to create a key, or how to start the server so that Sibillo can
   reach it, with the options it needs, such as llama.cpp's `--jinja`,
   vLLM's tool parser, Ollama's `OLLAMA_HOST`, LM Studio's "Serve on local
   network", and DwarfStar's `--host`, `--ctx` and `--batched-session`.
   They ask only for what the provider needs: a key for a remote provider,
   an address for a local one, and a context window where the server does
   not report one.

7. **Existing connections keep working.** A connection of kind `openai`
   becomes `ollama` when Sibillo recognized Ollama behind it, and
   `openai_compatible` otherwise.

This amends ADR-0069 point 2, whose two kinds become the providers above,
and point 7, whose test gains a request to a model.

## Consequences

- An admin picks a provider, pastes a key or an address, and sees a model
  answer before saving; every model of the big providers gets its reasoning,
  tools and context window right without the admin knowing the protocol.
- Sibillo sends conversations to a provider only in the way it already
  does: one connection, one provider, the same egress rules (MOD-003,
  MOD-009, MOD-010).
- Testing a remote connection costs a few hundred tokens each time.
- Each provider is code and tests to keep up: a client, its model list,
  its reasoning, its errors. Providers that only differ by address cost a
  line; the native ones cost what Pydantic AI does not already do.
- The price catalog becomes a source of context windows too, reviewed with
  each release, like the prices (ADR-0042). It says nothing of tools or
  images: a remote model's tools are known from its provider or a test, and
  its images from its provider or an admin.
- The `kind` values change, so the public API's contract and the
  database's schema change; neither has been released, and an existing
  database needs its rows converted by a script (ADR-0156).

## Alternatives considered

- **OpenAI compatibility everywhere.** One protocol, little code, and
  Anthropic and Gemini reached through layers their makers call a test aid
  or a beta: no thinking, no prompt caching, tool calls that end as `stop`.
  The most used providers would work worst.
- **A proxy such as LiteLLM.** It translates every provider, but it is
  another service to run, another place for keys, and ADR-0027 already
  chose Pydantic AI over it.
- **Presets in the client only.** Clients could fill in an address and
  still use `openai`; the server would still speak Chat Completions to
  Anthropic and Gemini, and would not know where to read context windows.
- **Recognizing every local server.** Probing `/props`, `/api/v1/models`
  and `owned_by` could tell llama.cpp, LM Studio and vLLM apart without the
  admin saying; DwarfStar names itself only in `owned_by`. The admin knows
  what they installed, and choosing it is also how they get the steps to
  start it; recognition stays for Ollama behind `openai_compatible`.
- **Azure OpenAI and Amazon Bedrock now.** Small companies use them, but
  their deployments and AWS credentials need forms of their own. They can
  join the list later.
