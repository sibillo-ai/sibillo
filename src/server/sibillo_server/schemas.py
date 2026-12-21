"""Request and response bodies of the public API (specs/contracts/openapi.yaml)."""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    PlainSerializer,
    UrlConstraints,
    model_validator,
)

type Role = Literal["member", "tenant_admin"]


class Request(BaseModel):
    """A request body: unknown fields are rejected (`additionalProperties: false`)."""

    model_config = ConfigDict(extra="forbid")


class Response(BaseModel):
    pass


def _rfc3339(value: datetime.datetime) -> str:
    return value.astimezone(datetime.UTC).isoformat().replace("+00:00", "Z")


# Timestamps are RFC 3339 in UTC.
type Timestamp = Annotated[datetime.datetime, PlainSerializer(_rfc3339, return_type=str, when_used="json")]


class LoginRequest(Request):
    username: Annotated[str, Field(min_length=1, max_length=64)]
    password: Annotated[str, Field(min_length=1, max_length=1024)]
    device_name: Annotated[str, Field(min_length=1, max_length=100)]
    # `cookie` for browsers: the token is set as an HttpOnly cookie instead (ADR-0067).
    session_delivery: Literal["token", "cookie"] = "token"


class User(Response):
    id: uuid.UUID
    tenant_id: uuid.UUID
    username: str
    display_name: str
    role: Role
    instance_admin: bool
    # The user must replace an initial password before anything else (AUTH-012, ADR-0105).
    password_change_required: bool
    disabled: bool
    created_at: Timestamp


class UpdateUserRequest(Request):
    """A tenant admin's change of an account: its role, or whether it is disabled (AUTH-008, ADR-0131)."""

    role: Role | None = None
    disabled: bool | None = None


class DeviceSession(Response):
    id: uuid.UUID
    device_name: str
    created_at: Timestamp
    last_used_at: Timestamp
    expires_at: Timestamp
    current: bool


class NotificationSettings(Response):
    """Whether notifications are available, and on for the current device session (UX-004, ADR-0101)."""

    available: bool
    subscribed: bool
    # Absent when notifications are unavailable.
    public_key: str | None = None


class NotificationKeys(BaseModel):
    p256dh: Annotated[str, Field(min_length=1, max_length=256)]
    auth: Annotated[str, Field(min_length=1, max_length=64)]


class NotificationSubscription(BaseModel):
    """A browser's push subscription, as `PushSubscription.toJSON()` gives it; other fields are ignored."""

    endpoint: Annotated[str, Field(min_length=1, max_length=2048)]
    keys: NotificationKeys


class LoginResponse(Response):
    # Absent when the session was set as a cookie.
    token: Annotated[str | None, Field(exclude_if=lambda value: value is None)] = None
    session: DeviceSession
    user: User


class DeviceSessionList(Response):
    items: list[DeviceSession]


# Connected devices (DEV-001, DEV-002, DEV-006, DEV-008, DEV-014, ADR-0147, ADR-0148).
class Device(Response):
    id: uuid.UUID
    name: str
    kind: Literal["sibillo-web", "sibillo-device"]
    online: bool
    last_seen_at: Timestamp | None
    # The latest device status, untrusted, with when it was reported.
    status: dict[str, Any] | None
    current: bool
    # Which side needs an update, after a handshake refused for its protocol version.
    needs_update: Literal["device", "instance"] | None


class DeviceList(Response):
    items: list[Device]
    # The only origin the device connection accepts (DEV-011, ADR-0147).
    connect_origin: str | None


class DeviceName(Request):
    name: Annotated[str, Field(min_length=1, max_length=60)]


# Pairing a device service to a user (DEV-001, DEV-014, ADR-0148).
class ProtocolRange(Request):
    min: Annotated[int, Field(ge=1, le=1000)]
    max: Annotated[int, Field(ge=1, le=1000)]


class PairingStart(Request):
    hostname: Annotated[str, Field(min_length=1, max_length=253)]
    os: Annotated[str, Field(min_length=1, max_length=200)]
    version: Annotated[str, Field(min_length=1, max_length=50)]
    protocols: ProtocolRange


class Pairing(Response):
    code: str
    poll_token: str
    expires_at: Timestamp
    interval_s: int
    protocol: int
    instance_protocols: dict[str, int]
    instance_version: str


class PairingClaim(Request):
    poll_token: Annotated[str, Field(min_length=1, max_length=100)]


class PairingPending(Response):
    status: Literal["pending"]


class PairedDevice(Response):
    device_id: uuid.UUID
    name: str
    credential: str


class PairingCode(Request):
    code: Annotated[str, Field(min_length=1, max_length=20)]


class PairingConfirmation(Request):
    code: Annotated[str, Field(min_length=1, max_length=20)]
    name: Annotated[str, Field(min_length=1, max_length=60)]


class PairingRequest(Response):
    hostname: str
    os: str
    version: str
    source_address: str | None
    requested_at: Timestamp
    expires_at: Timestamp


class DeviceConnection(Response):
    id: uuid.UUID
    opened_at: Timestamp
    seen_at: Timestamp
    closed_at: Timestamp | None


class DeviceConnectionList(Response):
    items: list[DeviceConnection]


# Device events a paired device delivered (DEV-010, DEV-016, ADR-0150).
class DeviceEventOutcome(Response):
    task_id: uuid.UUID
    task_name: str | None
    outcome: Literal["fired", "paused", "over_limit"]


class DeviceEvent(Response):
    id: uuid.UUID
    description: str
    data: str
    account: str
    emitted_at: Timestamp
    received_at: Timestamp
    outcomes: list[DeviceEventOutcome]


class DeviceEventList(Response):
    items: list[DeviceEvent]


# Passkeys, a second factor (AUTH-010, ADR-0094). WebAuthn's own JSON forms
# pass through as objects, checked by the WebAuthn library.


class PasskeyRequired(Response):
    sign_in_token: str
    options: dict[str, Any]


class PasskeyLoginRequest(Request):
    sign_in_token: Annotated[str, Field(min_length=1, max_length=256)]
    credential: dict[str, Any]
    device_name: Annotated[str, Field(min_length=1, max_length=100)]
    session_delivery: Literal["token", "cookie"] = "token"


class PasswordConfirmation(Request):
    password: Annotated[str, Field(min_length=1, max_length=1024)]


class PasswordChange(Request):
    """The current password and a new one, as long as a new account's, that differs from it (AUTH-011)."""

    current_password: Annotated[str, Field(min_length=1, max_length=1024)]
    new_password: Annotated[str, Field(min_length=12, max_length=1024)]

    @model_validator(mode="after")
    def _new_password_differs(self) -> PasswordChange:
        if self.new_password == self.current_password:
            raise ValueError("the new password is the current password")
        return self


class PasskeyRegistration(Response):
    registration_id: uuid.UUID
    options: dict[str, Any]


class AddPasskeyRequest(Request):
    registration_id: uuid.UUID
    name: Annotated[str, Field(min_length=1, max_length=100)]
    credential: dict[str, Any]


class Passkey(Response):
    id: uuid.UUID
    name: str
    created_at: Timestamp
    last_used_at: Timestamp | None


class PasskeyList(Response):
    available: bool
    items: list[Passkey]


# --- The identity provider (AUTH-003, AUTH-015, ADR-0152) ---


class IdentityProvider(Response):
    # Null when the instance has no identity provider.
    name: str | None


class IdentitySignInStarted(Response):
    authorization_url: str
    expires_at: Timestamp


class CompleteIdentitySignInRequest(Request):
    """What the redirect to `/identity-sign-in` carried, with the device's name and the session's delivery."""

    state: Annotated[str, Field(min_length=1, max_length=200)]
    code: Annotated[str | None, Field(min_length=1, max_length=4000)] = None
    error: Annotated[str | None, Field(max_length=200)] = None
    error_description: Annotated[str | None, Field(max_length=2000)] = None
    iss: Annotated[str | None, Field(max_length=2000)] = None
    device_name: Annotated[str, Field(min_length=1, max_length=100)]
    session_delivery: Literal["token", "cookie"] = "token"


class LinkedIdentity(Response):
    label: str
    # Whether its issuer is the configured identity provider's, so that it signs in.
    usable: bool
    created_at: Timestamp
    last_used_at: Timestamp | None


class LinkedIdentityStatus(Response):
    provider: str | None
    identity: LinkedIdentity | None


class PasskeyCount(Response):
    count: int


class UserPage(Response):
    items: list[User]
    next_cursor: str | None


class _NewUser(Request):
    username: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9._-]{1,63}$")]
    display_name: Annotated[str, Field(min_length=1, max_length=100)]
    password: Annotated[str, Field(min_length=12, max_length=1024)]


class CreateUserRequest(_NewUser):
    role: Role


class FirstAdminRequest(_NewUser):
    """The first admin of a new tenant is a tenant admin."""

    role: Literal["tenant_admin"]


class CreateTenantRequest(Request):
    name: Annotated[str, Field(min_length=1, max_length=100)]
    admin: FirstAdminRequest


class Tenant(Response):
    id: uuid.UUID
    name: str
    created_at: Timestamp


class TenantPage(Response):
    items: list[Tenant]
    next_cursor: str | None


type DecimalText = Annotated[str, Field(pattern=r"^[0-9]{1,10}(\.[0-9]{1,10})?$")]


class ModelPricesOut(Response):
    input: str
    # Left out when not set: the contract has no null price.
    cached_input: Annotated[str | None, Field(exclude_if=lambda value: value is None)] = None
    output: str
    currency: str


# The provider of a connection (MOD-022, ADR-0159).
type ConnectionKind = Literal[
    "openrouter",
    "openai",
    "anthropic",
    "google",
    "mistral",
    "deepseek",
    "xai",
    "groq",
    "cerebras",
    "together",
    "fireworks",
    "moonshot",
    "zai",
    "alibaba",
    "ollama",
    "dwarfstar",
    "lmstudio",
    "llamacpp",
    "vllm",
    "openai_compatible",
]
# Where inference runs (MOD-010, ADR-0066).
type Location = Literal["local", "remote"]


def _without_userinfo(address: HttpUrl) -> HttpUrl:
    """An address with a user or a password would keep them in clear, and show them back (ADR-0128)."""
    if address.username is not None or address.password is not None:
        raise ValueError("an address may not hold a user or a password")
    return address


type Address = Annotated[HttpUrl, UrlConstraints(max_length=2000), AfterValidator(_without_userinfo)]
type ApiKey = Annotated[str, Field(min_length=1, max_length=1000)]


type ContextWindow = Annotated[int, Field(ge=512, le=10_000_000)]


def _no_repeats(names: list[str]) -> list[str]:
    if len(set(names)) != len(names):
        raise ValueError("a model is named twice")
    return names


# The models of a server that a tenant admin says accept images (MOD-020, ADR-0110).
type ImageModels = Annotated[
    list[Annotated[str, Field(min_length=1, max_length=200)]], Field(max_length=200), AfterValidator(_no_repeats)
]


class CreateConnectionRequest(Request):
    name: Annotated[str, Field(min_length=1, max_length=100)]
    kind: ConnectionKind
    base_url: Address | None = None
    location: Location | None = None
    context_window: ContextWindow | None = None
    image_models: ImageModels | None = None
    api_key: ApiKey | None = None


class UpdateConnectionRequest(Request):
    """Only the fields present change; `api_key` set to null is removed."""

    name: Annotated[str, Field(min_length=1, max_length=100)] | None = None
    base_url: Address | None = None
    location: Location | None = None
    context_window: ContextWindow | None = None
    image_models: ImageModels | None = None
    api_key: ApiKey | None = None


class Server(Response):
    """The server behind a connection, when Sibillo recognized it (MOD-019, ADR-0093)."""

    product: Literal["ollama"]
    version: str


class Connection(Response):
    id: uuid.UUID
    name: str
    kind: ConnectionKind
    server: Server | None
    base_url: str
    location: Location
    has_api_key: bool
    private_network: bool
    context_window: int | None
    image_models: list[str]
    model_count: int
    models_refreshed_at: Timestamp | None
    status: ConnectionStatus
    created_at: Timestamp
    updated_at: Timestamp


class ConnectionList(Response):
    items: list[Connection]


type TestStepName = Literal["resolve", "connect", "tls", "authenticate", "list_models", "request"]
# Why a test failed, or why a connection fails (MOD-013, MOD-024, MOD-025).
type TestReason = Literal[
    "name_not_found",
    "connection_refused",
    "timeout",
    "tls_untrusted",
    "address_not_allowed",
    "http_error",
    "unauthorized",
    "not_a_model_server",
    "loopback_unreachable",
    "model_refused",
]


class ConnectionStatus(Response):
    """Whether a connection works, as its last test or model request found it (MOD-024, ADR-0159)."""

    state: Literal["working", "failing", "untested"]
    since: Timestamp | None
    checked_at: Timestamp | None
    reason: TestReason | None


class ConnectionTestStep(Response):
    step: TestStepName
    outcome: Literal["passed", "failed", "skipped"]
    duration_ms: int | None
    detail: str


class ConnectionTest(Response):
    passed: bool
    steps: list[ConnectionTestStep]
    reason: TestReason | None
    http_status: int | None
    technical_detail: str | None
    model_count: int | None
    # The model the request step asked, and whether it called the tool (MOD-025).
    model: str | None = None
    called_tool: bool | None = None


class ModelChoice(Request):
    connection_id: uuid.UUID
    model: Annotated[str, Field(min_length=1, max_length=200)]


class ModelChoiceOut(Response):
    connection_id: uuid.UUID
    model: str


# What a model does: answer in conversations, turn speech into text, or read text aloud (ADR-0088).
type ModelKind = Literal["chat", "transcription", "speech"]


class ModelOption(Response):
    connection_id: uuid.UUID
    connection_name: str
    model: str
    name: str
    location: Location
    prices: ModelPricesOut | None
    context_window: int | None
    # The window the model's server last said it runs the model with (MOD-019, ADR-0093).
    served_context_window: int | None
    tools: bool | None
    reasoning: bool | None
    # Whether the model accepts images; only a model with true is sent any (MOD-020, ADR-0110).
    images: bool | None
    kind: ModelKind
    voices: list[str] | None


class SpeechChoice(Request):
    """A speech model and the voice it reads with (API-006, ADR-0088)."""

    connection_id: uuid.UUID
    model: Annotated[str, Field(min_length=1, max_length=200)]
    voice: Annotated[str, Field(min_length=1, max_length=200)]


class SpeechSettings(Request):
    """The tenant's speech models; null when it has none (API-006, ADR-0088)."""

    transcription: ModelChoice | None
    speech: SpeechChoice | None


class UpdateSpeechSettingsRequest(Request):
    """The tenant's speech models to change; null takes one away (API-006, ADR-0088, ADR-0167)."""

    transcription: ModelChoice | None = None
    speech: SpeechChoice | None = None


# A data egress policy: every model, or only local ones (MOD-003, ADR-0091).
type EgressPolicy = Literal["any", "local_only"]


class EgressPolicySetting(Request):
    policy: EgressPolicy


class EgressPolicies(Response):
    """The policies that apply to a user, and the strictest of them, which the gateway enforces."""

    tenant: EgressPolicy
    admin: EgressPolicy
    own: EgressPolicy
    effective: EgressPolicy


class ModelList(Response):
    items: list[ModelOption]
    default: ModelChoiceOut | None
    speech: SpeechSettings
    egress: EgressPolicies


class Transcription(Response):
    text: str


class SynthesisRequest(Request):
    text: Annotated[str, Field(min_length=1, max_length=4000, pattern=r"\S")]


# How much a model reasons before it answers, and the tools a user can switch off (CNV-013, ADR-0081, ADR-0087).
type Reasoning = Literal["off", "on", "deep"]
type ToolName = Literal[
    "web_search",
    "read_page",
    "request_internet_access",
    "browser_goto",
    "browser_markdown",
    "browser_tree",
    "browser_links",
    "browser_interactive_elements",
    "browser_find_element",
    "browser_click",
    "browser_fill",
    "browser_press",
    "browser_select_option",
    "browser_set_checked",
    "browser_hover",
    "browser_scroll",
    "browser_wait_for_selector",
    "browser_wait_for_state",
    "browser_evaluate",
    "browser_extract",
    "browser_run",
    "browser_download",
    "browser_get_url",
    "browser_popups",
    "browser_page_tools",
    "browser_call_page_tool",
    "run_command",
    "start_command",
    "check_command",
    "stop_command",
    "read_file",
    "write_file",
    "edit_file",
    "create_directory",
    "list_directory",
    "find_files",
    "search_files",
    "file_info",
    "view_image",
    "offer_download",
    "ask_user_question",
    "write_plan",
    "read_plan",
    "add_task",
    "update_task_status",
    "update_task_statuses",
    "remove_task",
    "remember",
    "update_memory",
    "forget",
    "save_skill",
    "propose_task",
    "update_task",
    "list_tasks",
    "search_conversations",
    "read_conversation",
    "delegate",
]


def _unique[T](tools: list[T]) -> list[T]:
    if len(set(tools)) != len(tools):
        raise ValueError("an item is listed twice")
    return tools


type DisabledTools = Annotated[list[ToolName], AfterValidator(_unique)]
# The remote MCP servers that are off, by ID; an ID of no server is ignored (AGT-029, ADR-0099).
type DisabledServers = Annotated[list[uuid.UUID], Field(max_length=200), AfterValidator(_unique)]
# A skill's name by the Agent Skills rules, in ASCII; the API checks Unicode names by those rules (ADR-0096).
type SkillName = Annotated[str, Field(min_length=1, max_length=64)]
type DisabledSkills = Annotated[list[SkillName], Field(max_length=200), AfterValidator(_unique)]

# Tool permissions, approvals and audit events (AGT-002, AGT-005, AGT-008, ADR-0090).
type CapabilityClass = Literal[
    "reads_private_data", "ingests_untrusted", "external_communication", "irreversible", "physical"
]
type PermissionSetting = Literal["allow", "ask", "deny"]
type ApprovalScope = Literal["once", "turn", "conversation"]
type ApprovalOutcome = Literal[
    "not_needed", "allowed", "approved", "denied", "expired", "refused", "granted", "not_granted", "reviewed"
]
type ApprovalReason = Literal[
    "untrusted_content", "tool_default", "permission", "consequential", "device", "task_proposal", "internet_access"
]


class ToolPermissions(Request):
    tools: dict[ToolName, PermissionSetting]
    classes: dict[CapabilityClass, PermissionSetting]


class ToolPermissionsOut(Response):
    tools: dict[str, PermissionSetting]
    classes: dict[str, PermissionSetting]


class PermissionSource(Response):
    setting: PermissionSetting
    subject: str


class ToolInfo(Response):
    name: ToolName
    classes: list[CapabilityClass]
    approval_default: Literal["allow", "ask"]
    effective: PermissionSetting
    permission: PermissionSource | None


class ToolList(Response):
    items: list[ToolInfo]


class Allowances(Response):
    internet_access: bool
    # The turn that is going on has internet access for the turn only (UX-042, ADR-0115).
    turn_internet_access: bool = False
    tools: list[ToolName]


class AllowancesUpdate(Request):
    internet_access: bool
    # Read-only: what a client read back is accepted, and ignored (ADR-0115).
    turn_internet_access: bool | None = None
    tools: DisabledTools


class AuditEvent(Response):
    id: uuid.UUID
    tool: str
    conversation_id: uuid.UUID
    conversation_title: str | None
    run_id: uuid.UUID
    tool_call_id: str
    outcome: ApprovalOutcome
    scope: ApprovalScope | None
    reason: ApprovalReason | None
    repeated: bool
    created_at: Timestamp


class ActivityPage(Response):
    items: list[AuditEvent]
    next_cursor: str | None


class RunApproval(Response):
    tool_call_id: str
    outcome: ApprovalOutcome
    scope: ApprovalScope | None
    reason: ApprovalReason | None


# Postgres text holds no NUL character.
type Instructions = Annotated[str, Field(max_length=20000, pattern=r"^[^\x00]*$")]


# A BCP 47 language tag: a language, then an optional script and region (I18N-003, ADR-0103).
type LanguageTag = Annotated[str, Field(max_length=35, pattern=r"^[a-z]{2,3}(-[A-Z][a-z]{3})?(-([A-Z]{2}|[0-9]{3}))?$")]


class UpdateUserSettingsRequest(Request):
    """The user's defaults for their conversations to change (CNV-013, CNV-014, I18N-003, ADR-0167)."""

    model: ModelChoice | None = None
    reasoning: Reasoning | None = None
    disabled_tools: DisabledTools | None = None
    disabled_servers: DisabledServers | None = None
    base_instructions: Instructions | None = None
    additional_instructions: Instructions | None = None
    language: LanguageTag | None = None


class UserSettingsOut(Response):
    model: ModelChoiceOut | None
    reasoning: Reasoning | None
    disabled_tools: list[ToolName]
    disabled_servers: list[uuid.UUID]
    base_instructions: str | None
    additional_instructions: str | None
    language: str | None
    built_in_base_instructions: str


class CreateConversationRequest(Request):
    title: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    model: ModelChoice | None = None
    reasoning: Reasoning | None = None
    disabled_tools: DisabledTools | None = None
    disabled_servers: DisabledServers | None = None
    temporary: bool = False
    # Turned on on the new-chat screen (UX-042, ADR-0115).
    internet_access: bool = False


class UpdateConversationRequest(Request):
    title: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    archived: bool | None = None
    model: ModelChoice | None = None
    # Present and null moves the conversation out of its folder (CNV-007).
    folder_id: uuid.UUID | None = None
    pinned: bool | None = None
    reasoning: Reasoning | None = None
    disabled_tools: DisabledTools | None = None
    disabled_skills: DisabledSkills | None = None
    disabled_servers: DisabledServers | None = None
    # Only withdraws what the user allowed (AGT-006, ADR-0090).
    allowances: AllowancesUpdate | None = None
    # Present and null uses the user's defaults again (CNV-014).
    base_instructions: Instructions | None = None
    additional_instructions: Instructions | None = None


class ForkRequest(Request):
    run_id: uuid.UUID


class Money(Response):
    amount: str
    currency: str


class ForkedFrom(Response):
    conversation_id: uuid.UUID | None
    run_id: uuid.UUID | None


class ConversationTask(Response):
    """The task whose firing started a conversation, with its name then; no ID once it is deleted (TSK-002)."""

    id: uuid.UUID | None
    name: str


class Usage(Response):
    last_24_hours: list[Money]
    last_30_days: list[Money]
    unpriced_requests: int


class CreateFolderRequest(Request):
    name: Annotated[str, Field(min_length=1, max_length=100)]


class UpdateFolderRequest(Request):
    name: Annotated[str, Field(min_length=1, max_length=100)] | None = None
    pinned: bool | None = None
    collapsed: bool | None = None


class Folder(Response):
    id: uuid.UUID
    name: str
    pinned: bool
    collapsed: bool
    last_message_at: Timestamp | None
    created_at: Timestamp


class SearchResult(Response):
    conversation_id: uuid.UUID
    title: str
    snippet: str
    last_message_at: Timestamp


class SearchResults(Response):
    items: list[SearchResult]


class RewindRequest(Request):
    run_id: uuid.UUID | None


class PlanStep(Response):
    id: str
    content: str
    active_form: str | None
    status: Literal["pending", "in_progress", "completed", "cancelled", "blocked"]


class Conversation(Response):
    id: uuid.UUID
    title: str
    archived: bool
    temporary: bool
    task: ConversationTask | None
    active_run_id: uuid.UUID | None
    model: ModelChoiceOut | None
    reasoning: Reasoning
    disabled_tools: list[ToolName]
    disabled_skills: list[str]
    disabled_servers: list[uuid.UUID]
    allowances: Allowances
    base_instructions: str | None
    additional_instructions: str | None
    folder_id: uuid.UUID | None
    pinned: bool
    forked_from: ForkedFrom | None
    # Pending questions as AG-UI interrupts, and the task list (AGT-015, UX-009, ADR-0083).
    interrupts: list[dict[str, Any]]
    plan: list[PlanStep]
    cost: list[Money]
    last_message_at: Timestamp
    created_at: Timestamp
    updated_at: Timestamp


class ConversationPage(Response):
    items: list[Conversation]
    next_cursor: str | None


class FolderEntry(Response):
    kind: Literal["folder"] = "folder"
    folder: Folder
    conversations: list[Conversation]


class ConversationEntry(Response):
    kind: Literal["conversation"] = "conversation"
    conversation: Conversation


class ConversationListPage(Response):
    items: list[FolderEntry | ConversationEntry]
    next_cursor: str | None


type RunKind = Literal["message", "resume"]


class RunError(Response):
    code: str
    reason: str | None


class PathRun(Response):
    run_id: uuid.UUID
    parent_run_id: uuid.UUID | None
    kind: RunKind
    message_ids: list[str]
    cost: list[Money]
    # Why the run failed, shown in place of its answer (UX-014).
    error: RunError | None
    # How the calls of the run that needed approval were decided (UX-023).
    approvals: list[RunApproval]


class MessagePage(Response):
    items: list[dict[str, Any]]
    runs: list[PathRun]
    next_cursor: str | None


class ModelRef(Response):
    connection_id: uuid.UUID | None
    provider: str
    model: str


class Run(Response):
    id: uuid.UUID
    conversation_id: uuid.UUID
    parent_run_id: uuid.UUID | None
    kind: RunKind
    status: Literal["queued", "running", "interrupted", "completed", "failed", "cancelled"]
    error_code: str | None
    model: ModelRef | None
    last_event_seq: int
    created_at: Timestamp
    started_at: Timestamp | None
    finished_at: Timestamp | None


class AgUiInputMessage(BaseModel):
    """A message of an AG-UI run input; only the last one, from the user, is used (ADR-0031)."""

    model_config = ConfigDict(extra="allow")

    id: str
    role: str
    content: Any = None


class RunInput(BaseModel):
    """The fields of an AG-UI `RunAgentInput` that the server uses; the others are ignored."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    thread_id: uuid.UUID = Field(alias="threadId")
    run_id: uuid.UUID = Field(alias="runId")
    parent_run_id: uuid.UUID | None = Field(default=None, alias="parentRunId")
    # Empty when `resume` answers an interrupt (ADR-0083).
    messages: list[AgUiInputMessage]
    resume: list[dict[str, Any]] | None = None
    # A Sibillo extension: how the message came, when it was not typed (UX-005, ADR-0088).
    voice: Literal["dictated", "hands_free"] | None = None
    # A Sibillo extension: the files attached to the message, already uploaded (CNV-017).
    attachments: Annotated[list[Annotated[str, Field(max_length=4096)]], Field(max_length=20)] = []


# A conversation's workspace (UX-019, ADR-0079).


class WorkspaceSummary(Response):
    used_bytes: int
    limit_bytes: int


class WorkspaceEntry(Response):
    name: str
    path: str
    type: Literal["file", "folder", "link", "other"]
    size_bytes: int
    modified_at: Timestamp


class WorkspaceFolder(Response):
    path: str
    entries: list[WorkspaceEntry]


class WorkspacePathRequest(Request):
    path: Annotated[str, Field(min_length=1, max_length=4096)]


class WorkspaceMoveRequest(Request):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    from_: Annotated[str, Field(alias="from", min_length=1, max_length=4096)]
    to: Annotated[str, Field(min_length=1, max_length=4096)]


# Memory (MEM-001 to MEM-008, ADR-0095).
def _memory_text(value: str) -> str:
    value = value.strip()
    if not 1 <= len(value) <= 500:
        raise ValueError("a memory item holds 1 to 500 characters")
    return value


class MemorySetting(Request):
    enabled: bool


class MemoryItemText(Request):
    # Surrounding whitespace is removed before the limits are checked.
    text: Annotated[str, Field(max_length=500), AfterValidator(_memory_text)]


class MemoryConversation(Response):
    id: uuid.UUID
    title: str | None
    deleted: bool


class MemoryItem(Response):
    id: uuid.UUID
    text: str
    origin: Literal["user", "assistant"]
    untrusted: bool
    conversation: MemoryConversation | None
    created_at: Timestamp
    updated_at: Timestamp


class Memory(Response):
    enabled: bool
    items: list[MemoryItem]
    used_characters: int
    limit_characters: int


# Skills (AGT-017, AGT-024 to AGT-026, ADR-0096).


class SkillConversation(Response):
    id: uuid.UUID
    title: str | None
    deleted: bool


class Skill(Response):
    id: uuid.UUID | None
    name: str
    description: str
    builtin: bool
    enabled: bool
    origin: Literal["builtin", "user", "upload", "import", "assistant"]
    source_url: str | None
    conversation: SkillConversation | None
    untrusted: bool
    size_bytes: int
    created_at: Timestamp | None
    updated_at: Timestamp | None


class SkillFile(Response):
    path: str
    size_bytes: int
    executable: bool
    text: str | None


class SkillDetail(Skill):
    files: list[SkillFile]


class Skills(Response):
    builtin: list[Skill]
    own: list[Skill]
    used_bytes: int
    limit_bytes: int
    limit_skills: int


class SkillDocument(Request):
    skill_md: Annotated[str, Field(min_length=1, max_length=100_000)]


class SkillFileText(Request):
    text: Annotated[str, Field(max_length=1_048_576)]
    executable: bool = False


class UpdateSkillRequest(Request):
    enabled: bool | None = None
    untrusted: Literal[False] | None = None


class BuiltinSkillSetting(Request):
    enabled: bool


class SkillImportRequest(Request):
    url: Annotated[str, Field(min_length=3, max_length=2000)]
    names: Annotated[list[SkillName], Field(min_length=1), AfterValidator(_unique)] | None = None


class FoundSkill(Response):
    name: str
    description: str
    valid: bool
    # Left out when the skill is valid (ADR-0096).
    problem: Annotated[str | None, Field(exclude_if=lambda value: value is None)] = None


class SkillImport(Response):
    imported: list[Skill]
    found: list[FoundSkill]


# --- Remote MCP servers of each user (AGT-019, AGT-028 to AGT-031, AGT-041, ADR-0099, ADR-0100, ADR-0157) ---

type McpServerPrefix = Annotated[str, Field(min_length=1, max_length=20, pattern=r"^[a-z][a-z0-9]*(_[a-z0-9]+)*$")]
type McpServerAuth = Literal["none", "token", "oauth"]
type McpCredentialState = Literal["not_needed", "missing", "valid", "expired"]
type McpToolStatus = Literal["accepted", "changed", "gone", "not_accepted", "unusable"]
type McpToolProblem = Literal[
    "name", "description_too_long", "schema_too_large", "too_many_tools", "requires_tasks", "hidden_characters"
]
type McpServerName = Annotated[str, Field(min_length=1, max_length=100)]
type OAuthClientId = Annotated[str, Field(min_length=1, max_length=2000)]
type OAuthClientSecret = Annotated[str, Field(min_length=1, max_length=4000)]


class McpServerInfo(Response):
    name: str
    version: str


class McpOAuth(Response):
    issuer: str
    client_id: str
    client_registration: Literal["given", "metadata_document", "dynamic"]
    has_client_secret: bool
    scope: str | None
    redirect_uri: str


class McpToolDefinition(Response):
    title: str | None
    description: str | None
    input_schema: dict[str, Any]
    annotations: dict[str, Any] | None


class McpServerTool(Response):
    name: str
    model_name: str
    status: McpToolStatus
    listed: McpToolDefinition | None
    accepted: McpToolDefinition | None
    digest: str | None
    problem: McpToolProblem | None
    accepted_at: Timestamp | None


type McpEventProblem = Literal[
    "name", "description_too_long", "schema_too_large", "too_many_events", "no_supported_delivery"
]


class McpEventTypeDefinition(Response):
    description: str | None
    input_schema: dict[str, Any]
    payload_schema: dict[str, Any] | None
    delivery: list[str]


class McpServerEventType(Response):
    """An event type of a remote MCP server, for its review (TSK-008, ADR-0106)."""

    name: str
    status: McpToolStatus
    listed: McpEventTypeDefinition | None
    accepted: McpEventTypeDefinition | None
    digest: str | None
    problem: McpEventProblem | None
    accepted_at: Timestamp | None


class McpServer(Response):
    id: uuid.UUID
    name: str
    prefix: str
    url: str
    auth: McpServerAuth
    oauth: McpOAuth | None
    credential: McpCredentialState
    private_network: bool
    server: McpServerInfo | None
    tools: list[McpServerTool]
    event_types: list[McpServerEventType]
    listed_at: Timestamp | None
    created_at: Timestamp
    updated_at: Timestamp


class McpServerList(Response):
    items: list[McpServer]
    # Whether the tenant allows servers, and whether a tool permission takes them away from the user (AGT-029).
    allowed: bool
    denied: bool


# An origin of the local network: `http` or `https`, a host and a port, and nothing else (AGT-041).
type InternalOrigin = Annotated[
    str, Field(max_length=300, pattern=r"^https?://(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+):[0-9]{1,5}$")
]


class UpdateApprovalSettingsRequest(Request):
    """How the tenant's tool calls are approved, and its reviewing model (AGT-042, ADR-0164, ADR-0167)."""

    mode: Literal["ask", "review"] | None = None
    model: ModelChoice | None = None


class ApprovalSettingsOut(Response):
    mode: Literal["ask", "review"]
    model: ModelChoiceOut | None


class UpdateMcpSettingsRequest(Request):
    servers_allowed: bool | None = None
    internal_origins: Annotated[list[InternalOrigin], Field(max_length=20)] | None = None


class McpSettingsOut(Response):
    servers_allowed: bool
    internal_origins: list[str]


class CreateMcpServerRequest(Request):
    name: McpServerName
    prefix: McpServerPrefix
    url: Address
    # Left out, Sibillo finds it out (ADR-0157).
    auth: McpServerAuth | None = None
    oauth_client_id: OAuthClientId | None = None
    oauth_client_secret: OAuthClientSecret | None = None


class UpdateMcpServerRequest(Request):
    name: McpServerName | None = None
    url: Address | None = None
    auth: McpServerAuth | None = None
    # Present and null: Sibillo registers a client itself, or the client has no secret (ADR-0100).
    oauth_client_id: OAuthClientId | None = None
    oauth_client_secret: OAuthClientSecret | None = None


class AcceptedMcpTool(Request):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    digest: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class AcceptedMcpToolsRequest(Request):
    tools: Annotated[list[AcceptedMcpTool], Field(max_length=100)]


class AcceptedMcpEventType(Request):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    digest: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class AcceptedMcpEventTypesRequest(Request):
    event_types: Annotated[list[AcceptedMcpEventType], Field(max_length=100)]


class McpCredentialRequest(Request):
    token: Annotated[str, Field(min_length=1, max_length=4000)]


class McpClientMetadata(Response):
    client_id: str
    client_name: str
    client_uri: str
    redirect_uris: list[str]
    grant_types: list[Literal["authorization_code", "refresh_token"]]
    response_types: list[Literal["code"]]
    token_endpoint_auth_method: Literal["none"]


class McpSignInStarted(Response):
    authorization_url: str
    expires_at: Timestamp


class CompleteMcpSignInRequest(Request):
    server_id: uuid.UUID
    state: Annotated[str, Field(min_length=1, max_length=200)]
    code: Annotated[str, Field(min_length=1, max_length=4000)] | None = None
    iss: Annotated[str, Field(max_length=2000)] | None = None
    error: Annotated[str, Field(max_length=200)] | None = None
    error_description: Annotated[str, Field(max_length=2000)] | None = None


# --- Tasks and triggers (TSK-001 to TSK-010, ADR-0106) ---

type TaskName = Annotated[str, Field(min_length=1, max_length=100)]
type TaskInstructions = Annotated[str, Field(min_length=1, max_length=20000, pattern=r"^[^\x00]*$")]
type TimeZone = Annotated[str, Field(min_length=1, max_length=64)]
type TriggerKind = Literal["schedule", "webhook", "mcp_event", "device_event"]


class ScheduleTriggerInput(Request):
    """A start in the task's time zone, and lines of iCalendar recurrence; none for once (ADR-0109)."""

    kind: Literal["schedule"]
    start: Annotated[str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(:[0-9]{2})?$")]
    recurrence: Annotated[list[Annotated[str, Field(min_length=6, max_length=500)]], Field(max_length=5)] = Field(
        default_factory=list[str]
    )


class WebhookTriggerInput(Request):
    kind: Literal["webhook"]


class EventTriggerInput(Request):
    kind: Literal["mcp_event"]
    server_id: uuid.UUID
    event: Annotated[str, Field(min_length=1, max_length=64)]
    arguments: dict[str, Any]


class DeviceEventTriggerInput(Request):
    """The device events of one of the user's paired devices (DEV-015, ADR-0150)."""

    kind: Literal["device_event"]
    device_id: uuid.UUID


type TaskTriggerInput = Annotated[
    ScheduleTriggerInput | WebhookTriggerInput | EventTriggerInput | DeviceEventTriggerInput,
    Field(discriminator="kind"),
]


class TaskTrigger(Response):
    id: uuid.UUID
    kind: TriggerKind
    start: str | None
    recurrence: list[str] | None
    next_fire_at: Timestamp | None
    webhook_path: str | None
    server_id: uuid.UUID | None
    event: str | None
    arguments: dict[str, Any] | None
    delivery: Literal["poll", "webhook"] | None
    device_id: uuid.UUID | None
    problem: (
        Literal["not_accepted", "credential_missing", "unauthorized", "unreachable", "terminated", "device_revoked"]
        | None
    )
    created_at: Timestamp


class TaskGrant(Request):
    tool: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
    arguments: dict[str, Any] | None


class TaskGrantOut(Response):
    tool: str
    arguments: dict[str, Any] | None


class GrantCheck(Response):
    passes: bool
    private_data: list[str]
    untrusted_content: list[str]
    external_communication: list[str]


class TaskSkipped(Response):
    count: int
    last_at: Timestamp | None


class Task(Response):
    id: uuid.UUID
    name: str
    instructions: str
    model: ModelChoiceOut | None
    reasoning: Reasoning
    disabled_tools: list[ToolName]
    disabled_skills: list[str]
    disabled_servers: list[uuid.UUID]
    uses_memory: bool
    time_zone: str
    paused: bool
    triggers: list[TaskTrigger]
    grants: list[TaskGrantOut]
    internet_access: bool
    grant_check: GrantCheck
    skipped: TaskSkipped
    last_fired_at: Timestamp | None
    created_at: Timestamp
    updated_at: Timestamp


class TaskList(Response):
    items: list[Task]


class CreateTaskRequest(Request):
    name: TaskName
    instructions: TaskInstructions
    model: ModelChoice | None = None
    reasoning: Reasoning | None = None
    disabled_tools: DisabledTools | None = None
    disabled_skills: DisabledSkills | None = None
    disabled_servers: DisabledServers | None = None
    uses_memory: bool = False
    time_zone: TimeZone
    triggers: Annotated[list[TaskTriggerInput], Field(min_length=1, max_length=5)]
    grants: Annotated[list[TaskGrant], Field(max_length=20)] = Field(default_factory=list[TaskGrant])
    internet_access: bool = False


class UpdateTaskRequest(Request):
    name: TaskName | None = None
    instructions: TaskInstructions | None = None
    model: ModelChoice | None = None
    reasoning: Reasoning | None = None
    disabled_tools: DisabledTools | None = None
    disabled_skills: DisabledSkills | None = None
    disabled_servers: DisabledServers | None = None
    uses_memory: bool | None = None
    time_zone: TimeZone | None = None
    paused: bool | None = None
    grants: Annotated[list[TaskGrant], Field(max_length=20)] | None = None
    internet_access: bool | None = None


class TaskConversation(Response):
    conversation_id: uuid.UUID
    title: str
    trigger_kind: TriggerKind | Literal["manual"]
    outcome: Literal["queued", "running", "interrupted", "completed", "failed", "cancelled"] | None
    without_grants: bool
    started_at: Timestamp


class TaskConversationPage(Response):
    items: list[TaskConversation]
    next_cursor: str | None


class ResetPasswordRequest(Request):
    """A new initial password a tenant admin gives a user, who replaces it (AUTH-013, ADR-0144)."""

    password: Annotated[str, Field(min_length=12, max_length=1024)]


# --- Budgets and usage over time (MOD-004, MOD-021, ADR-0145) ---

type BudgetPeriod = Literal["day", "week", "month"]
type Currency = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]


class CostLimit(Request):
    amount: Annotated[str, Field(pattern=r"^[0-9]{1,12}(\.[0-9]{1,4})?$")]
    currency: Currency
    period: BudgetPeriod
    time_zone: TimeZone


class TokenLimit(Request):
    tokens: Annotated[int, Field(ge=1, le=1_000_000_000_000)]
    period: BudgetPeriod
    time_zone: TimeZone


class Budget(Request):
    """A user's limits; `null` for a kind without one. Both are required, so that a request says what it means."""

    cost: CostLimit | None
    tokens: TokenLimit | None


class UsageTotals(Response):
    cost: list[Money]
    local_tokens: int
    remote_tokens: int
    requests: int
    unpriced_requests: int


class UsageDay(UsageTotals):
    day: datetime.date


class UsageMonth(UsageTotals):
    month: str


class UsageModel(UsageTotals):
    provider: str
    model: str


class LimitState(Response):
    kind: Literal["cost", "tokens"]
    period: BudgetPeriod
    time_zone: str
    limit: str
    used: str
    currency: str | None
    share: float
    exhausted: bool
    starts_at: Timestamp
    ends_at: Timestamp


class UsageOverview(Response):
    since: Timestamp
    time_zone: str
    total: UsageTotals
    months: list[UsageMonth]
    days: list[UsageDay]
    models: list[UsageModel]
    limits: list[LimitState]
