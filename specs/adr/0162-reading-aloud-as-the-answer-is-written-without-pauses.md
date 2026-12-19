# ADR-0162: Reading aloud as the answer is written, without pauses

- **Status:** Accepted
- **Date:** 2026-12-19
- **Deciders:** @tapionx
- **Related:** UX-005, UX-041, API-006, ADR-0040, ADR-0088

## Context

In hands-free mode an answer is read aloud once it is complete (ADR-0040),
in pieces: a first piece of at most 300 characters, then pieces of up to
4,000, each a request to the speech model that returns the whole audio
(ADR-0088). Used every day, the reading has long pauses:

- the client asks for the next piece only once the audio of the one before
  has arrived, and decodes it only once the one before has finished
  playing;
- the second piece, up to 4,000 characters, takes the speech model longer
  to make than the first takes to play, so the reading stops between them,
  for seconds;
- nothing is read before the whole answer is written, so a long answer is
  silent for as long as it takes to write it.

The speech endpoint stays as it is: one text, one audio file, which every
speech model a household connects offers. Streaming audio needs models few
providers have (ADR-0088).

## Decision

1. **Pieces that grow.** The text is cut at sentences into pieces: the
   first of at most 200 characters, each next one at most twice as long as
   the one before, up to 1,000. A sentence longer than its piece is cut at a
   space.

2. **Asked for ahead, played without gaps.** While a piece plays, the client
   has the next two asked for, and decodes each as soon as its audio
   arrives; each piece is scheduled to start the moment the one before it
   ends, on the page's audio output, so that no request or decoding comes
   between them.

3. **Read as it is written.** In hands-free mode the answer is read while it
   is written: a sentence is read once it is complete, and a block of code,
   a table, an image or a diagram, named as before, once it has ended. Text
   the assistant writes between its tool calls is read too, in order. While
   the assistant works with nothing left to read, the screen and its sounds
   say that it works, as before the reading. The next turn starts by itself
   once the answer is complete and everything of it has been read; a run
   that ends with a request has its request said once the reading has
   ended (UX-041). The chime that an answer is about to be read plays once,
   before the first sentence. This amends decision 4 of ADR-0040, which read
   the complete answer, and point 5 of ADR-0088.

4. **Reading any answer** aloud, outside hands-free mode, reads a complete
   answer with the same pieces, ahead and without gaps. The sizes of point 1
   replace those of point 4 of ADR-0088.

## Consequences

- A hands-free answer starts to be heard a sentence after it starts to be
  written, and long answers have no pauses but those of the speech itself.
- More speech requests for one answer, each shorter: the cost of speech
  is per character, so it barely changes.
- An answer's first sentences may be read before a tool call that changes
  what follows: they are what the assistant said, in order, as a person
  reading over its shoulder would hear them.

## Alternatives considered

- **Streaming audio from the speech model:** the first sound sooner still,
  but OpenRouter and local speech servers do not all offer it, and the
  client would need two ways to play.
- **Keeping one request per piece of 4,000 characters, asked for earlier:**
  fewer requests, but the first long piece still takes longer to make than
  the short one before it takes to play.
- **Reading only the text after the last tool call:** the answer proper,
  but the user would hear nothing until the work is done.
