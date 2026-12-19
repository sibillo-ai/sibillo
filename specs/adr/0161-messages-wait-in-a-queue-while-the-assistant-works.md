# ADR-0161: Messages wait in a queue while the assistant works

- **Status:** Accepted
- **Date:** 2026-12-19
- **Deciders:** @tapionx
- **Related:** UX-053, UX-054, CNV-003, CNV-021, UX-034, ADR-0160

## Context

While a run of the conversation goes on, the message box can be written in,
but sending does nothing: its button stops the run instead. A user who
thinks of something while the assistant works has to keep it in mind, or in
the box, until the answer ends, and a user who sees the assistant going the
wrong way can only stop it and write again.

Other assistants let the user send anyway: the message waits, and is sent
when the answer ends, or at once, stopping the answer.

## Decision

1. **A queue in the client.** While a run of the conversation goes on, the
   message box sends as usual, with its attachments, and the message is
   added to a queue instead of starting a run. The queue is shown above the
   message box, in the order the messages were written, each with buttons to
   remove it and to send it now. It is the client's, on the device where the
   messages were written, kept for each conversation until they are sent or
   removed, also when the app is reloaded; the server knows nothing of it.

2. **Sent when the answer ends.** When the run ends having completed, the
   queued messages are sent at once, together, as one message: their texts
   in their order, separated by a blank line, with every attachment of
   each. A run that ends otherwise, stopped by the user, failed, or waiting
   for a request, leaves the queue as it is: the user sends it, with "Send
   now", or removes it. A message sent while requests are pending answers
   them (CNV-021), and a request that appeared after the message was
   written is a reason to look before it is denied.

3. **Send now stops the answer.** "Send now" stops the run, as the stop
   button does (CNV-003), and, once it has stopped, sends every queued
   message as one, as in point 2. The run's answer so far stays, as for any
   stopped run.

4. **The stop button stays.** While a run goes on and the box is empty, its
   button stops the run (UX-034); once something is written in the box, the
   button sends it to the queue, and stopping stays one press away beside
   it.

## Consequences

- No change to the API or the server: a queued message is an ordinary
  message, sent later.
- A queue is not seen on the user's other devices, and is lost with the
  browser's storage.
- Several queued messages reach the model as one message, so that the run
  answers all of them once rather than each in a run of its own.

## Alternatives considered

- **Delivering a message into the run that goes on, at its next request to
  the model:** the model would change course without stopping, but the API
  would need a way into a running durable workflow, and the maintainer
  prefers stopping, which is what the user means when they are in a hurry.
- **A queue on the server:** seen on every device, but a new resource of the
  API for a short wait that one device owns.
- **Sending each queued message in a run of its own:** one answer for each,
  when the user meant one train of thought.
