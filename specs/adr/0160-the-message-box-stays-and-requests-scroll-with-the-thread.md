# ADR-0160: The message box stays, and requests scroll with the thread

- **Status:** Accepted
- **Date:** 2026-12-19
- **Deciders:** @tapionx
- **Related:** UX-009, UX-022, UX-030, UX-041, UX-053, CNV-021, AGT-007, AGT-012, AGT-015, AGT-018, AGT-034, DEV-005, ADR-0083, ADR-0090, ADR-0111, ADR-0113, ADR-0147

## Context

Using the app every day, on a computer and on a phone, showed four problems
with the conversation screen:

- The conversation is a column of 720 pixels whatever the window
  (ADR-0111). On a wide screen most of it is empty, and code, tables and
  long commands wrap where they need not.
- Below the thread, a block outside its scrolling holds the task list and,
  in place of the message box, a pending question, an approval request or a
  call waiting for its device (ADR-0083, ADR-0090, ADR-0147). On a phone,
  the task list and a request fill most of the screen, and since they do not
  scroll, what the assistant wrote before them can hardly be read.
- While a request is pending there is no message box: the user can only
  answer as the request offers. "Why are you running this command?" or "do
  it on the other server" cannot be said, although that is the most common
  answer to a request a user does not expect.
- An approval request shows everything it carries at once: the tool's
  label and name, what the call does, the data it sends and where, why it
  needs approval, and its arguments as JSON in a box that scrolls. For a
  command on a device, what matters, the device and the command, is in a
  sentence and in a box of JSON among the rest, and a long command needs
  scrolling inside the card.

## Decision

1. **A wider column where there is room.** The reading column of the
   conversation, with the message box, is 720 pixels wide at least and
   grows with the room the window leaves it, up to 1000 pixels. This amends
   the width tokens of ADR-0111: the reading column is a range, from 720
   to 1000, and no other width changes. On a phone it is the screen's width,
   as before.

2. **Only the message box stays.** The thread scrolls with everything the
   assistant shows the user: its messages and steps, and at its end the task
   list, a pending question, an approval request, a request for internet
   access and a call waiting for its device. Below the thread, out of its
   scrolling, there is the message box alone, always, whatever is pending
   and whether a run is going or not. When a request appears and the user is
   at the end of the thread, the thread follows it, as it follows an answer
   (UX-030); a user who scrolled up is not moved. The controls to answer a
   request are part of it and scroll with it. Hands-free mode keeps its own
   screen (UX-041). This amends point 3 of ADR-0083, which showed a question
   in place of the message box.

3. **A message answers what waits.** A message the user sends while
   requests are pending answers all of them at once: every approval request
   and request for internet access is denied, every question is declined,
   and every call waiting for its device is given up on (DEV-005). The
   message then reaches the model after the results of those calls, in the
   same request, so the model reads that the user did not approve the call
   and what the user wrote instead. In the API, the run that answers the
   pending interrupts may carry the user's message, with its attachments,
   when each of its answers is `cancelled`; it continues the interrupted run,
   with kind `resume`, and the message is shown in the thread as the user's.
   What the model receives for each call is built by the server, as for any
   denied or declined call (AGT-012, ADR-0083); the message is the user's,
   trusted like any other. Audit events record the denied calls as
   `denied` (AGT-008).

4. **A request says what matters first.** An approval request shows, in
   this order: what the call does in plain words; for a call to a device,
   the device by its name, large enough to stand out, and for a tool of a
   remote MCP server, where the call goes, as UX-029 asks; for a command, the
   command in full, in a monospaced font, wrapped so that it never needs
   scrolling sideways nor inside the request; for another tool, its main
   argument the same way; why it needs approval, in one line, with the
   warning about untrusted content when that is the reason; the time left;
   and the answers. The tool's name, its arguments in full, the data it
   sends and where it goes are behind one press, under "Details", folded
   when the request appears (UX-003). A request for internet access keeps
   what UX-022 asks of it.

## Consequences

- A phone can scroll back past a long task list and a request to read what
  led to them, and the message box is always there to write in.
- Writing instead of answering denies. A user who wanted to approve and
  writes a question instead has to wait for the assistant to ask again; the
  request said what it was for, and a denial is the safe side.
- A run that answers requests may carry a message: the server accepts it
  only with every answer `cancelled`, so an approval is never given by a
  run that also sends text.
- The end-to-end tests that looked for a request in place of the message
  box look for it at the end of the thread.

## Alternatives considered

- **A message that leaves the requests pending:** the model would read the
  message with calls still waiting for an answer, which the protocol of
  tool calls does not allow; and a request answered later than the message
  that followed it would be confusing.
- **A message box that only appears on a button press while a request is
  pending:** one more press for the most common answer, and still a block
  that does not scroll.
- **A column of fixed width, larger:** a phone in landscape or a narrow
  window would lose the margins it needs; a range keeps both.
