# UX — Client experience

What every first-party client must offer, on the web and on the phone.
Clients use only the public API (API-001). Background: ADR-0016, ADR-0039,
ADR-0040, ADR-0042, ADR-0067, ADR-0070, ADR-0111, and the personas and journeys of the
[product description](../product.md).

## UX-001: Installable web app

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** e2e

The web client MUST work in current mobile and desktop browsers and MUST be
installable on the home screen of Android and iOS devices as a web app.

## UX-002: Rich message rendering

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** e2e

Clients MUST render Markdown in messages, including tables, code blocks with
syntax highlighting and a copy action, and mathematical notation. Rendering
MUST NOT execute scripts or load remote resources contained in messages. A
link to another site whose text is not its address MUST show the host it
goes to (ADR-0126).

## UX-003: Simple by default, detailed on request

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 1
- **Verification:** review

Clients SHOULD show tool activity, reasoning and sandbox output as compact
summaries that the user can expand to see full details. Tool activity MUST
appear where it happened among the answer's text, also while the answer
streams, and MUST show whether each call is still running or done. A command
the agent runs in the sandbox MUST say in a few words what it is for, which
clients show above the command (ADR-0085). A command the agent runs on one
of the user's devices MUST be labelled as a command on a device, never as a
sandbox command (DEV-004). When an answer ends and the conversation's
history takes the place of the streamed answer, nothing of the answer MUST
disappear, even for a moment. Approval prompts MUST nevertheless always show
the tool, its arguments and destination in full (ADR-0033).

Rationale: personas P2 and P4 need clarity; persona P1 needs the details.

## UX-004: Notifications

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration, security, e2e

The installable web app MUST be able to receive notifications, with the user's
consent, when a run finishes while the user is away and when an approval or an
answer to a question is pending. Notification payloads MUST NOT contain
message text, titles, tool arguments or other conversation content; they MUST
carry only the kind of event and identifiers needed to open the right
conversation (ADR-0039).

Notifications MUST be off on every device until the user turns them on there,
and the user MUST be able to turn them off again. The server MUST NOT send a
notification for a run that a client of the user is following, or that the
user stopped, and MUST NOT use the subscription of a device session that is
revoked or expired. It MUST accept subscriptions only on the push services
ADR-0101 lists. Opening a notification MUST open its conversation (ADR-0101).

Rationale: journey J8; pending approvals expire (AGT-007), so users must learn
about them in time.

## UX-005: Voice turns

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** e2e, eval

When the tenant has a transcription model (API-006), a user MUST be able
to speak a turn instead of typing it, and when it has a speech model, to have
any answer read aloud. The user ends a turn explicitly, and starts it
explicitly except in hands-free mode; pauses MUST NOT end it, and the
assistant MUST NOT speak while the user's turn is open. Answers to spoken turns MUST NOT be shortened or simplified because
they will be spoken (ADR-0040). Clients MUST offer:

- **dictation:** a spoken turn becomes the text of the message box, which
  the user reviews and sends. While the user speaks, the message box MUST
  show that the voice is being captured, with an animation that follows its
  loudness live, and a button that ends the turn, and MUST show the text of
  what has been said so far: each pause in the voice sends what came
  before it to be transcribed, and its text appears as it returns
  (ADR-0163); once the turn ends, it MUST show that the rest of the text is
  being prepared. The assistant is told
  that the message was dictated, so that it reads past what the
  transcription misheard;
- **reading aloud:** any answer can be read aloud, and stopped; code, tables,
  images and files are named, not read out. A reading MUST NOT pause
  between the pieces it is made of: the next pieces are asked for while one
  plays, and each starts as the one before it ends (ADR-0162);
- **hands-free mode:** for when the user cannot look at the screen, as when
  driving. The upper half of the screen shows the sprite acting out what
  happens: listening, working with its tools, reading the answer aloud
  (UX-013); one large button in the lower half, which a stray touch does not
  miss, starts and ends the user's turn, and shows the same animation while
  it listens; an ended turn is sent at once, and its answer is read aloud
  as it is written, each sentence once it is complete. Once the answer is
  complete and read, the user's next turn starts by itself; pressing the button while the answer is read stops the reading
  and starts the next turn at once. The media buttons of a headset or a
  car, the next-track button among them, MUST act as the large button where
  the device passes them to the client. Sounds MUST say when the user's turn
  starts and ends, that the assistant is still working, that its answer is
  about to be read, and that something failed, so that the user knows where
  the conversation stands without looking; a phone that quiets its speaker
  while it opens the microphone MUST NOT swallow the sound of a turn
  starting. The screen MUST also say, in words, which step the turn is at:
  transcribing, writing the answer, preparing the voice, reading aloud,
  with how long the step has taken, so that a slow step is not taken for a
  stuck one, and while it reads aloud, how long the reading of the whole
  answer still lasts (ADR-0165); and when a step fails, which one and why. The assistant is
  told that its answer will be read aloud, and writes it for listening, no
  shorter and no simpler (ADR-0088).

Clients MUST say when a speech model runs remotely, as they do for models
(MOD-010).

Rationale: journey J9; persona P2 brainstorms while driving.

## UX-006: Sharing into the app

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 1
- **Verification:** integration, e2e

On devices that support it, the installed web app SHOULD accept text, links,
images and files shared from other apps, and offer to start a conversation
with them: a new chat whose message box holds the shared text and link, with
the shared files attached (CNV-017). Clients MUST NOT send anything shared
until the user sends it, and MUST say above the message box that its content
was shared from another app. A share MUST stay on the device until it is
offered, and MUST be offered only to a user signed in within an hour of
sharing. When nothing arrives, clients MUST say so (UX-014) (ADR-0102).

Rationale: journey J5.

## UX-007: Accessibility

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** e2e, review

Clients MUST meet WCAG 2.2 level AA, MUST respect the system text size and
MUST remain usable with text enlarged to 200%.

Rationale: persona P4.

## UX-008: Live context and cost

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** e2e

While a run streams, clients MUST show how much of the model's context window
the conversation uses, and the cost of the run so far on pay-per-token
providers. Clients MUST show the cost of each assistant message beside it,
and keep in view the cost of the open conversation and the user's spend over
the last 24 hours and the last 30 days (MOD-006, MOD-007, ADR-0073).

Rationale: journey J12.

## UX-009: Progress and questions during long tasks

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 1
- **Verification:** e2e

The assistant SHOULD keep a task list for long tasks, one per conversation,
which lasts from one run to the next. During a run, clients SHOULD show the
task list as it updates, and its latest state when the conversation is
opened. Clients MUST let the user fold the task list to its progress and
unfold it again with one press, and MUST NOT show it while no run is going
and no task is left: each one done or given up. Clients MUST show the
questions the assistant asks the user (AGT-015) as choices the user can
answer, in their own words or by skipping the question, also when the
conversation is opened later; several questions are shown one at a time.
The task list and the questions MUST be shown at the end of the thread and
scroll with it, never in place of the message box (UX-053, ADR-0083,
ADR-0160).

Rationale: journey J7.

## UX-010: Rewinding asks first and says the files stay

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** e2e

Before a conversation is rewound (CNV-004), including by editing an earlier
message (CNV-016), clients MUST ask the user to confirm, say how many
messages will be deleted, and tell them that files in their workspace are
not changed by rewinding.

Rationale: journey J2.

## UX-011: Light and dark themes

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** e2e

Clients MUST offer a light and a dark theme, follow the device's setting by
default, and let the user choose one instead. Both themes MUST meet the
contrast that UX-007 requires.

## UX-012: The sprite greets the user

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 1
- **Verification:** e2e

When the user starts a new conversation, clients SHOULD show the sprite
greeting them with a quote chosen at random from a list of famous quotes in
the public domain, with its author and work, translated with the rest of the
interface (ADR-0111).

## UX-013: The sprite shows what a run is doing

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 1
- **Verification:** e2e, review

While a run is in progress, clients SHOULD show the sprite acting out what
the assistant is doing: thinking, searching the web, reading, writing files,
running commands or answering, and in hands-free mode listening to the
user (UX-005); when the run ends, it stands still. The sprite
MUST be decorative: the same activity MUST be given as text, and the sprite
MUST NOT move when the device asks for reduced motion (ADR-0111).

## UX-014: Errors say what to do

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** e2e

Clients MUST show errors so that they say what went wrong and how to fix it,
announced to assistive technologies, and SHOULD show the sprite holding a sign
beside them (ADR-0111). An error that ended a run MUST be shown in the
conversation, in place of the run's answer, with the reason the model or its
provider gave (MOD-015), and MUST stay there when the conversation is reloaded
or opened on another device: it is part of the conversation, not a notice to
dismiss. The reason stays too when the run's stored answer keeps it, as a
refusal's does. Other errors are shown in a notice.

Rationale: personas P2 and P4.

## UX-015: Choosing the model

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** e2e

Clients MUST let the user choose the model of a conversation (MOD-012), and
tenant admins the default model, among every model of their tenant's
connections, and search them, with the same picker. For each
model they MUST show its connection, its name in full, wrapped and never
cut short, since a model's version usually ends it, whether it runs locally or
remotely (MOD-010), its price when it is paid per token, and whether it can
only chat, without tools (MOD-014).

Clients MUST show the settings of the tenant, such as its default model
and its connections, only to tenant admins, set apart from the user's own
settings, and MUST say that they apply to everyone, without a name for the
tenant (ADR-0158). They MUST call a tenant admin an admin, and say where
a model runs or what data leaves in terms of the server and the local
network, never a household or a home. Where a user's own setting overrides one of the
tenant's, as a user's default model does, clients MUST say so and show
the tenant's value that applies when the user sets none.

## UX-016: Testing a connection in the settings

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** e2e

When a tenant admin adds or changes a connection, clients MUST show the
result of its test (MOD-013) step by step, with the reason for a failure and
how to fix it, and MUST show the technical details on request. Clients MUST
ask only for what the kind of connection needs: for OpenRouter, the API key.

## UX-017: One design language

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 2
- **Verification:** review

Clients SHOULD follow the design language of ADR-0111: its design tokens,
shared components, screens, typefaces, icons and sprite, as the reference
prototype shows them. Two controls that do the same job SHOULD look and
behave the same on every screen.

Rationale: the first design language (ADR-0070) named colors only, and the
screens drifted apart; UX-037 checks what a test can check, and a reviewer
the rest.

## UX-018: Typing starts where the user expects

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 1
- **Verification:** e2e

On devices with a keyboard, clients SHOULD put the focus in the field where
the user starts typing: the username on the sign-in screen, and the message
box when a new chat opens. On touch screens they SHOULD NOT, since focusing a
field opens the on-screen keyboard over the screen. After a message is sent
from the message box, clients SHOULD keep the focus in the message box, on
touch screens too, where the on-screen keyboard is already open: when the
first message of a new chat opens its conversation, the focus moves to that
conversation's message box.

## UX-019: The workspace panel

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** e2e

Clients MUST let the user browse a conversation's workspace as a tree,
beside the conversation or, on a phone, as a full-screen sheet, with each
entry's size and when it changed, and the workspace's size against its quota
(SBX-019). The user MUST be able to preview, download, upload into a folder,
create a folder, rename and move, and delete files and folders, and reset the
whole workspace; deleting and resetting MUST ask first. A folder MUST download
as a `.zip`. The panel MUST show the workspace as it is after each answer
(ADR-0079).

## UX-020: Workspace files never run in the app

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** security, e2e

A workspace file MUST NOT be served or shown as a page or a script of the
app's origin. The API MUST serve a file for download as an attachment, and
for preview only as one of a fixed list of types, with
`X-Content-Type-Options: nosniff` and a Content Security Policy that lets a
file opened by itself run nothing in the app's origin; clients MUST show HTML
as its source, or run it as a web page in an opaque origin without network
(ART-003), and SVG as an image (ADR-0079, ADR-0086, T-22).

## UX-021: Side panels the user can resize

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 1
- **Verification:** e2e

On screens wide enough to show them beside the conversation, clients SHOULD
let the user resize the conversation list and the workspace panel by
dragging their edge, and also with the keyboard, between a minimum and a
maximum width that keep the conversation readable. Each width SHOULD be kept
on the device, and SHOULD return to its default when the user double-clicks
the edge (UX-007, UX-019).

Rationale: long file names, wide pages and diagrams need a wider panel; a
long answer needs a narrower one.

## UX-022: Approval prompts

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** e2e

Clients MUST show a pending approval request (AGT-007) at the end of the
thread, as they show questions (UX-009), also when the conversation is
opened later, with the time left before it is denied. The prompt MUST show
first what the call does in plain words; for a call to a device, the device
by its name, and for a tool of a remote MCP server, where the call goes,
standing out (UX-029); for a command, the command in full, and for
another tool its main argument, in a monospaced font and wrapped, so that
it needs no scrolling sideways nor inside the prompt; and why it needs
approval in one line. When the reason is untrusted content, it MUST say
that what the assistant read could be trying to steer it. The tool's name,
its arguments in full, the data it sends and where MUST be one press away,
folded when the prompt appears (ADR-0160). The prompt MUST offer exactly the answers the request offers
(ADR-0090), with Deny first and never preselected, and approvals and
questions pending together MUST be answered together. A request for internet
access (AGT-034) MUST be shown once for all the calls that wait for it: it
MUST ask whether the assistant may access the internet, say in plain words
what that lets it do and that what the conversation holds could be sent out,
say when what the assistant already read could be trying to steer it, and
list the web calls that wait, with their arguments (ADR-0113).

Rationale: journey J7; approval fatigue is a residual risk of the threat
model, so a prompt must be rare and say what is at stake.

## UX-023: Seeing and governing what tools do

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** e2e

Clients MUST show, on each tool call in a conversation, whether it needed
approval and how it was answered (AGT-008). They MUST show a conversation's
allowances (AGT-006) with its settings, each one withdrawable. They MUST
offer an Activity page among the user's settings, listing the user's audit
events, newest first, filterable by conversation and by tool, each linking
to its conversation while it exists and flagging calls that may have run
twice. Among the tenant's settings (UX-015), clients MUST let tenant
admins set each user's tool permissions (AGT-002), per tool and per
capability class, showing what applies to each tool and why.

Rationale: journey J7; persona P1 checks what the assistant did, and the
tenant admin decides what each member's assistant may do.

## UX-024: Local models only

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** e2e

Clients MUST let each user choose, among their own settings, to use only
local models (MOD-003), and say when the tenant or a tenant admin has
already chosen it for them. Among the tenant's settings (UX-015), they
MUST let tenant admins choose it for the tenant and for each user.

When the data egress policy that applies to the user refuses remote models,
the model picker (UX-015) MUST show remote models as unavailable, saying
why; a conversation whose model is refused MUST say so before the user
sends a message, and a run refused with `model.egress_refused` MUST say why
and let the user choose a local model. Spoken turns and reading aloud MUST
be shown as unavailable, saying why, when the policy refuses the tenant's
speech models (ADR-0091).

Rationale: journey J14; the tenant decides what may leave the local network, and
each member sees what that means for them.

## UX-025: Changing a connection in the settings

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** e2e

Among the tenant's settings (UX-015), clients MUST let tenant admins
change a connection as the API allows (MOD-008): its name, and for a
connection to the tenant's own server its address, where it runs and its
context window, which they MUST also let admins set when they add one. A new
API key replaces the old one, which clients MUST NOT show; leaving the key
empty keeps it, and admins MUST be able to remove the key of a connection to
their own server. When an admin changes the address of a connection that has
a key, clients MUST ask for the key again unless the admin removes it, and
MUST say why (ADR-0117). A change that fails its test is not saved, and clients MUST
show its test as when adding a connection (UX-016).

Rationale: an admin who raises the window of their own server, or moves it
to another address, should not have to remove the connection and lose the
conversations' choice of its models.

## UX-026: Passkeys in the app

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** e2e

Among the user's own settings, clients MUST list the user's passkeys
(AUTH-010), each with its name, when it was created and when it was last
used, and MUST let the user add one, asking for their password and a name,
and remove one, asking for their password. When the instance cannot use
passkeys (ADR-0094), clients MUST say so and that the instance admin can
enable them. At sign-in, after the password of a user who has passkeys,
clients MUST ask for a passkey, and MUST let the user ask for it again or
go back to the password when the device's prompt is cancelled or fails.
Among the tenant's settings (UX-015), clients MUST show tenant admins
how many passkeys each user has, and let them remove them all, after
confirming that the user will then sign in with their password alone.

Rationale: a second factor that is hard to add, or that locks
someone out, would be turned off.

## UX-027: Memory in the app

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** e2e

Among the user's own settings, clients MUST offer a Memory page with the
switch that turns memory on and off (MEM-006), the user's memory items
newest first, and how much of the limit they use (MEM-007). Each item MUST
show its text, when it was last written, and where it came from: the user,
or the conversation it was written in, linked while it exists (MEM-005).
Untrusted items (MEM-008) MUST be marked, with the explanation that they
were written after the assistant read content that was not the user's, and
saving one MUST be offered as the way to confirm it. The page MUST let the
user add an item, edit one, delete one, and delete all after asking. In a
conversation, a call to a memory tool MUST show what was remembered,
changed or forgotten, and lead to the Memory page (ADR-0095).

Rationale: journey J11.

## UX-028: Skills in the app

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** e2e

Among the user's own settings, clients MUST offer a Skills page listing the
built-in skills and the user's, each with its name, description and a
switch, and the user's with where they came from (AGT-025). Untrusted skills
MUST be marked, with the explanation that someone other than the user wrote
them; marking one trusted MUST first show its files. The page MUST let the
user create a skill, edit its `SKILL.md` and text files, upload an archive,
import from a URL choosing among the skills found, download a skill, and
delete one after asking. Conversation settings MUST list the skills that are
on, each with a switch, and show a skill off in the conversation as off. In
a conversation, loading a skill MUST show which skill the assistant uses,
and a call to `save_skill` MUST show the skill saved and lead to the Skills
page (ADR-0096).

Rationale: journey J13.

## UX-029: Remote MCP servers in the app

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** e2e

Among their settings, clients MUST let a user add a remote MCP server, with
its name, address and prefix, proposing the prefix from the name, and an
OAuth client when the service needs one, and change, refresh and remove
their servers, showing why a connection failed. Adding a server MUST be one
path: once it is added, clients MUST ask for the user's token, with advice
to give it the least rights it needs, or sign them in, when the server needs
a credential, and then show its tools for review, each with its name, title,
description, input schema and annotations, every usable tool chosen to be
accepted, so that the user accepts them, or fewer, before leaving it
(AGT-028). The same review MUST show the event types of a server that
offers the MCP Events extension, each with its name, description, the
schema of a subscription's arguments and the schema of its events' data,
and accept them as tools are accepted, so that a task's trigger can use
them (TSK-008, UX-031). A tool or event type that changed since it was
accepted MUST be shown as changed, with what changed, and a server with
tools or event types changed or gone MUST be marked as needing review among
the user's settings and in the tool switches. The user's tool switches, in a conversation and in their
defaults, MUST show each server as a group with one switch and its accepted
tools. For a server that needs a credential, clients MUST show whether the
user's account is connected, and let them enter a token again, sign in
again and remove their credential (AGT-030, AGT-031). Among the tenant's
settings, clients MUST let a tenant admin decide whether its users may use
remote MCP servers (AGT-029), and let the instance admin keep its internal
origins (AGT-041); while servers are not allowed, or a tool permission takes
them away from the user, clients MUST say so where the user's servers are
listed, and offer no adding. In a conversation, a call to a server's tool
MUST show the server's name, and its approval request the arguments and the
server's host (AGT-018, ADR-0099, ADR-0100, ADR-0157).

Rationale: journey J13; a server is ready to use when the person who added
it leaves its dialog.

## UX-030: The thread follows the answer only from its end

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 1
- **Verification:** e2e

While an answer streams, clients SHOULD keep the end of the conversation in
view only while the user is at its end. When the user scrolls up, new text
MUST NOT move the conversation; clients SHOULD instead show at its end a
sign that new text has arrived, which takes the user back to the end when
chosen. Back at the end, the conversation follows the answer again.

Rationale: a user who scrolls up to read the start of a long answer loses
their place if every new piece of text pulls them back down.

## UX-031: Tasks in the app

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 2
- **Verification:** e2e

Clients MUST let a user create, change, pause, resume, fire at once
(TSK-011) and delete their tasks among their settings, with the task's
instructions, settings, time zone, triggers and grants. For a schedule they MUST say in words when it fires,
from its start and recurrence, and show the next firing, or that it ended
(ADR-0109); for a webhook trigger, show its address once and let
the user replace it; for an event trigger, offer the accepted event types of
the user's servers and a form for the subscription's arguments
from its schema. Grants MUST be chosen from the tools the task may be given,
with the arguments of a fixed grant in full, and a task that TSK-005 refuses
MUST be shown with the reason and which grants to remove. A task's page MUST
list the conversations it started, newest first, with their outcome, and the
latest skipped firings (TSK-009). In the conversation list, a conversation a
task started MUST show the task's name, and in the conversation, the calls
denied as `not_granted` MUST be shown as such (TSK-002, TSK-004).

Rationale: journey J15.

## UX-032: The app follows what changes

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 2
- **Verification:** e2e

While open, clients SHOULD follow the stream of API-008 and show what it
announces without the user reloading: a conversation a task started SHOULD
appear in the conversation list within seconds, marked as running until its
first run ends, and a task's page SHOULD show its new conversations and
their outcome as they change. After the stream is lost, clients MUST reload
what they show when it returns (ADR-0108).

Rationale: journey J15.

## UX-033: Notifications that are off say so

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 2
- **Verification:** e2e

While notifications are available on the instance (UX-004) and off on the
device, clients SHOULD show a lasting sign of it in their main view, which
turns them on from a button, says how to allow them when the browser blocks
them, and which the user MAY dismiss on that device; a dismissed sign MUST
NOT come back on that device until the user turns notifications on and off
again (ADR-0101).

Rationale: journeys J8 and J15: a task's answer waits for a user who
learns of it.

## UX-034: Escape stops the answer

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 2
- **Verification:** e2e

While a run of the open conversation is in progress, pressing Escape SHOULD
stop it, as the stop button does (CNV-003), unless a dialog or a menu is open,
which Escape closes instead.

Rationale: journey J2; the keyboard reaches the stop button only by moving
focus to it.

## UX-035: The end of an answer leaves the thread where it is

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 2
- **Verification:** e2e

When a run ends, clients SHOULD NOT scroll the conversation: what the user is
reading stays in place, also when the conversation's history is reloaded
after the run (UX-030).

Rationale: the thread jumps to its end when an answer finishes, away from
the part of the answer the user was reading.

## UX-036: Pasting an image attaches it, with a preview

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 2
- **Verification:** e2e

Pasting an image, or files, into the message field SHOULD attach them as
picking them does (CNV-017), instead of inserting text. Attached images
SHOULD show as small previews in the composer before sending and in the
message once sent, each removable before sending (ADR-0110).

Rationale: journey J5; a screenshot is pasted far more often than saved and
picked.

## UX-037: Screens are built from the shared components

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 2
- **Verification:** design

The web client MUST take every color, size of text, spacing step, radius,
control height, shadow and duration from the design tokens of ADR-0111, and
MUST build its buttons, fields, selects, switches, dialogs, menus and the
other controls ADR-0111 lists only from the shared components. Outside the
shared components its code MUST NOT style a native control, use a value that
is not a design token, write a color, or show a control with the browser's
own look.

Rationale: most of the client is written by coding agents, which copy the
nearest styles and change them; a rule that only a reviewer checks did not
hold (UX-017).

## UX-038: Nothing is blank

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 2
- **Verification:** e2e

A list with nothing in it SHOULD say what it is for and, where the user may
add an entry, offer the action that adds the first one. While content loads
or an action of the user is in progress, clients SHOULD show that it is, and
SHOULD NOT let the action be started twice (ADR-0111).

Rationale: persona P4; an empty page reads as a broken one.

## UX-039: The top bar and the way back

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 2
- **Verification:** e2e

A conversation SHOULD have a bar at its top (ADR-0111) that holds its
title, its model picker (UX-015), its cost and its context (UX-008), its
files and its settings, on every size of screen; the model of a new chat SHOULD be chosen
beside the greeting (UX-012), and the temporary chat (CNV-011) SHOULD sit
at the right end of the bar. The message box SHOULD NOT hold the model
picker.

On a phone the conversation list SHOULD take the whole screen, and every
page SHOULD have a bar at its top, the only one there: it SHOULD hold the
button that opens the conversation list, or Back where the page has a
parent, and the name of the page that is open. In the settings, Back SHOULD
lead from a section to the list of sections, and from that list to the
conversation list. The device's own Back SHOULD lead to the same place as
the bar's, and SHOULD close the conversation list when it is open. A
settings section the user opens SHOULD show from its top, wherever the
section open before it was scrolled to. A
conversation's bar SHOULD keep the model's name and the cost readable: on a
phone it MAY take a second line for them, where the cost is an amount alone,
and where the model's name and the cost and context do not fit on that line
side by side, the cost and context SHOULD go under the name rather than
squeeze it onto several lines.
In the settings, what a row or a group shows beside its name, such as a
connection's state and its count of models, or a button, SHOULD go under
the name on a phone rather than squeeze the name and its description, such
as an address, into a narrow column.

Rationale: the model belongs to the conversation rather than to the next
message; on a phone, a list that covers half the screen cuts the titles
short, and a Back that leaves the settings at once, under a bar that does
not say where the user is, gets the user lost.

## UX-040: A new version of the app takes over

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 2
- **Verification:** e2e, integration

After a new version of the web client is deployed, an installed app SHOULD
run it without the user clearing any cache (ADR-0112): the app SHOULD look
for a new version when it comes back into view and at least every hour while
it stays open. When it finds one, it SHOULD load the new version as soon as
that loses nothing the user typed, and until then SHOULD say that a new
version is ready, with an action that loads it. The server SHOULD let
browsers keep for long only the files whose names carry a hash of their
content.

Rationale: an installed app on a phone is resumed rather than loaded, and
kept showing old screens for days after each deployment.

## UX-041: Approval requests in hands-free mode

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 2
- **Verification:** e2e

When a run ends with an approval request in hands-free mode (UX-005), clients
MUST play a sound that belongs to requests alone, say the request aloud, and
show it in the lower half of the screen in place of the large button, with
one large button for each answer the request offers (UX-022), Deny first,
none preselected and none reachable by a stray touch meant for another. What
is said aloud MUST be a sentence of the client, translated like its other
strings (I18N-001) and chosen by the request's reason: for internet access
(AGT-034), that the assistant asks to access the internet; for any other
request, that a request waits on the screen, with the tool's label. Text
written by the model MUST NOT be spoken as part of a request. A request MUST
be answered only by its buttons: never by voice, and never by the media
buttons of a headset or a car, which MUST say the request again instead.
While a request is pending the microphone MUST stay closed and the user's
turn MUST NOT start. Once the request is answered, the turn MUST go on as
any other, with its sounds, and its answer MUST be read aloud (ADR-0113).

Rationale: journey J9; a request that nobody hears stops the conversation
of someone who is driving, and a request answered by a sound the microphone
caught would be no approval at all.

## UX-042: A switch for internet access

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 2
- **Verification:** e2e

A conversation's top bar (UX-039) MUST hold a switch for internet access
(AGT-034) on every size of screen, and the new-chat screen MUST hold one
whose position the conversation gets when it is created. The switch MUST be
on while the conversation has internet access, for the conversation or for
the turn that is going on, and off otherwise: answering a request for the
turn MUST turn it on until the turn ends. Turning it on MUST give the
conversation internet access, and MUST answer a request for internet access
that waits as "Allow in this chat" does; turning it off MUST withdraw it,
for the conversation and for the turn. Its label MUST say what internet
access lets the assistant do. A user whose permissions deny internet access
MUST NOT see it. No setting MAY turn it on for new conversations (ADR-0115).

Rationale: whether the assistant can reach the internet is worth seeing at
a glance, and giving it before the work starts saves a request, in
hands-free mode above all.

## UX-043: A run's steps in compact lines

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 3
- **Verification:** e2e, integration, review, unit

Clients MUST show an answer's consecutive tool calls and pieces of reasoning
as one block of steps, a line each, without space between them. A step's
line MUST show its label in full, never cut, and in the room left a preview
of the argument that tells the call apart; a script MUST NOT be shown there.
The line of a call to a device MUST name the device by its name, never by
its ID. How a call needing approval was decided MUST be an icon on its line, with its
words as its accessible name. An opened step MUST show its tool's own name,
untranslated, its arguments, its result and, when known, how long it took.
The history MUST give, for each tool result, how long its call took, as the
worker measured it (API-003). Once an answer has ended, a block of more than
three steps MUST show as one line that says how many steps it holds and what
they were, and opens to them; while the run works, a block MUST show its
last three steps and a line for the earlier ones. The browser's tools and
its loading MUST be labelled as the browser's, never as a web search or a
skill (ADR-0140).

Rationale: a run of many steps was a column of cards to scroll past before
the answer, with labels cut by their arguments and no word of what ran.

## UX-044: Members in the settings

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 3
- **Verification:** e2e

Among the tenant's settings (UX-015), clients MUST let tenant admins add
a member with a username, a name, an initial password and a role (AUTH-002,
AUTH-012), and, for each other member, change their role, disable and
re-enable their account (AUTH-008), give them a new initial password
(AUTH-013), and delete their account once it is disabled (AUTH-014). Before
deleting, clients MUST ask for a confirmation that names the member and
says that everything of theirs is deleted for good. Clients MUST NOT offer
for the admin's own account, or for an instance admin's to a tenant admin
who is not one, what the API refuses, and MUST say that an account must be
disabled before it can be deleted (ADR-0144).

Rationale: the API could manage accounts, but the web app only removed
passkeys, so an admin needed a terminal to add a member.

## UX-045: Budgets and usage in the app

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 3
- **Verification:** e2e, unit

Among the tenant's settings, clients MUST let tenant admins set, change
and remove each member's cost and token limits (MOD-004), and MUST show
them each member's usage (MOD-021): their totals since their account was
created, per month, per day over the last 30 days and per model, and, for
each limit, its share used in the current period and when the period
ends. A chart of the last 30 days MUST show every day, with usage or not,
and say under it the dates of its first and its last day. Among their own settings, clients MUST show each user the same of
their own. Where the user writes a message, clients MUST warn them once a
limit's current period is 80% used or more, saying when it ends; a run or
speech refused, or a run failed, with `budget.exhausted` MUST say that the
budget a tenant admin set is used up, and until when (ADR-0145).

Rationale: a limit that is reached without warning stops a member in the
middle of their work, with no word of why.

## UX-046: Devices in the app

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 3
- **Verification:** e2e

Among their own settings, clients SHOULD show each user their connected
devices (DEV-008): each with its name, which they can change, whether it is
online, when it was last seen, its latest status (DEV-006) and its
connections of the last 30 days (DEV-002), and SHOULD mark the device they
are using. An approval of a device call SHOULD name the device and say what
the call takes from it. A call that waits for a device SHOULD say which
device it waits for, and offer to give up on it. On the device a call
names, approving a call to take a photo or pick a file SHOULD open the camera
or the file picker with the same press; a call approved elsewhere SHOULD be
shown on the device the next time it is open, with a button to take the
photo or pick the file and one to decline (ADR-0147).

Rationale: a call that waits for a phone left in a drawer must say so, or
the conversation looks stuck.

## UX-047: Pairing and revoking devices in the app

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 3
- **Verification:** e2e

Among their devices (UX-046), clients SHOULD let each user pair a device
service: they type the code the device shows, see the name and operating
system the device gave, the address its request came from and when it was
made, with a warning to confirm only a code their own machine shows, name
the device and confirm it (DEV-001). Clients SHOULD let them revoke any of
their devices, asking first, and SHOULD say, for a device the instance
refused for its protocol version, whether the device or the instance needs
an update (DEV-014). A paired device SHOULD show which account it runs as
and whether it has `sudo` (DEV-007) (ADR-0148).

## UX-048: The version and its updates in the app

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 3
- **Verification:** e2e

Clients SHOULD show an instance administrator, among the settings, the
version the instance runs, where its releases and their changelog are, and
the commands that update an installation, and SHOULD say that Sibillo
never checks for new versions itself, so that it sends nothing out, and
that checking is up to them (OBS-002, ADR-0149).

Rationale: an instance that never calls home cannot warn of a security
release; its administrator must know to look.

## UX-049: A device's events in the app

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 3
- **Verification:** e2e

Among a paired device's details (UX-046), clients SHOULD list the events it
delivered (DEV-016), newest first, each with its description, when it was
emitted, the account that emitted it and what it did, with its data on
demand, and SHOULD say how many events the device dropped when its queue was
full (DEV-010). Among a task's triggers (UX-031), clients SHOULD offer the
events of each of the user's paired devices (DEV-015) (ADR-0150).

## UX-050: The identity provider in the app

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 4
- **Verification:** e2e

When the instance has an identity provider (AUTH-003), clients MUST offer,
on the sign-in page, to sign in through it, by its name, beside the
password, and MUST say, when a sign-in through it fails, why: an identity
linked to no account, with how to sign in with the password and link it;
the provider refused or failed; or a sign-in that expired. Among the user's
own settings, clients MUST show whether an identity is linked, with its
label and whether it still signs in, and MUST let the user link one or
remove it, asking for their
password (AUTH-015), and after linking MUST bring the user back to those
settings. Without an identity provider, clients MUST show neither
(ADR-0152).

Rationale: a sign-in that fails without a reason, on a page the user did
not choose, reads as a broken instance.

## UX-051: Choosing a provider in the app

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 4
- **Verification:** e2e

When a tenant admin adds a connection, clients MUST first show the
providers of the list (MOD-022) in two groups, remote providers and servers
on the local network, each with its name and mark, and offer any other
OpenAI-compatible server last. For the provider chosen, clients MUST show
the steps it needs, in a few lines: for a remote provider, where to create
an API key, with a link; for a local server, how to start it so that the
server running Sibillo can reach it, with its usual port and the options it
needs to call tools or serve several people. Clients MUST ask only for what
that provider needs (UX-016), suggest the usual address of a local server,
and when its test fails on a loopback address, say to use the host's
address on the network instead (MOD-025, ADR-0159).

Rationale: journey J16; an admin who follows the steps should have a
working connection on the first try.

## UX-052: A connection's status in the app

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 4
- **Verification:** e2e

Among the tenant's settings, clients MUST show the status of each
connection (MOD-024) beside its name, in words as well as a sign: working,
failing with since when, or untested. For a failing connection they MUST
show the reason and how to fix it, and MUST let the admin test it again
from there, showing the test step by step (UX-016). A test's result MUST say
which model answered and whether it called the tool (MOD-025, ADR-0159).

Rationale: an admin should see that a connection works, or why it does not,
without reading the logs or waiting for a failed run.

## UX-053: The message box is always there

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 4
- **Verification:** e2e

In a conversation, clients MUST keep the message box below the thread at
all times: while a run is going, and while a question, an approval request,
a request for internet access or a call waiting for its device is pending.
Everything else MUST be part of the thread and scroll with it: the
messages, the steps, the task list and the pending requests with the
controls that answer them, so that the user can scroll back past them to
read what came before. When a request appears while the user is at the end
of the thread, clients SHOULD keep the end in view, as for an answer
(UX-030). A message sent while requests are pending MUST answer them as
CNV-021 says, and clients MUST say so beside the message box while they are
pending. On a wide screen, the conversation's column and its message box
SHOULD widen with the window, from 720 up to 1000 pixels. Hands-free mode
keeps its own screen (UX-041) (ADR-0160).

Rationale: on a phone, a task list and a request that did not scroll filled
the screen, and the assistant's earlier answer could hardly be read; while
a request was pending, the user could not ask why it was made.

## UX-054: Messages wait while the assistant works

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 4
- **Verification:** e2e

While a run of the conversation goes on, clients MUST let the user send a
message, with its attachments, which waits in a queue shown above the
message box, in the order the messages were written; each queued message
MUST offer to remove it and to send it now, and the run MUST stay one press
from being stopped. When the run completes, clients MUST send the queued
messages at once as one message, their texts in order separated by a blank
line, with their attachments. When the run is stopped, fails or ends with a
pending request, clients MUST leave the queue as it is. "Send now" MUST stop
the run (CNV-003) and, once it has stopped, send the queued messages as one.
The queue MUST be kept for each conversation on the device, also when the
app is reloaded, until its messages are sent or removed (ADR-0161).

Rationale: a user who thinks of something while the assistant works had to
keep it in mind until the answer ended, or stop the answer to say it.
