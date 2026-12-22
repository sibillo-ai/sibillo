# ADR-0168: The first start and the first message on hardware of your own

- **Status:** Accepted
- **Date:** 2026-12-22
- **Deciders:** @tapionx
- **Related:** ADR-0073, ADR-0081, ADR-0093, ADR-0114, ADR-0146, ADR-0159, CNV-006, MOD-017, MOD-018, MOD-019, OPS-001

## Context

We installed Sibillo on a clean and slow Debian machine, following only the
README, with an Ollama server and its small model `qwen3.5:4b`:

- **The first message failed.** A connection to a server of your own starts
  with a window of 8192 tokens (ADR-0073). Sibillo's instructions and tools,
  3,400 tokens when ADR-0093 was written, now take about 9,000, so every
  prompt looked cut. The error advised a new conversation, which fails the
  same way.
- **An answer waited minutes for its title.** The title is asked for
  alongside the answer (ADR-0146), and Ollama served one request at a time.
  The title's request came first and did not say how much to reason: the
  model wrote over 6,000 tokens of reasoning for six words, although the
  user had turned reasoning off.
- **The first start failed twice.** The engine imports the sandbox image,
  1.3 GB, at its first start, and was called unhealthy after 120 seconds;
  the network guard's check takes a Python start, and had 3 seconds. Then
  `docker compose up --wait` stops, with no reason a person can act on. A
  small board or a slow disk can do the same.

## Decision

1. **A window that Sibillo fits in.** A connection to a server of your own
   starts with 32768 tokens. A first request, with every built-in tool, takes
   at most half of it, and a test keeps it so. This amends ADR-0073 point 4.
2. **Ollama's window is known when it is connected.** The test of a
   connection asks one of its models (MOD-025), which loads it: Sibillo then
   asks `/api/ps`, as after a response, and records the window. The
   connection's settings warn at once when it is smaller. This amends
   ADR-0093 point 3. The command that the app shows to start Ollama sets the
   window too.
3. **The error says what helps.** A conversation too long and a window too
   small for any conversation get one text, which says what to do in each.
4. **A title never reasons, and is short.** Its request turns reasoning off,
   unless the model is known not to reason, and allows at most 1000 tokens,
   for models that reason anyway. Its text sets the message apart and asks
   only to name its topic: without reasoning, a small model otherwise answers
   the message, or does what it says.
5. **On a server of your own, the title comes after the answer.** For a
   model whose connection is local, the title is asked for once the run has
   its answer, or its request for the user, or has failed; the run still ends
   without it. For a remote provider, which answers many requests at once,
   it stays alongside the answer. This amends ADR-0146 point 1.
6. **A first start may be slow.** A service that is starting is not called
   unhealthy for 5 minutes, and the engine for 15; a check may take 10
   seconds, and the network guard's 30. A service that is ready is still
   healthy at once, and one whose program ends still fails the start.

## Consequences

- An Ollama server at its own default, often 4096 tokens, still cannot
  answer; its administrator is told when connecting it, and how to fix it.
- A server that says nothing of its window, and silently cuts prompts at less
  than 32768 tokens, is not found out until its administrator sets the
  window. With 8192 no message to it was answered at all.
- Connections made before keep their window; there are none after `0.1.0`.
- With a local model, a conversation shows its title just after the first
  answer, and a long first run stays untitled until it ends.
- A service that hangs while it starts is reported after minutes.

## Alternatives considered

- **Fewer instructions and tools for small windows:** worth doing, but a
  small window then fails a few messages later instead.
- **The title alongside the answer, without reasoning:** on a server that
  takes one request at a time the answer still waits for it, and some models
  reason whatever they are asked.
- **The title after the answer everywhere:** remote providers do not make
  anything wait, and titles would come later for nothing.
- **Importing the sandbox image in the background:** the start would be
  quick and the first command would fail or wait instead.
