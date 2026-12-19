# ADR-0165: How long the reading still lasts

- **Status:** Accepted
- **Date:** 2026-12-19
- **Deciders:** @tapionx
- **Related:** UX-005, ADR-0088, ADR-0162

## Context

While a hands-free answer is read, the screen says which step the turn is
at, which piece of the answer is read and how long that step has taken
(UX-005): "Reading the answer, part 4 of 4 · 15 s". Pieces are how the
client asks the speech model for audio (ADR-0162), not something the user
knows of, and the seconds count up from the start of each piece. Used every
day, the line tells nothing of what the user wants to know while they
listen, in the car or at the stove: how long Sibillo will still be talking.

The client knows how long the audio it has already received lasts, and has
the text of the rest; until that text has become audio, how long it will
take to say is an estimate.

## Decision

1. **The time left, for the whole answer.** While the answer is read aloud,
   the step line says how long the reading still lasts, for every piece of
   the answer together, in place of which piece is read and the seconds of
   that piece: "Reading the answer · about 1 min 20 s left". Under it, a
   bar shows how much of the reading is behind, of the whole answer.

2. **Estimated from the reading itself.** The time left is the audio
   already received and not yet heard, plus the text not yet turned into
   audio, at the pace of the voice: the characters of the pieces received so
   far in this reading, divided by the seconds their audio lasts. Before the
   first piece has arrived, the pace is 15 characters a second.

3. **What is written so far.** While the answer is still written, the
   estimate counts only the text written so far, and says so: "at least
   40 s left". The bar then measures the reading against what is known of
   the answer, and may move back as more of it is written.

4. **Steady numbers.** The time left is shown rounded up: to 5 seconds
   under a minute, to 10 seconds above, and updated every second; a moment
   of an estimate that moves both ways does not make the number jump.

5. **The other steps keep their seconds.** Transcribing, writing the answer
   and preparing the voice still say how long the step has taken, so that a
   slow step is not taken for a stuck one (UX-005).

## Consequences

- The user hears an answer knowing how long it lasts, and can choose to
  stop it.
- The first estimate is a guess at a voice's pace, and becomes accurate
  once the first piece has been heard.
- Pieces are no longer named on the screen; they stay how the client asks
  for the audio.

## Alternatives considered

- **Keep the parts.** "Part 2 of 5" says how many requests are left, not
  how long; the pieces grow in size (ADR-0162), so two parts can last far
  longer than three.
- **Ask the speech model for the duration first.** No speech endpoint says
  how long a text will take before it makes the audio.
