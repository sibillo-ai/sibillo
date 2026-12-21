"""Conversations, their settings and their history.

API-003, CNV-004, CNV-013, CNV-014, MOD-012, ADR-0031, ADR-0037, ADR-0068, ADR-0081.

History is a projection of the stored Pydantic AI messages to AG-UI
messages, along the chain of runs from the first run to the active one.
Rewinding deletes the runs after the turn it rewinds to.
"""

from __future__ import annotations

import base64
import binascii
import datetime
import json
import uuid
from collections.abc import Awaitable, Callable, Sequence
from typing import Annotated, Any, cast

from dbos import DBOSClient
from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic_ai.messages import ModelMessage, ModelMessagesTypeAdapter, ModelRequest, ToolReturnPart
from pydantic_ai.ui.ag_ui import AGUIAdapter
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from sibillo_server import errors, schemas
from sibillo_server.auth import Authenticated, Engine
from sibillo_server.changes import announce, event
from sibillo_server.connections import offered
from sibillo_server.costs import CONVERSATION_COST, money, run_costs
from sibillo_server.credentials import uuid7
from sibillo_server.database import Identity, transaction
from sibillo_server.plans import CONVERSATION_PLAN, copy_plan, plan_steps
from sibillo_server.questions import interrupts
from sibillo_server.sandbox import SandboxDriver, withdraw_network, workspace_request
from sibillo_server.settings import new_conversation
from sibillo_server.tool_policy import denies_internet_access, duration_of, has_untrusted_content

router = APIRouter()

# Whether the turn that is going on has internet access for the turn only, until its last run ends (ADR-0115).
TURN_INTERNET_ACCESS = (
    "coalesce((SELECT r.turn_allows_internet_access AND r.status IN ('queued', 'running', 'interrupted')"
    " FROM runs r WHERE r.id = conversations.active_run_id), false) AS turn_internet_access"
)
# The devices that the conversation's pending device calls wait for and that are online (DEV-005, ADR-0147).
WAITED_DEVICES_ONLINE = (
    "ARRAY(SELECT DISTINCT d.session_id::text FROM device_calls d JOIN device_connections c"
    " ON c.session_id = d.session_id AND c.closed_at IS NULL AND c.seen_at > now() - interval '2 minutes'"
    " WHERE d.conversation_id = conversations.id AND d.status = 'pending') AS waited_devices_online"
)
CONVERSATION_COLUMNS = (
    "id, title, archived_at IS NOT NULL AS archived, temporary, task_id, task_name, active_run_id, connection_id,"
    " model, reasoning,"
    " disabled_tools, disabled_skills, disabled_servers, allowed_internet_access, allowed_tools, leftovers_untrusted,"
    " base_instructions,"
    " additional_instructions, folder_id,"
    " pinned_at IS NOT NULL AS pinned, forked_from_conversation_id, forked_from_run_id, last_message_at,"
    f" pending_interrupts, approvals_expire_at, {CONVERSATION_PLAN}, created_at, updated_at, {CONVERSATION_COST},"
    f" {TURN_INTERNET_ACCESS}, {WAITED_DEVICES_ONLINE}"
)
ACTIVE_STATUSES = ("queued", "running")
# The most of a model's stated reason a failed run's error repeats (MOD-015).
REASON_CHARS = 500

type Limit = Annotated[int, Query(ge=1, le=100)]


def client_of(request: Request) -> DBOSClient:
    client = request.app.state.durable
    if not isinstance(client, DBOSClient):
        raise RuntimeError("the durable execution client is not started")
    return client


type Durable = Annotated[DBOSClient, Depends(client_of)]


def conversation_response(row: Any) -> schemas.Conversation:
    return schemas.Conversation(
        id=row.id,
        title=row.title,
        archived=row.archived,
        temporary=row.temporary,
        # The task whose firing started it, kept by name once the task is deleted (TSK-002, ADR-0106).
        task=None if row.task_name is None else schemas.ConversationTask(id=row.task_id, name=row.task_name),
        active_run_id=row.active_run_id,
        # A model whose connection was removed is no model the client can show or choose.
        model=None
        if row.connection_id is None or row.model is None
        else schemas.ModelChoiceOut(connection_id=row.connection_id, model=row.model),
        reasoning=row.reasoning,
        disabled_tools=list(row.disabled_tools),
        disabled_skills=list(row.disabled_skills),
        disabled_servers=list(row.disabled_servers),
        allowances=schemas.Allowances(
            internet_access=row.allowed_internet_access,
            turn_internet_access=row.turn_internet_access,
            tools=list(row.allowed_tools),
        ),
        base_instructions=row.base_instructions,
        additional_instructions=row.additional_instructions,
        folder_id=row.folder_id,
        pinned=row.pinned,
        forked_from=None
        if row.forked_from_conversation_id is None and row.forked_from_run_id is None
        else schemas.ForkedFrom(conversation_id=row.forked_from_conversation_id, run_id=row.forked_from_run_id),
        interrupts=interrupts(row.pending_interrupts, row.approvals_expire_at, frozenset(row.waited_devices_online)),
        plan=[schemas.PlanStep(**step) for step in plan_steps(row.plan)],
        cost=money(row.cost),
        last_message_at=row.last_message_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def encode_cursor(value: object) -> str:
    return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> Any:
    try:
        return json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
    except (binascii.Error, ValueError):
        raise errors.invalid("cursor", "invalid") from None


async def find_conversation(connection: AsyncConnection, conversation_id: uuid.UUID, *, lock: bool = False) -> Any:
    """The conversation, if the user owns it; others' are reported as not found (TEN-006)."""
    row = (
        await connection.execute(
            text(f"SELECT {CONVERSATION_COLUMNS} FROM conversations WHERE id = :id{' FOR UPDATE' if lock else ''}"),  # noqa: S608
            {"id": conversation_id},
        )
    ).one_or_none()
    if row is None:
        raise errors.not_found()
    return row


@router.post("/conversations", status_code=status.HTTP_201_CREATED, response_model=schemas.Conversation)
async def create_conversation(
    identity: Authenticated, engine: Engine, body: schemas.CreateConversationRequest | None = None
) -> schemas.Conversation:
    async with transaction(engine, identity) as connection:
        # What the request chose, or else a copy of the user's defaults (MOD-012, CNV-013).
        choice = body.model if body is not None else None
        if choice is not None and not await offered(connection, choice):
            raise errors.invalid("/model", "not_offered")
        defaults = await new_conversation(connection)
        model = choice or defaults.model
        reasoning = body.reasoning if body is not None and body.reasoning is not None else defaults.reasoning
        disabled = body.disabled_tools if body is not None and body.disabled_tools is not None else None
        servers_off = body.disabled_servers if body is not None and body.disabled_servers is not None else None
        # Internet access its user turned on for it, unless their permissions deny it (UX-042, ADR-0115).
        internet = body is not None and body.internet_access
        if internet and await _denies_internet_access(connection, identity):
            raise errors.invalid("/internet_access", "denied")
        row = (
            await connection.execute(
                text(
                    "INSERT INTO conversations (id, tenant_id, owner_id, title, connection_id, model, reasoning,"  # noqa: S608
                    " disabled_tools, disabled_servers, temporary, allowed_internet_access, last_message_at,"
                    " created_at, updated_at) VALUES (:id, :tenant_id, :owner_id, :title, :connection_id, :model,"
                    " :reasoning, :disabled_tools, :disabled_servers, :temporary, :internet, now(), now(), now())"
                    f" RETURNING {CONVERSATION_COLUMNS}"
                ),
                {
                    "id": uuid7(),
                    "tenant_id": identity.tenant_id,
                    "owner_id": identity.user_id,
                    # Untitled until named (ADR-0052).
                    "title": body.title if body is not None and body.title is not None else "",
                    "connection_id": None if model is None else model.connection_id,
                    "model": None if model is None else model.model,
                    "reasoning": reasoning,
                    "disabled_tools": defaults.disabled_tools if disabled is None else disabled,
                    "disabled_servers": defaults.disabled_servers if servers_off is None else servers_off,
                    "temporary": body is not None and body.temporary,
                    "internet": internet,
                },
            )
        ).one()
        # Other clients of the user list it at once; a temporary one is listed nowhere (API-008, CNV-011).
        if not row.temporary:
            await announce(connection, identity, event("conversation_created", conversation_id=row.id))
    return conversation_response(row)


@router.get("/conversations", response_model=schemas.ConversationPage)
async def list_conversations(
    identity: Authenticated, engine: Engine, archived: bool = False, cursor: str | None = None, limit: Limit = 50
) -> schemas.ConversationPage:
    after: tuple[datetime.datetime, uuid.UUID] | None = None
    if cursor is not None:
        decoded = decode_cursor(cursor)
        try:
            after = (datetime.datetime.fromisoformat(decoded[0]), uuid.UUID(decoded[1]))
        except (TypeError, ValueError, IndexError):
            raise errors.invalid("cursor", "invalid") from None
    async with transaction(engine, identity) as connection:
        rows = (
            await connection.execute(
                text(
                    f"SELECT {CONVERSATION_COLUMNS} FROM conversations"  # noqa: S608
                    " WHERE (archived_at IS NOT NULL) = :archived AND NOT temporary"
                    " AND (CAST(:after_time AS timestamptz) IS NULL"
                    " OR (updated_at, id) < (CAST(:after_time AS timestamptz), CAST(:after_id AS uuid)))"
                    " ORDER BY updated_at DESC, id DESC LIMIT :limit"
                ),
                {
                    "archived": archived,
                    "after_time": None if after is None else after[0],
                    "after_id": None if after is None else after[1],
                    "limit": limit + 1,
                },
            )
        ).all()
    items = [conversation_response(row) for row in rows[:limit]]
    next_cursor = None
    if len(rows) > limit:
        last = rows[limit - 1]
        next_cursor = encode_cursor([last.updated_at.isoformat(), str(last.id)])
    return schemas.ConversationPage(items=items, next_cursor=next_cursor)


@router.get("/conversations/{conversation_id}", response_model=schemas.Conversation)
async def get_conversation(conversation_id: uuid.UUID, identity: Authenticated, engine: Engine) -> schemas.Conversation:
    async with transaction(engine, identity) as connection:
        return conversation_response(await find_conversation(connection, conversation_id))


@router.patch("/conversations/{conversation_id}", response_model=schemas.Conversation)
async def update_conversation(
    conversation_id: uuid.UUID,
    body: schemas.UpdateConversationRequest,
    identity: Authenticated,
    engine: Engine,
    request: Request,
) -> schemas.Conversation:
    present = body.model_fields_set
    if not present:
        raise errors.invalid("/", "empty")
    if "model" in present and body.model is None:
        raise errors.invalid("/model", "null")
    async with transaction(engine, identity) as connection:
        conversation = await find_conversation(connection, conversation_id, lock=True)
        # A temporary conversation stays out of the list and its folders (CNV-011).
        if conversation.temporary and present & {"archived", "folder_id", "pinned"}:
            raise errors.temporary()
        if body.model is not None and not await offered(connection, body.model):
            raise errors.invalid("/model", "not_offered")
        if body.folder_id is not None and not await _owns_folder(connection, body.folder_id):
            raise errors.invalid("/folder_id", "not_a_folder")
        for name in ("pinned", "reasoning", "disabled_tools", "disabled_skills", "disabled_servers", "allowances"):
            if name in present and getattr(body, name) is None:
                raise errors.invalid(f"/{name}", "null")
        # Tools are only withdrawn here: only an answered approval request allows one (AGT-006, AGT-012). Internet
        # access is turned on or off by its user (UX-042, ADR-0115).
        allowances = body.allowances
        if allowances is not None and not set(allowances.tools) <= set(conversation.allowed_tools):
            raise errors.invalid("/allowances", "only_withdrawn")
        if (
            allowances is not None
            and allowances.internet_access
            and await _denies_internet_access(connection, identity)
        ):
            raise errors.invalid("/allowances/internet_access", "denied")
        if allowances is not None and not allowances.internet_access and conversation.active_run_id is not None:
            # Off for the turn that is going on too.
            await connection.execute(
                text("UPDATE runs SET turn_allows_internet_access = false WHERE id = :id"),
                {"id": conversation.active_run_id},
            )
        changes = {
            "title": body.title if "title" in present else None,
            "archived": body.archived if "archived" in present else None,
            "connection_id": None if body.model is None else body.model.connection_id,
            "model": None if body.model is None else body.model.model,
            "set_folder": "folder_id" in present,
            "folder_id": body.folder_id,
            "pinned": body.pinned,
            "reasoning": body.reasoning,
            "disabled_tools": body.disabled_tools,
            "disabled_skills": body.disabled_skills,
            "disabled_servers": body.disabled_servers,
            "allowed_internet_access": None if allowances is None else allowances.internet_access,
            "allowed_tools": None if allowances is None else list(allowances.tools),
            # Present and null uses the user's defaults again (CNV-014).
            "set_base": "base_instructions" in present,
            "base_instructions": body.base_instructions,
            "set_additional": "additional_instructions" in present,
            "additional_instructions": body.additional_instructions,
        }
        row = (
            await connection.execute(
                text(
                    "UPDATE conversations SET title = coalesce(:title, title),"  # noqa: S608
                    " archived_at = CASE WHEN CAST(:archived AS boolean) IS NULL THEN archived_at"
                    " WHEN CAST(:archived AS boolean) THEN coalesce(archived_at, now()) ELSE NULL END,"
                    " connection_id = coalesce(CAST(:connection_id AS uuid), connection_id),"
                    " model = coalesce(CAST(:model AS text), model),"
                    " folder_id = CASE WHEN CAST(:set_folder AS boolean) THEN CAST(:folder_id AS uuid)"
                    " ELSE folder_id END,"
                    " pinned_at = CASE WHEN CAST(:pinned AS boolean) IS NULL THEN pinned_at"
                    " WHEN CAST(:pinned AS boolean) THEN coalesce(pinned_at, now()) ELSE NULL END,"
                    " reasoning = coalesce(CAST(:reasoning AS text), reasoning),"
                    " disabled_tools = coalesce(CAST(:disabled_tools AS text[]), disabled_tools),"
                    " disabled_skills = coalesce(CAST(:disabled_skills AS text[]), disabled_skills),"
                    " disabled_servers = coalesce(CAST(:disabled_servers AS uuid[]), disabled_servers),"
                    " allowed_internet_access = coalesce(CAST(:allowed_internet_access AS boolean),"
                    " allowed_internet_access),"
                    " allowed_tools = coalesce(CAST(:allowed_tools AS text[]), allowed_tools),"
                    " base_instructions = CASE WHEN CAST(:set_base AS boolean) THEN CAST(:base_instructions AS text)"
                    " ELSE base_instructions END,"
                    " additional_instructions = CASE WHEN CAST(:set_additional AS boolean)"
                    " THEN CAST(:additional_instructions AS text) ELSE additional_instructions END, updated_at = now()"
                    f" WHERE id = :id RETURNING {CONVERSATION_COLUMNS}"
                ),
                changes | {"id": conversation_id},
            )
        ).one()
    if (
        allowances is not None
        and not allowances.internet_access
        and (conversation.allowed_internet_access or conversation.turn_internet_access)
    ):
        # Withdrawn: the conversation's sandbox loses its network at once (AGT-034, SBX-024).
        await withdraw_network(_driver(request), identity, conversation_id)
    return conversation_response(row)


@router.post("/conversations/{conversation_id}/rewind", response_model=schemas.Conversation)
async def rewind_conversation(
    conversation_id: uuid.UUID,
    body: schemas.RewindRequest,
    identity: Authenticated,
    engine: Engine,
    durable: Durable,
    request: Request,
) -> schemas.Conversation:
    """Make a run the last of the conversation, deleting the runs after it (CNV-004, ADR-0068).

    Deleting untrusted content marks the conversation and withdraws its allowances: its task list and its
    workspace may still carry that content (ADR-0123).
    """
    untrusted = False
    async with transaction(engine, identity) as connection:
        await find_conversation(connection, conversation_id, lock=True)
        await _refuse_while_active(connection, conversation_id)
        await _refuse_while_stopping(connection, conversation_id)
        pending = (
            await connection.execute(
                text("SELECT pending_interrupts IS NOT NULL FROM conversations WHERE id = :id"), {"id": conversation_id}
            )
        ).scalar_one()
        if pending:
            raise errors.interrupt_pending()
        if body.run_id is not None:
            owned = (
                await connection.execute(
                    text("SELECT 1 FROM runs WHERE id = :run AND conversation_id = :conversation"),
                    {"run": body.run_id, "conversation": conversation_id},
                )
            ).one_or_none()
            if owned is None:
                raise errors.invalid("/run_id", "not_in_conversation")
        # The first run after the kept one; its descendants follow by cascade.
        following = (
            await connection.execute(
                text(
                    "SELECT id FROM runs WHERE conversation_id = :conversation"
                    " AND parent_run_id IS NOT DISTINCT FROM CAST(:run AS uuid)"
                ),
                {"conversation": conversation_id, "run": body.run_id},
            )
        ).one_or_none()
        if following is not None:
            deleted = [
                str(row.id)
                for row in await connection.execute(
                    text(
                        "WITH RECURSIVE chain AS (SELECT id FROM runs WHERE id = :first"
                        " UNION ALL SELECT r.id FROM runs r JOIN chain c ON r.parent_run_id = c.id)"
                        " SELECT id FROM chain"
                    ),
                    {"first": following.id},
                )
            ]
            untrusted = await runs_hold_untrusted_content(connection, [uuid.UUID(run_id) for run_id in deleted])
            # The workflows hold the runs' content without row-level security, so
            # they go first; their IDs come from the row-level-secured runs (TEN-009).
            await durable.delete_workflows_async(deleted)
            # Messages follow by cascade; ledger entries are detached (ADR-0042).
            await connection.execute(text("DELETE FROM runs WHERE id = :id"), {"id": following.id})
        row = (
            await connection.execute(
                text(
                    "UPDATE conversations SET active_run_id = CAST(:run AS uuid), updated_at = now(),"  # noqa: S608
                    " leftovers_untrusted = leftovers_untrusted OR :untrusted,"
                    " allowed_internet_access = allowed_internet_access AND NOT :untrusted,"
                    " allowed_tools = CASE WHEN :untrusted THEN '{}' ELSE allowed_tools END"
                    f" WHERE id = :id RETURNING {CONVERSATION_COLUMNS}"
                ),
                {"run": body.run_id, "id": conversation_id, "untrusted": untrusted},
            )
        ).one()
    if untrusted:
        # The allowances go with what may have asked for them: the sandbox loses its network at once (AGT-034).
        await withdraw_network(_driver(request), identity, conversation_id)
    return conversation_response(row)


async def runs_hold_untrusted_content(connection: AsyncConnection, run_ids: Sequence[uuid.UUID]) -> bool:
    """Whether the messages of any of the runs hold untrusted content (AGT-003)."""
    stored = await stored_messages(connection, run_ids)
    return any(
        has_untrusted_content(ModelMessagesTypeAdapter.validate_python(messages)) for messages in stored.values()
    )


async def _owns_folder(connection: AsyncConnection, folder_id: uuid.UUID) -> bool:
    """Whether the folder is the user's; row-level security hides the others' (TEN-006)."""
    row = (await connection.execute(text("SELECT 1 FROM folders WHERE id = :id"), {"id": folder_id})).one_or_none()
    return row is not None


@router.post(
    "/conversations/{conversation_id}/fork", status_code=status.HTTP_201_CREATED, response_model=schemas.Conversation
)
async def fork_conversation(
    conversation_id: uuid.UUID, body: schemas.ForkRequest, identity: Authenticated, engine: Engine, request: Request
) -> schemas.Conversation:
    """A new conversation with copies of the runs up to `run_id`, in the same folder (CNV-005, ADR-0073).

    Its workspace starts as a copy of this conversation's (SBX-010, ADR-0078); when the copy fails, there is no fork.
    """
    async with transaction(engine, identity) as connection:
        original = await find_conversation(connection, conversation_id, lock=True)
        if original.temporary:
            raise errors.temporary()
        if original.pending_interrupts is not None:
            raise errors.interrupt_pending()
        await _refuse_while_active(connection, conversation_id)
        path = await path_runs(connection, conversation_id, body.run_id)
        if not path:
            raise errors.invalid("/run_id", "not_in_conversation")
        fork_id = uuid7()
        new_ids = {run.id: uuid7() for run in path}
        await connection.execute(
            text(
                "INSERT INTO conversations (id, tenant_id, owner_id, title, connection_id, model, reasoning,"
                " disabled_tools, disabled_skills, disabled_servers, base_instructions, additional_instructions,"
                " folder_id, forked_from_conversation_id, forked_from_run_id, active_run_id, last_message_at,"
                " created_at, updated_at) SELECT :fork, tenant_id, owner_id, title, connection_id, model, reasoning,"
                " disabled_tools, disabled_skills, disabled_servers, base_instructions,"
                " additional_instructions, folder_id, id, :run, NULL, now(), now(), now() FROM conversations"
                " WHERE id = :id"
            ),
            {"fork": fork_id, "run": body.run_id, "id": conversation_id},
        )
        # In path order, so that each copy's parent exists (ADR-0068).
        for run in path:
            await connection.execute(
                text(
                    "INSERT INTO runs (id, tenant_id, owner_id, conversation_id, parent_run_id, kind, status,"
                    " error_code, connection_id, model_provider, model_name, last_event_seq, created_at, started_at,"
                    " finished_at) SELECT :new, tenant_id, owner_id, :fork, CAST(:parent AS uuid), kind, status,"
                    " error_code, connection_id, model_provider, model_name, last_event_seq, created_at, started_at,"
                    " finished_at FROM runs WHERE id = :old"
                ),
                {
                    "new": new_ids[run.id],
                    "fork": fork_id,
                    "parent": None if run.parent_run_id is None else new_ids[run.parent_run_id],
                    "old": run.id,
                },
            )
            for table, columns in (
                ("conversation_messages", "seq, tenant_id, owner_id, message, text, created_at"),
                ("compaction_checkpoints", "tenant_id, owner_id, messages, created_at"),
            ):
                await connection.execute(
                    text(
                        f"INSERT INTO {table} (run_id, conversation_id, {columns})"  # noqa: S608
                        f" SELECT :new, :fork, {columns} FROM {table} WHERE run_id = :old"
                    ),
                    {"new": new_ids[run.id], "fork": fork_id, "old": run.id},
                )
        await copy_plan(connection, conversation_id, fork_id)
        # It copies the workspace as it is now: untrusted when anything of its conversation is (ADR-0123).
        everything = [
            row.id
            for row in await connection.execute(
                text("SELECT id FROM runs WHERE conversation_id = :id"), {"id": conversation_id}
            )
        ]
        untrusted = original.leftovers_untrusted or await runs_hold_untrusted_content(connection, everything)
        row = (
            await connection.execute(
                text(
                    "UPDATE conversations SET active_run_id = :last, leftovers_untrusted = :untrusted"  # noqa: S608
                    f" WHERE id = :fork RETURNING {CONVERSATION_COLUMNS}"
                ),
                {"last": new_ids[path[-1].id], "fork": fork_id, "untrusted": untrusted},
            )
        ).one()
        await announce(connection, identity, event("conversation_created", conversation_id=fork_id))
    # The copy takes as long as the workspace is large: after the transaction, so that it holds no connection
    # meanwhile; without the copy there is no fork (CNV-005, ADR-0132).
    source = {"from_conversation_id": str(conversation_id)}
    try:
        await workspace_request(_driver(request), identity, fork_id, "POST", source)
    except BaseException:
        async with transaction(engine, identity) as connection:
            await connection.execute(text("DELETE FROM conversations WHERE id = :id"), {"id": fork_id})
        raise
    return conversation_response(row)


async def _denies_internet_access(connection: AsyncConnection, identity: Identity) -> bool:
    """Whether the user's permissions deny internet access (AGT-034, ADR-0113)."""
    # Imported here: the permissions' routes use this module's cursors.
    from sibillo_server.permissions import permissions_of

    return denies_internet_access(await permissions_of(connection, identity.user_id))


def _driver(request: Request) -> SandboxDriver:
    configuration = request.app.state.configuration
    return SandboxDriver(configuration.sandboxd_url, configuration.sandboxd_token)


async def _refuse_while_stopping(connection: AsyncConnection, conversation_id: uuid.UUID) -> None:
    """Refused while a cancelled run's workflow is still ending, which its worker records as it ends: what the run
    does now must not outlive a rewind or a deletion (CNV-004, ADR-0132)."""
    stopping = (
        await connection.execute(
            text(
                "SELECT 1 FROM runs WHERE conversation_id = :id AND status = 'cancelled' AND finished_at IS NULL"
                " LIMIT 1"
            ),
            {"id": conversation_id},
        )
    ).one_or_none()
    if stopping is not None:
        raise errors.ApiError(409, "run.in_progress", "Run in progress")


async def _refuse_while_active(connection: AsyncConnection, conversation_id: uuid.UUID) -> None:
    active = (
        await connection.execute(
            text("SELECT 1 FROM runs WHERE conversation_id = :id AND status IN ('queued', 'running') LIMIT 1"),
            {"id": conversation_id},
        )
    ).one_or_none()
    if active is not None:
        raise errors.ApiError(409, "run.in_progress", "Run in progress")


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def delete_conversation(
    conversation_id: uuid.UUID, identity: Authenticated, engine: Engine, durable: Durable, request: Request
) -> Response:
    async with transaction(engine, identity) as connection:
        await find_conversation(connection, conversation_id, lock=True)
        await _refuse_while_active(connection, conversation_id)
        await _refuse_while_stopping(connection, conversation_id)
        await delete_everything(connection, durable.delete_workflows_async, _driver(request), identity, conversation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def delete_everything(
    connection: AsyncConnection,
    delete_workflows: Callable[[list[str]], Awaitable[None]],
    driver: SandboxDriver,
    identity: Identity,
    conversation_id: uuid.UUID,
) -> None:
    """Delete a conversation the user owns, with its workflows and its workspace, in the caller's transaction."""
    runs = await connection.execute(text("SELECT id FROM runs WHERE conversation_id = :id"), {"id": conversation_id})
    run_ids = [str(row.id) for row in runs]
    # The workflows hold the runs' content without row-level security, so
    # they go first; their IDs come from the row-level-secured runs (TEN-009).
    if run_ids:
        await delete_workflows(run_ids)
    # Its workspace goes with it; when it cannot, nothing is deleted (SBX-010, ADR-0078).
    await workspace_request(driver, identity, conversation_id, "DELETE")
    # Messages and runs follow by cascade; ledger entries are detached (ADR-0042).
    await connection.execute(text("DELETE FROM conversations WHERE id = :id"), {"id": conversation_id})


async def path_runs(connection: AsyncConnection, conversation_id: uuid.UUID, last_run_id: uuid.UUID) -> list[Any]:
    """The runs from the first run of the conversation to `last_run_id`, in path order (ADR-0037)."""
    return list(
        (
            await connection.execute(
                text(
                    "WITH RECURSIVE path AS ("
                    " SELECT id, parent_run_id, kind, status, error_code, 0 AS depth FROM runs"
                    " WHERE id = :last AND conversation_id = :conversation"
                    " UNION ALL"
                    " SELECT r.id, r.parent_run_id, r.kind, r.status, r.error_code, p.depth + 1"
                    " FROM runs r JOIN path p ON r.id = p.parent_run_id"
                    ") SELECT id, parent_run_id, kind, status, error_code FROM path ORDER BY depth DESC"
                ),
                {"last": last_run_id, "conversation": conversation_id},
            )
        ).all()
    )


async def stored_messages(connection: AsyncConnection, run_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, list[Any]]:
    """The stored Pydantic AI messages of each run, in order."""
    rows = (
        await connection.execute(
            text("SELECT run_id, message FROM conversation_messages WHERE run_id = ANY(:ids) ORDER BY run_id, seq"),
            {"ids": list(run_ids)},
        )
    ).all()
    by_run: dict[uuid.UUID, list[Any]] = {run_id: [] for run_id in run_ids}
    for row in rows:
        by_run[row.run_id].append(row.message)
    return by_run


def run_error(run: Any, messages: Sequence[Any]) -> schemas.RunError | None:
    """Why a run failed, with the reason its stored answer keeps, such as a refusal's (UX-014, MOD-015)."""
    if run.status != "failed":
        return None
    reason: str | None = None
    for raw in reversed(messages):
        message = cast(dict[str, Any], raw) if isinstance(raw, dict) else {}
        details = message.get("provider_details")
        if message.get("kind") == "response" and isinstance(details, dict):
            found = cast(dict[str, Any], details).get("refusal") or cast(dict[str, Any], details).get("block_reason")
            if isinstance(found, str) and found:
                reason = found[:REASON_CHARS]
                break
    return schemas.RunError(code=run.error_code or "internal.error", reason=reason)


# The label of the part of a user's message that lists its attachments, as the worker writes it.
ATTACHMENTS_ORIGIN = "sibillo.attachments"


def _attached(messages: Sequence[Any]) -> tuple[str, list[dict[str, Any]]] | None:
    """The user's own text and their attachments, when the run's message has any (CNV-017)."""
    for raw in messages:
        message = cast(dict[str, Any], raw) if isinstance(raw, dict) else {}
        if message.get("kind") != "request":
            continue
        for part in cast(list[dict[str, Any]], message.get("parts") or []):
            content = part.get("content")
            if part.get("part_kind") != "user-prompt" or not isinstance(content, list):
                continue
            items = cast(list[Any], content)
            texts = [item for item in items if isinstance(item, str)]
            for item in items:
                found = cast(dict[str, Any], item).get("metadata") if isinstance(item, dict) else None
                metadata = cast(dict[str, Any], found) if isinstance(found, dict) else {}
                if metadata.get("origin") == ATTACHMENTS_ORIGIN:
                    files = cast(list[dict[str, Any]], metadata.get("attachments") or [])
                    return "".join(texts), [{"path": f["path"], "size_bytes": f["size"]} for f in files]
    return None


async def run_approvals(
    connection: AsyncConnection, run_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[schemas.RunApproval]]:
    """How the calls of each run that needed approval, or were refused, were decided (UX-023, ADR-0090)."""
    rows = (
        await connection.execute(
            text(
                "SELECT run_id, tool_call_id, outcome, scope, reason FROM audit_events"
                " WHERE run_id = ANY(:ids) AND (reason IS NOT NULL OR outcome IN ('allowed', 'refused'))"
                " ORDER BY created_at, id"
            ),
            {"ids": list(run_ids)},
        )
    ).all()
    by_run: dict[uuid.UUID, list[schemas.RunApproval]] = {}
    for row in rows:
        by_run.setdefault(row.run_id, []).append(
            schemas.RunApproval(tool_call_id=row.tool_call_id, outcome=row.outcome, scope=row.scope, reason=row.reason)
        )
    return by_run


def message_id(run_id: uuid.UUID, position: int) -> uuid.UUID:
    """The ID of a run's message in history, from the run and its position in it (API-003)."""
    return uuid.uuid5(run_id, f"message-{position}")


def _durations(model_messages: Sequence[ModelMessage]) -> dict[str, int]:
    """How long each measured call took, by its call's ID."""
    found: dict[str, int] = {}
    for message in model_messages:
        if isinstance(message, ModelRequest):
            for part in message.parts:
                if isinstance(part, ToolReturnPart) and (duration := duration_of(part)) is not None:
                    found[part.tool_call_id] = duration
    return found


@router.get("/conversations/{conversation_id}/messages", response_model=schemas.MessagePage)
async def list_messages(
    conversation_id: uuid.UUID,
    identity: Authenticated,
    engine: Engine,
    cursor: str | None = None,
    limit: Limit = 50,
) -> schemas.MessagePage:
    start = 0 if cursor is None else decode_cursor(cursor)
    if not isinstance(start, int) or start < 0:
        raise errors.invalid("cursor", "invalid")
    async with transaction(engine, identity) as connection:
        conversation = await find_conversation(connection, conversation_id)
        last = conversation.active_run_id
        if last is None:
            return schemas.MessagePage(items=[], runs=[], next_cursor=None)
        path = await path_runs(connection, conversation_id, last)
        if not path:
            raise errors.not_found()
        stored = await stored_messages(connection, [run.id for run in path])
        costs = await run_costs(connection, [run.id for run in path])
        decided = await run_approvals(connection, [run.id for run in path])
    flattened: list[tuple[Any, dict[str, Any]]] = []
    for run in path:
        model_messages = ModelMessagesTypeAdapter.validate_python(stored[run.id])
        attached = _attached(stored[run.id])
        durations = _durations(model_messages)
        for position, message in enumerate(AGUIAdapter.dump_messages(model_messages)):
            dumped = message.model_dump(mode="json", by_alias=True, exclude_none=True)
            if dumped.get("role") == "tool" and (duration := durations.get(str(dumped.get("toolCallId")))) is not None:
                # How long the call took, as the worker measured it (UX-043, ADR-0140).
                dumped["duration_ms"] = duration
            if attached is not None and dumped.get("role") == "user":
                # What the user wrote, and the files attached to it, apart (CNV-017).
                dumped["content"], dumped["attachments"] = attached
                attached = None
            # The same ID on every read.
            dumped["id"] = str(message_id(run.id, position))
            flattened.append((run, dumped))
    page = flattened[start : start + limit]
    runs: list[schemas.PathRun] = []
    for run, message in page:
        if not runs or runs[-1].run_id != run.id:
            runs.append(
                schemas.PathRun(
                    run_id=run.id,
                    parent_run_id=run.parent_run_id,
                    kind=run.kind,
                    message_ids=[],
                    cost=costs[run.id],
                    error=run_error(run, stored[run.id]),
                    approvals=decided.get(run.id, []),
                )
            )
        runs[-1].message_ids.append(str(message["id"]))
    next_cursor = encode_cursor(start + limit) if start + limit < len(flattened) else None
    return schemas.MessagePage(items=[message for _, message in page], runs=runs, next_cursor=next_cursor)
