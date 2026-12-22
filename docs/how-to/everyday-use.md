# Using Sibillo

What the assistant can do, and how each person keeps control of it.

## Internet access

A chat has no internet access until you give it (AGT-034, ADR-0113,
ADR-0115): its sandbox has no network at all, and the assistant can neither
search the web nor read pages. The **Internet access** switch in the chat's
top bar shows whether it has it, and turns it on or off at any time, also
while the assistant works; on the new-chat screen it gives it to the chat
from its first message. Nothing turns it on for new chats. Commands need no approval: without network they cannot
send anything out, and the tools of the sandbox need none. When the work
needs the internet, the assistant asks once, for all it is about to do:
**Deny**, **Allow for this turn** or **Allow in this chat**. The request
says what the assistant could then do, that what the chat holds could be
sent out, and whether the chat holds content from elsewhere that could be
steering it. Allowed for the turn, the switch stays on until the turn ends;
turning the switch on answers the request as **Allow in this chat**. A
denial holds for the rest of the turn. Turning the switch off, or
withdrawing internet access in **Chat settings**, takes the sandbox's
network at once. A fork starts without it, and no setting gives it
to new chats. In hands-free mode, the request plays a sound of its own, is
said aloud, and is answered only by its large buttons, never by voice.

## Approvals

Calls to your devices and to MCP servers, and calls of tools set to
**Ask**, wait for your approval. The request shows first what the call does,
the device by its name and the command in full; **Details** shows the tool's
own name, what it sends, where, and its arguments. You can always write a
message instead: sending it denies the requests that wait.

An admin may let a reviewing model approve the calls that only read, such as
reading a server's uptime or a log (AGT-042, ADR-0164): in **Settings**,
**Everyone**, then **Tool permissions**, choose **Auto-approve read-only
calls** and, if you like, a **Reviewing model**; a local one keeps the calls
on your network. The others still wait for you, with what the model thought
of them and a warning for any that could cause harm. Internet access,
proposed tasks, a phone's location, photos and files, and calls that cannot
be undone always wait. A model can be misled by what it reviews, or be
wrong, and what it allows runs without anyone looking: choose it for
devices and services where a read does no harm.

## Sandboxes and workspaces

Every conversation has a sandbox of its own, which no other conversation
sees (ADR-0078). It keeps one folder, `/workspace`, for what the user wants
to keep from that conversation: scripts, results and notes the assistant
made. Everything else, including software installed into it and programs it
started, is discarded when the answer ends, and the next answer gets a new
sandbox (ADR-0076). Deleting a conversation deletes its workspace; a fork
starts with a copy. Each workspace has a quota, 2 GiB by default
(`SIBILLO_SANDBOX_WORKSPACE_QUOTA_MB`); the assistant is told when it nears it.

No sandbox can fill the server's disk (SBX-016, ADR-0098). Each workspace is
a disk of its own, the quota plus 10% and 32 MiB, and a write beyond it fails
inside the sandbox; everything outside the workspace is limited to 4 GiB
(`SIBILLO_SANDBOX_DISK_MB`), for the length of an answer. Disks are sparse
files under Docker's volumes: they take the space their files use, not their
size, so you can promise more than the server holds; size the quota
with the number of conversations in mind. Raising the quota grows existing
disks; lowering it applies to new conversations only. Workspaces from before
these limits are converted the first time they are used, keeping their files.

Sandboxes resolve names only through the instance's resolver, Quad9 by
default (`SIBILLO_SANDBOX_RESOLVER`, which must be a public address): the
network guard blocks DNS to any other server (SBX-007).

**Files** opens a conversation's workspace beside it, or full screen on a
phone: browse it as a tree, preview text, images, PDF, audio and video,
download a file or a folder as a `.zip`, upload, rename, move and delete
(ADR-0079). Files attached to a message upload at once into
`/workspace/uploads/`, and the assistant can offer a file as a card with a
download button. Previews never run a file: an HTML page shows as its
source.

Pasting an image or a file into the message box attaches it, and attached
images show as small previews (UX-036). A model that accepts images sees
the PNG, JPEG, WebP and GIF images attached to a message, up to 5 MiB each,
and can look at any image of the workspace; the model picker marks such
models **Sees images**. A larger image, or one in another format, stays a
file: ask the assistant to shrink or convert it and look at the result.
With any other model the assistant says that it cannot see images.
OpenRouter and Ollama say which of their models accept images; for another
server, an administrator names them in the connection, under **Models that
see images** (MOD-020). A conversation keeps where an image is, never the
image: deleting the file takes it out of what the model is sent from then
on (CNV-020, ADR-0110).

Workspaces from before sandboxes were per conversation are no longer used:
`docker volume ls --filter label=dev.sibillo.sandbox=workspace` lists
them, and those without a third identifier in their name can be removed.

## Memory

The assistant remembers what each person would want it to know in their
other chats, such as the people in their life or how they like answers, and
says so in the chat whenever it remembers, changes or forgets something
(MEM-007, ADR-0095). Everything it remembers is listed in **Settings**, then
**Memory**, where each person edits or deletes any of it, adds their own, or
turns memory off. Temporary chats never use it. Memory is short, at most
10,000 characters a person, and it is given to the model whole in every chat,
so the data egress policy applies to it as to the rest of the chat.

An item the assistant wrote after reading a web page, a command's output or
an attached file is marked untrusted: it could have been planted by what it
read. Until its owner saves it, the assistant treats it with caution, and a
request for internet access says that the chat holds content from elsewhere. Deleting an item deletes it from
the database for good. It stays in three places outside memory: the chat
where the assistant wrote it, until that chat is deleted; backup archives,
until they are rotated; and, for remote models, whatever the provider keeps
of what it was sent.

## Skills

Skills teach the assistant how to do a kind of task, in the open Agent
Skills format: a folder with a `SKILL.md` and any scripts or notes it needs
(AGT-017, ADR-0096). Every chat sees each skill's name and description, and
the assistant reads the rest only when a task calls for it. Sibillo comes
with built-in skills for PDF files, office files, images and media, data and
charts, and for making new skills. In **Settings**, then **Skills**, each
person turns skills on or off, writes their own, uploads a `.zip` or `.skill`
file, imports from a GitHub repository (`owner/repo`, or the address of a
folder of one) or from the address of an archive, and downloads any of
theirs. They can also ask the assistant to turn work it just did into a
skill, which it saves after they approve it. A chat's settings turn off
skills for that chat alone.

A skill's files are in the sandbox, read-only, at `/skills`: the assistant
runs a skill's scripts there, like any command, and cannot change them. A
skill someone else wrote, uploaded, imported, or saved by the assistant after
it read a web page or a command's output, is marked untrusted: while one is
on, every chat that is offered it counts as holding content from elsewhere,
because its description reaches the assistant whether or not it is used. A
request for internet access then says so, until its owner reads its files
and marks it trusted, or turns it off (ADR-0116). Imports are downloaded in a
sandbox of their own, never by the server. Skills are kept in the database,
so backups hold them.

## Web search

The assistant searches the web through SearXNG, a search engine that runs
on your server as the `search` service and asks public search engines on
the assistant's behalf: they see your server's address and the query, never
who asked (ADR-0075). It keeps no logs. The engines it uses are set in
`search/settings.yml`, in the installation's directory: SearXNG's defaults, plus Google. Edit the file
and run `docker compose restart search` to change them. Pages the assistant
reads are fetched from the conversation's sandbox.

## Your other chats

The assistant can search your earlier chats and read one, to pick up where
you left off or say how a task went (AGT-032, AGT-033). It never sees
temporary chats, what you rewound, or anyone else's. If a chat it reads
holds content from elsewhere, such as web pages, the current chat counts as
holding it too, and a request for internet access says so.
Switch **Your other chats** off among the tools to keep each chat apart.

## Delegated work

The assistant can hand a self-contained piece of work to another run of
itself, with a fresh context: it writes a brief, the delegated run works on
it in the same sandbox, and its report comes back as the result of the call
(AGT-035 to AGT-038, ADR-0136). Several delegations of one answer run at the
same time, up to four at once and ten per answer, which suits independent
parts of a job, long work whose details the chat doesn't need, or a second
opinion formed from the brief alone. A delegated run sees nothing of the
chat but its brief, can't ask you anything, and is denied, without asking,
every call that would need your approval, such as internet access the chat
doesn't have; its report says what it needed. Whatever it read counts as
read in the chat, as if the assistant had read it itself. Stopping the
answer stops its delegated runs, and their cost counts toward the answer's.
Switch **Delegated work** off among the tools to keep every answer in one
run.

## Notifications

Each person can be told on their phone or computer when an answer is ready,
or when the assistant waits for their approval or an answer, while they are
away from the chat (UX-004, ADR-0101). Notifications need the same
`SIBILLO_PUBLIC_ORIGIN` as passkeys, and an HTTPS address, which browsers
require; nothing else to configure. Each person turns them on in
**Settings**, then **Notifications**, once on each device. On an iPhone or
iPad, add Sibillo to the Home Screen first and open it from there.

A notification says only what happened, never what the chat says. It
travels through the browser maker's push service (Google, Mozilla, Apple or
Microsoft), which learns that your server notified a device and when, but
nothing of the conversation. No notification comes for a chat that is open
on one of the person's devices.

While they are off on a device, the app says so in its menu, with a button
that turns them on; **Hide** hides that sign on that device.

## Sharing into Sibillo

On Android, Sibillo installed on the home screen appears in the share sheet
of other apps (UX-006, ADR-0102). Sharing a page, a photo or a file to it
opens a new chat with the text and link in the message box and the files
attached; nothing is sent until you send it. What was shared stays on the
phone until then, and is offered only if you sign in within an hour. iPhones,
iPads and most computers do not let web apps join the share sheet: there,
attach files in the chat as usual.

## The assistant's language

The assistant answers in the language you write in. In Settings, Assistant,
each person can choose a preferred language (I18N-003, ADR-0103): the
assistant then uses it for messages without a language of their own, such as
a shared link, a pasted equation or a file sent without a word, while a
message in another language, or a request for one, still gets its answer in
that language. The interface follows the same preference, or the browser's
language when there is none: it comes in every language of that list, with
English and Italian reviewed by a person and the others translated by a model
(I18N-002, I18N-004, ADR-0135). Arabic, Hebrew, Persian and Urdu read from
right to left.
