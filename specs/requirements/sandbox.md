# SBX — Sandbox and network isolation

Where and how user and agent code runs. Background: ADR-0010, threat model
T-03 to T-07.

## SBX-001: One sandbox per conversation

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** integration

Each conversation MUST have its own sandbox and workspace. A sandbox MUST NOT
be shared between users or between conversations, and code run for a
conversation MUST run only in that conversation's sandbox (ADR-0078).

## SBX-002: Strong isolation runtime

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** integration

Sandboxes MUST run under the gVisor isolation runtime (`runsc`), which is
stronger than a plain container and does not require hardware virtualization
(ADR-0023). gVisor MUST come with the sandbox engine (SBX-025), not be
installed on the host (ADR-0114).

## SBX-003: Fail closed without isolation

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** integration

If the configured isolation runtime is unavailable, the system MUST refuse to
start sandboxes and MUST report the reason to the instance admin. It MUST NOT
fall back to a weaker runtime. At startup, the sandbox driver MUST verify the
isolation runtime with a canary sandbox, checking that it runs under the
configured runtime and that a blocked address is unreachable, before
accepting any request.

## SBX-004: Internet access

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** integration

A sandbox whose conversation has internet access (AGT-034) MUST be able to
reach public internet addresses, so that the agent can browse, download and
install software. Without internet access it has no network (SBX-024,
ADR-0113).

## SBX-005: No access to local networks

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** security

A sandbox MUST NOT be able to open connections to: `0.0.0.0/8`, `10.0.0.0/8`,
`100.64.0.0/10`, `127.0.0.0/8`, `169.254.0.0/16`, `172.16.0.0/12`,
`192.168.0.0/16`, `224.0.0.0/4`, `240.0.0.0/4`, `168.63.129.16/32`,
`192.0.0.0/24`, `192.0.2.0/24`, `198.18.0.0/15`, `198.51.100.0/24`,
`203.0.113.0/24`, `::1/128`, `fc00::/7`, `fe80::/10`, `ff00::/8`,
or any address of the host (ADR-0129). These restrictions MUST be enforced outside the
sandbox's kernel, so that they hold even for code with full control of the
sandbox's network configuration. Security tests MUST verify this from inside a
running sandbox, and from a test container with network administration
privileges attached like a sandbox.

## SBX-006: No sandbox-to-sandbox traffic

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** security

A sandbox MUST NOT be able to reach any other sandbox over the network, nor
write raw packets on its link (ADR-0113, ADR-0129).

## SBX-007: Isolated name resolution

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 1
- **Verification:** security

Sandboxes SHOULD resolve names only through a resolver chosen by the
instance, and SHOULD NOT be able to resolve names of containers or hosts
internal to the instance or the local network. DNS traffic from a
sandbox, on ports 53 and 853, SHOULD reach only the instance's resolver,
blocked outside the sandbox's kernel as SBX-005 is, and the instance's
resolver SHOULD be refused when it is a local address (ADR-0098).

## SBX-008: No secrets in sandboxes

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** security

A sandbox MUST NOT contain credentials of any kind — in environment
variables, files, mounts or images — other than credentials the user has
explicitly placed in their own workspace.

## SBX-009: Container runtime confined to the sandbox driver

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** design

The sandbox driver MUST be the only component with access to the container
runtime, which is the sandbox engine's (SBX-025). The control plane MUST NOT mount the container runtime socket and MUST interact
with sandboxes only through the sandbox driver's authenticated API (ADR-0114).

## SBX-010: Persistent workspace

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

Each sandbox MUST have a persistent workspace, mounted at `/workspace`, that
survives sandbox restarts and re-creation, so that the files the user wants
to keep persist. Nothing else in the sandbox persists (SBX-018, ADR-0076).
Deleting a conversation MUST delete its workspace, and a fork MUST start with
a copy of the original conversation's workspace as it was when the fork was
made (ADR-0078).

## SBX-011: Resource limits

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** integration

Each sandbox MUST be limited in CPU, memory, number of processes and
execution time, with limits configurable by the instance admin. Process limits
MUST count the processes running inside the sandbox. The sandboxes and file
containers that run at once MUST have a ceiling, and the driver MUST bound
in size and time what its own commands in a sandbox return (ADR-0129).

## SBX-012: No privileged sandboxes

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** design

Sandboxes MUST NOT run privileged, share host namespaces or mount host paths
other than their own workspace. Root inside the sandbox is allowed.

## SBX-013: No unfiltered IPv6

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** security

A sandbox MUST NOT have IPv6 connectivity unless restrictions equivalent to
SBX-005 are enforced for IPv6.

## SBX-014: File exchange with the workspace

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration, security

The control plane MUST be able to list, read, write, move and delete files and
folders of a conversation's workspace through the sandbox driver, streamed
and held in memory by neither, so that the assistant can work on files
provided by the user and return the files it produces. A write MUST be
complete or absent, never partial, and MUST be refused when it would exceed
the workspace's quota (SBX-019). The driver MUST refuse paths outside the
workspace, including through links, and MUST NOT follow a link to read or
write. An operation outside an answer MUST NOT leave the sandbox running
(SBX-018, ADR-0079).

## SBX-015: Network restrictions before any code runs

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** integration

A sandbox's network restrictions MUST be applied and verified before any code
runs in the sandbox. If they cannot be applied or verified, the sandbox MUST
NOT start. If they stop being in place while sandboxes are running, the
sandbox driver MUST stop those sandboxes, including any started while they
were missing. While isolation is not verified, the driver MUST verify it again
by itself, so that a failure that passes does not refuse sandboxes until
somebody restarts it (ADR-0169). Stopping, restarting or a failure of the component that
applies them MUST NOT take them away (ADR-0120).

## SBX-016: Workspace disk limit

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration, security

The disk space a sandbox can use, including its workspace, MUST be limited to
a size configurable by the instance admin, on common host filesystems such as
ext4: the workspace to the size of its disk, which holds its quota's worth
of files (SBX-019) and little more, and the rest of the sandbox's disk to a
size of its own. A write beyond either limit MUST fail inside the
sandbox, and leave the host's disk as it was. A sandbox MUST never be able
to read or write the raw blocks of its workspace's disk. Workspaces that
existed before these limits MUST keep their files (ADR-0098).

## SBX-017: Supported gVisor release

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** integration

The sandbox engine's image (SBX-025) MUST include one gVisor release from
gVisor's official repository, pinned and verified by checksum when the image
is built. The sandbox driver MUST refuse to start sandboxes when the gVisor
release it finds is older than the minimum release documented by the
project, and MUST tell the instance admin so (ADR-0114).

## SBX-018: Ephemeral sandboxes

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration, security

When a sandbox stops, for inactivity or on request, its container MUST be
removed, so that the next command runs in a new one from the sandbox image:
processes, installed software and every file outside `/workspace` are gone.
Commands MUST start in a scratch folder, `/scratch`, outside the workspace
(ADR-0076). A sandbox MUST be stopped when the run it serves ends, unless
the run ends asking the user for an answer or an approval: the run that
continues it with the answer then finds the sandbox as it was, until the
driver's idle limit stops it (ADR-0090). The driver MUST stop every sandbox
when it starts (ADR-0078).

Rationale: anything planted outside the workspace must not outlive the
answer that planted it (T-33), and only what was deliberately kept is
persistent.

## SBX-019: Workspace quota

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

Each workspace MUST have a quota, configurable by the instance admin. After
every command, the driver MUST report the workspace's size and quota, and
the command's result MUST tell the agent when the workspace uses more than
80% of its quota, or exceeds it (ADR-0076). The workspace's disk, a little
larger than the quota, is its hard limit (SBX-016).

## SBX-020: Workspace export and import

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration, security

The sandbox driver MUST be able to stream a conversation's workspace as a tar
archive, and to replace the workspace of a stopped sandbox with one, for
backups (ADR-0077). The import MUST NOT run anything from the archive, and
MUST refuse entries that would be written outside the workspace, such as
absolute paths, `..` segments, paths through a link and device files; a link
itself MAY point anywhere, and the archive MUST be checked before the
workspace changes. Export and import MUST NOT start the conversation's
sandbox (ADR-0129).

## SBX-021: Tools in the sandbox

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

The sandbox image MUST include, ready to run without the network, tools to
read, make and convert everyday files: PDF text and pages, Word,
Excel and PowerPoint files read and written from Python, conversion of Word,
Excel, PowerPoint and HTML files to Markdown, documents with pandoc and
common fonts, typeset to PDF without further options, images,
audio and video, tables and charts in Python, JSON, SQLite, archives, and
Node.js. The agent's instructions MUST name these tools (ADR-0080, ADR-0084,
ADR-0166).

Rationale: files attached to a message are read and made in the sandbox,
which keeps nothing installed after an answer (ADR-0076).

## SBX-022: Skills in the sandbox

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration, security

The files of the skills given to a run MUST be readable in its sandbox at
`/skills/<name>/`, read-only, and outside the workspace: they MUST NOT
persist with the workspace, be copied into its backups or forks, or count
against its quota. The driver MUST refuse an archive of skills whose entries
would fall outside `/skills`, such as absolute paths, `..` segments, links
and device files (ADR-0096).

Rationale: an agent that can change a skill could plant instructions in
every later conversation (T-36).

## SBX-023: An unreachable sandbox fails the run as such

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

When a run's sandbox cannot be started or reached, because the driver is
unavailable or refuses sandboxes while isolation is not verified (SBX-015),
the run MUST fail with the code `sandbox.unavailable`, never
`internal.error`, and clients MUST say that the workspace cannot be reached
and that the user can try again (UX-014).

Rationale: an internal error sends the user, or a tenant admin,
looking for a fault of Sibillo, when the sandbox only needs a moment, or its
host needs attention.

## SBX-024: No network without internet access

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 2
- **Verification:** integration, security

A sandbox MUST NOT be able to open a connection to any address, nor to
resolve a name, the instance's resolver included (SBX-007), unless its
conversation has internet access (AGT-034). A sandbox MUST start without
network; the sandbox driver MUST give it network only when the control plane
says that its conversation has internet access, and MUST take it away, from
a running sandbox and at once, when the control plane says that it no longer
has. Giving it MUST NOT restart the sandbox, so that a run that waited for
the user's answer finds its scratch folder and its background commands
(SBX-018). This MUST be enforced outside the sandbox's kernel, as SBX-005
is, so that it holds for code with full control of the sandbox's network
configuration, which MUST NOT gain network by posing as another sandbox:
each sandbox MUST have a sandbox bridge of its own. It
MUST be applied and verified before any code runs (SBX-015); a sandbox whose
state cannot be verified MUST have no network. Security tests MUST verify
this from inside a running sandbox, and from a test container with network
administration privileges attached like a sandbox (ADR-0113). A sandbox of
its own that downloads skills the user imports (AGT-025) has network: it
fetches only the address the user gave, and holds nothing of theirs.

Rationale: with a sandbox that always reaches the internet, a prompt is the
only thing between injected instructions and the user's files (T-08, T-46).

## SBX-025: The sandbox engine

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 2
- **Verification:** design, integration, security

Sandboxes, their sandbox bridges, their workspaces and the disk helper MUST
be containers, networks and volumes of the sandbox engine: a container that
runs a container runtime of its own with gVisor in it, so that nothing is
installed or configured on the host (OPS-001). The engine's container
runtime MUST listen only on a Unix socket shared with the sandbox driver
alone, never on a network address, and no component MUST mount the host's
container runtime socket (SBX-009). The sandbox engine MUST be the only
privileged container of the instance, MUST run no project code beyond
starting its container runtime, and MUST NOT start a sandbox by itself. The
egress table MUST be installed in the sandbox engine's network namespace, by
a network guard that shares that namespace with `NET_ADMIN` and no other
privilege, and MUST NOT add anything to the host's firewall. A sandbox MUST
NOT be able to reach the sandbox engine, its container runtime or the
network guard over the network (SBX-005). After a restart of the sandbox
engine, no sandbox MUST run before the egress table is verified (SBX-015).
Security tests MUST verify from inside a running sandbox that the engine and
its container runtime are unreachable (ADR-0114).

Rationale: an instance that needs gVisor installed on its host, and writes
into the host's firewall, is harder to install, to keep the same on every
host and to remove (T-47).

## SBX-026: A browser in the sandbox

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 3
- **Verification:** integration, security

The sandbox image MUST include a headless browser that runs JavaScript,
pinned and verified by checksum when the image is built. A sandbox MUST NOT
start the browser until a browser tool is called in it (AGT-039), and MUST
run at most one; it MUST live no longer than its sandbox, and nothing of it,
such as cookies or a profile, MUST be kept in the workspace. It MUST be
reachable only from inside its sandbox, on the loopback address, and the
browser tools MUST reach it through the sandbox driver, as other commands
are run. The browser MUST NOT send telemetry, and MUST NOT be given keys or
credentials of any service (SBX-008). Security tests MUST verify from
inside a running sandbox that no browser runs before a browser tool is
called, and that the browser listens on loopback only (ADR-0138).

Rationale: a browser in every sandbox would cost memory to every
conversation, and one shared by conversations would let a page of one reach
the others (T-05, T-51).
