# ADR-0163: Dictation shown a sentence at a time

- **Status:** Accepted
- **Date:** 2026-12-19
- **Deciders:** @tapionx
- **Related:** UX-005, API-006, ADR-0040, ADR-0088

## Context

A spoken turn is recorded whole and transcribed when the user ends it
(ADR-0040, ADR-0088): while the user speaks, the message box shows only
bars that follow the voice, and after the turn it shows that the text is
being prepared, for as long as the transcription model takes on the whole
recording. Used every day, a long dictation is a monologue without any
sign that it is understood, then a wait.

Streaming transcription would show words as they are said, but it needs
real-time models, which few providers and no small local server offer
(ADR-0088). Every transcription model takes a short recording.

## Decision

1. **A pause closes a piece of the turn.** While the user speaks, the
   client follows the loudness of the voice. Once the voice has been heard,
   a pause of 0.8 seconds closes the piece of the recording before it; a
   piece that grows past 25 seconds is closed at its next pause of 0.3
   seconds. The recording goes on in a new piece at once: a pause still
   never ends the turn (ADR-0040).

2. **Each piece is transcribed at once.** A closed piece is sent to the
   transcription model (API-006) while the user goes on speaking. A piece
   in which no voice was heard is not sent, unless it is the whole turn: a
   microphone whose sound the client cannot follow still has its turn
   transcribed.

3. **The text appears as it is transcribed.** Dictation shows the text of
   the pieces in the message box, in the order they were said, as each one
   returns; hands-free mode shows it under its large button. What the user
   typed in the box before dictating stays before it.

4. **The end of the turn waits only for its last piece.** When the user
   ends the turn, the last piece is transcribed, and the turn's text is the
   text of its pieces, joined by spaces, in order. A piece whose
   transcription fails fails the turn, as a whole recording did. This
   amends point 2 of ADR-0040 and point 6 of ADR-0088, under which the
   whole recording was transcribed once the turn ended.

## Consequences

- The user sees that the dictation is understood while speaking, and a
  long turn is ready seconds after it ends instead of after a transcription
  of all of it.
- A turn makes several transcription requests: their cost is by the
  second of audio for most models, so it barely changes; a model priced by
  request costs more.
- A model hears each piece without the ones before it: a word cut at a
  pause loses its context. Cutting only at pauses keeps words whole.

## Alternatives considered

- **Streaming transcription:** words as they are said, but only with
  real-time models (ADR-0088).
- **Transcribing the recording so far, again and again:** the text grows
  without cuts, but each request sends all the audio before it, so cost and
  waiting grow with the square of the turn's length.
- **The browser's own speech recognition:** free and live, but it sends the
  voice to the browser maker's servers, outside the household's
  connections and its data egress policy (MOD-003), and is missing from
  some browsers.
