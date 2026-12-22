# CNV — Conversations, folders and files

How conversations behave and how they are organized, beyond the basic
operations of API-003. Background: ADR-0031, ADR-0037, ADR-0041, ADR-0044,
journeys J1 to J5, J10 and J13 of the [product description](../product.md).

## CNV-001: Message versions

- **Status:** deprecated
- **Priority:** MUST
- **Phase:** 0
- **Verification:** integration

A user MUST be able to edit one of their earlier messages, or ask for a new
answer to it, without losing what followed it. The earlier continuation MUST
be kept as another version, and the user MUST be able to list the versions,
switch between them and continue from any of them (ADR-0037).

Replaced by CNV-016: editing rewinds, and a fork keeps both ways (ADR-0068).

## CNV-002: Only the active path reaches the model

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** integration

A run MUST receive as history only the messages on the path from the start of
the conversation to the turn it continues, possibly compacted (ADR-0041).
Messages that rewinding deleted (CNV-004) MUST NOT be sent to the model or
used by tools in that run.

## CNV-003: Stopping a run

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** integration

A user MUST be able to stop a queued or running run. A stopped run MUST NOT
start further model or tool calls; the messages it produced before stopping
MUST be kept, and the run MUST be recorded as cancelled.

Rationale: journey J1.

## CNV-004: Rewinding

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

A user MUST be able to rewind a conversation to any earlier turn, or to
before its first turn, and continue from there. What followed that turn MUST
be deleted: its messages, runs and run events (ADR-0068). Rewinding MUST NOT
change files in the conversation's workspace, and the API contract MUST say so;
clients ask first and tell the user (UX-010). A rewind MUST wait until the
workflow of a cancelled run has stopped (ADR-0132). A rewind that deletes a run
holding untrusted content (AGT-003) MUST withdraw the conversation's
allowances, and every later run of that conversation MUST count as having
untrusted content from its start, since its task list and workspace may
carry that content (ADR-0123).

Rationale: journey J2.

## CNV-005: Forking

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** e2e

A user MUST be able to fork a conversation at any turn into a new
conversation, which starts with a copy of the history up to that turn and
then evolves independently. The fork MUST record the conversation and turn it
came from, MUST be placed in the same folder (ADR-0073), and MUST start with a
copy of the original conversation's workspace (SBX-010, ADR-0078). A fork of
a conversation whose runs hold untrusted content anywhere, or whose rewinds
left it untrusted, MUST count as having untrusted content from its start
(ADR-0123).

Rationale: journeys J2 and J3.

## CNV-006: Automatic titles

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 1
- **Verification:** integration

A new conversation SHOULD receive a short title generated from its first
message by the conversation's own model, unless the user has already named
it: while the first answer is being written, or once it is written when the
model's connection is local, since such a server may answer one request at
a time. The request MUST turn reasoning off where the model can reason, and
MUST limit the length of the answer (ADR-0168). Title generation is a model call and is subject to the data egress
policy (MOD-003), to the user's budget (MOD-004) and to the cost ledger
(MOD-006, ADR-0073). The first answer, and any request it ends with for the
user, MUST NOT wait for the title (ADR-0146).

## CNV-007: Folders

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** e2e

A user MUST be able to create, rename and delete folders, and to move
conversations into a folder or out of it. A conversation is in at most one
folder. Deleting a folder MUST NOT delete its conversations, which move out of
it. Folders only group conversations; they carry no instructions or
settings.

Rationale: journey J3.

## CNV-008: Conversation list

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** e2e

The API and clients MUST present a single list of conversations and folders:

- pinned entries first, then the others;
- within each group, ordered by the time of the most recent message, newest
  first, where a folder's time is that of the most recent message of any of
  its conversations;
- conversations and folders can be pinned and unpinned;
- folders can be collapsed and expanded, and the choice is kept for the user
  on every device (ADR-0073).

Clients SHOULD head the entries that are not pinned by when their most
recent message was, in the user's time zone: today, yesterday, the previous
7 days, the previous 30 days, then each earlier month, named by the platform
in the interface language (I18N-006). A heading with no entry under it
SHOULD NOT be shown.

Rationale: journey J3; a long list with no sign of time is read title by
title to find last week's conversation.

## CNV-009: Search

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

A user MUST be able to search the titles and message text of the
conversations they can access. Search results MUST be limited by row-level
security like any other read (TEN-003).

## CNV-010: Sharing within the tenant

- **Status:** deprecated
- **Priority:** MUST
- **Phase:** 1
- **Verification:** security, integration

A user MUST be able to send a read-only copy of a conversation, or of an
artifact, to other users of their tenant. Sharing MUST be explicit
(TEN-007). The system MUST NOT offer links that give access to a
conversation, a file or an artifact without authentication.

Rationale: journey J4.

Set aside: sharing data between users, and the file library, are a possible
later evolution, not planned (ROADMAP, Later).

## CNV-011: Temporary conversations

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

A user MUST be able to start a temporary conversation, which stays temporary.
A temporary conversation MUST NOT be listed with the others or found by
search, MUST NOT be forked, moved into a folder, pinned or archived, and
MUST NOT create or use memory items. It MUST be physically deleted, with its
runs and its workspace, when the user leaves it in a client or signs out, and
at the latest 24 hours after its last activity; a backup made meanwhile keeps
it until the archive is pruned (OPS-010). Its entries in the cost
ledger are kept, without content. Clients MUST show that a conversation is
temporary while it is open (ADR-0082).

Rationale: journey J10.

## CNV-012: File library

- **Status:** deprecated
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration, security

Every user MUST have a file library holding files they choose to keep across
conversations, such as images, PDF files and documents, and any of the user's
conversations MUST be able to reference files of the library. A file attached
to a message goes into that conversation's workspace instead (CNV-017); the
library is a bridge between conversations, and needs a decision of its own
(ADR-0078, ADR-0079). Files MUST be private data of the user
(TEN-008), MUST be made available to the agent in that user's sandbox only,
and MUST be subject to the data egress policy when sent to a remote model
(MOD-003). The user MUST be able to list, rename and delete their files.

Rationale: journey J5.

Set aside: sharing data between users, and the file library, are a possible
later evolution, not planned (ROADMAP, Later).

## CNV-013: Conversation settings

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

A user MUST be able to change, for a conversation and at any turn, the model
among those offered to them (MOD-012), whether the model reasons before it
answers, at one of three levels: off, on or deep, and which of their
permitted tools are enabled (AGT-002), each tool on its own or a whole tool
group at once. Clients MUST list every tool the assistant has, without
exception, by tool group, each with its label and the name the model knows it
by (ADR-0087), and MUST show a tool denied to the user by a tool permission
switched off and locked, saying that a tenant admin turned it off
(ADR-0090). The change applies from the next run. A user MUST be able to set their own defaults for
these settings, and a new conversation MUST start with a copy of them. The
defaults belong to the user alone: until they set one, a new conversation
starts with the tenant's default model, reasoning on, and every permitted
tool enabled, so that a user who changes nothing gets a well-configured
assistant (ADR-0081).

A model known not to reason MUST run without reasoning, and clients MUST
show the setting disabled for it and say why. Clients MUST show each piece
of the model's reasoning, folded, where it happened among the answer's text
and tool activity: before the tool call or the text it led to, and after
the tool results it reasons about (ADR-0085).

Rationale: journey J13.

## CNV-014: Custom instructions

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

A user MUST be able, both as a default for all conversations and for a single
conversation:

- to replace the assistant's base instructions with their own, and restore
  the default at any time;
- to add instructions of their own, kept separate from the base instructions.

A conversation without instructions of its own MUST use the user's default
instructions as they are when each run starts, so that changing a default
changes every such conversation. Clients MUST present the two as separate
settings, the additional instructions first, and the replacement of the base
instructions set apart as a risky change. Clients MUST show the base
instructions that apply, built-in or default, as the text the user changes.

What the assistant needs to use its workspace and its enabled tools MUST
stay in its instructions whatever the user writes, and MUST describe only the
tools enabled for the run. Instructions MUST NOT affect security controls,
which never rely on prompts (ADR-0044, ADR-0081).

Rationale: journey J13.

## CNV-015: Continuity across devices

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** integration

A conversation MUST be continuable from any device where its owner is signed
in, including a run in progress, whose events a second device receives from
the start (API-004).

Rationale: journey J1.

## CNV-016: Editing a message

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration, e2e

A user MUST be able to edit one of their earlier messages. Editing MUST
rewind the conversation to the turn before that message (CNV-004) and send
the edited message as a new turn. To keep what followed as well, the user
forks the conversation first (CNV-005, ADR-0068).

Rationale: journey J2.

## CNV-017: Files attached to a message

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration, e2e

A user MUST be able to attach files to a message, from their device's files
or, on a phone, its camera. Each file MUST upload as soon as it is picked
into `/workspace/uploads/` of the conversation's workspace, never replacing a
file already there, and removing it before sending MUST delete it. The message
MUST list its attachments: the model reads their paths and sizes as part of
the user's message, and the history shows them (ADR-0079).

Rationale: journey J5.

## CNV-018: A failed run leaves a conversation that continues

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

Every message of a run MUST be kept, whatever characters the model's text or
a tool's result holds; characters the database cannot store, such as NUL, are
kept as U+FFFD. After a run fails or is stopped, even while a tool was
working, the next message in the conversation MUST be answered: a tool call
the run left without a result reaches the model as interrupted (ADR-0041).

Rationale: a command that printed a binary file, or a run stopped mid-tool,
must not leave the user with a conversation that can only fail.

## CNV-019: Organizing conversations by dragging

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 1
- **Verification:** e2e

On devices with a mouse or a trackpad, clients SHOULD let the user drag a
conversation in the conversation list: onto a folder to move it into that
folder, onto the pinned entries at the top to pin it, and onto the other
entries to unpin it, taking it out of its folder in both cases. While a
conversation is dragged, clients SHOULD show where it can be dropped, the top
of the list included when nothing is pinned yet. Dragging MUST do nothing the
conversation's menu cannot do, so that a user without a pointer loses
nothing (CNV-007, CNV-008, UX-007).

Rationale: journey J3; moving and pinning from a menu takes three clicks.

## CNV-020: The model sees attached images

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 2
- **Verification:** integration

When the conversation's model accepts images, as its provider says (MOD-020),
images attached to a message SHOULD reach the model as images, besides
their paths in the workspace (CNV-017), as untrusted content (AGT-003); the
assistant SHOULD also be able to look at an image of the workspace with a
tool. With a model that does not accept images, the assistant SHOULD say so
instead of attempting to read them some other way (ADR-0110).

Rationale: journey J5 and persona P2, who show the assistant photos;
attached images now reach the model only as paths, which a model cannot
see.

## CNV-021: A message answers what waits for the user

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 4
- **Verification:** integration

A user MUST be able to send a message while questions, approval requests or
calls waiting for a device are pending. Such a message MUST answer every one
of them: each approval request, the request for internet access included,
denied; each question declined; each call waiting for its device given up
on (DEV-005). The run it starts MUST continue the interrupted run, and the
model MUST receive the results of those calls, built by the server as for
any denied, declined or given up call (AGT-012, AGT-015), followed by the
user's message, with its attachments, in the same request. A run that
answers pending requests and carries a message MUST be refused unless it
answers each of them as declined, so that a message never comes with an
approval. The message MUST be shown in the conversation as the user's, and
each call it denied MUST have its audit event as `denied` (AGT-008)
(ADR-0160).

Rationale: the most common answer to a request the user did not expect is
a question about it, which only Deny or Allow could not say.
