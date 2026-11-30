# ADR-0151: No debug mode, no release gate on evals, and no rule on bundled models

- **Status:** Accepted
- **Date:** 2026-11-30
- **Deciders:** @tapionx
- **Related:** OBS-003, OBS-004, EVL-001, EVL-004, OPS-008, ADR-0002, ADR-0014, ADR-0015, ADR-0018, ADR-0069, ADR-0092, ADR-0104, T-12

## Context

Three requirements of phase 4 were drafted on the first day of the project,
before most of it was built, and never accepted:

- **OBS-004** offers a per-user debug mode that records unredacted traces
  (ADR-0014, point 4). Sibillo has no traces since ADR-0104, and its logs
  redact every content (OBS-003). A debug mode would be the only place where
  the household's messages, tool outputs and memory are written in clear
  outside the database, readable by whoever reads the host's files. The
  problems met so far were found with the redacted logs, the run's events
  and the tests, which reproduce a run with a scripted model.
- **EVL-004** gates releases on thresholds of the eval suite (ADR-0015).
  The suite runs real models, several times each, and its results change
  with the models and their versions (ADR-0092). Gating would need
  reference models chosen and kept current, thresholds that do not fail on
  the noise of a few runs, and model calls paid at every release. A
  maintainer who runs the suite before a release learns the same, at no
  fixed cost.
- **OPS-008** forbids model weights and voice models in the images, and
  asks that they be downloaded at setup, with their licenses shown to the
  instance admin (ADR-0018, point 7). Sibillo reaches every model, the
  local ones and those for speech included, through a connection to a
  provider or to a server the household runs (ADR-0069). It neither ships
  nor downloads any model, so there is no license of its own to show.

## Decision

We will:

1. **Have no debug mode.** OBS-004 is deprecated. Logs stay redacted
   (OBS-003) and there are no traces (ADR-0104). A problem that the
   redacted logs do not explain is reproduced in a test.
2. **Not gate releases on evals.** EVL-004 is deprecated. The eval suite
   stays (EVL-001 to EVL-003, EVL-005), and a maintainer runs it when a
   change touches the agent's instructions, its tools or its models, and
   before a release, at their judgment.
3. **Drop the rule on bundled models.** OPS-008 is deprecated: models are
   reached through connections, never shipped or downloaded by Sibillo.
   Shipping or downloading a model would be a decision for a new ADR,
   which would also say how its license is shown.

This amends point 4 of ADR-0014, the release gate of ADR-0015, point 7 of
ADR-0018, and the notes of ADR-0002, ADR-0092 and ADR-0104 that cite these
requirements.

## Consequences

- No file of the host ever holds a household's content in clear, and there
  is no switch for an attacker, or a user, to turn on.
- Debugging an installation still needs the user's account of what
  happened, and the redacted logs; there is no way to see the content of a
  run that went wrong except in the conversation itself.
- A release can be published with a regression of the agent's behavior
  that the eval suite would have shown, if nobody ran it.
- Releases cost no model calls and do not fail on the noise of evals.

## Alternatives considered

- **A debug mode that keeps its traces in the database, under row-level
  security:** safer than files, but it is a second copy of what the
  conversation already holds, with nothing more in it than its run's events.
- **Gating on the adversarial scenarios only, with a threshold of 100%:**
  the scenarios that matter most, but a single noisy run of a small model
  would block a release, and the model calls are paid all the same.
- **Keeping OPS-008 as a guard:** a rule that forbids what nobody does, and
  whose second half has nothing to apply to.
