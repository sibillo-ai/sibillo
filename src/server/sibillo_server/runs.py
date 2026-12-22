"""Runs: starting them, following their events, stopping them (API-004, AGT-009, CNV-003).

The API never executes a run: it records it, enqueues its durable workflow
for a worker, and streams the AG-UI events the workflow writes, as
Server-Sent Events whose `id` is the sequence number (ADR-0032, ADR-0034).
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncGenerator, AsyncIterator
from typing import Annotated, Any, cast
from urllib.parse import urlsplit

from dbos import DBOSClient
from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from sibillo_server import budgets, egress, errors, schemas
from sibillo_server.approvals import record
from sibillo_server.auth import Authenticated, Engine
from sibillo_server.changes import HEARTBEAT_SECONDS, announce, event
from sibillo_server.connections import allowed, default_model
from sibillo_server.conversations import Durable, find_conversation
from sibillo_server.database import UNIQUE_VIOLATION, Identity, sqlstate, transaction
from sibillo_server.device_runs import arrived_results, give_up
from sibillo_server.durable import APPLICATION_VERSION, EVENTS_STREAM, RUN_QUEUE, RUN_WORKFLOW
from sibillo_server.notifications import add_follower, following
from sibillo_server.questions import Answers, answer
from sibillo_server.sandbox import SandboxDriver, stop_conversation_sandbox
from sibillo_server.settings import new_conversation
from sibillo_server.tasks import finish_firing
from sibillo_server.workflow_input import RunWorkflowInput
from sibillo_server.workspace import attachment_entries

router = APIRouter()

RUN_COLUMNS = (
    "id, conversation_id, parent_run_id, kind, status, error_code, connection_id, model_provider, model_name,"
    " last_event_seq, created_at, started_at, finished_at"
)
FINAL_STATUSES = frozenset({"completed", "failed", "cancelled", "interrupted"})
TERMINAL_EVENTS = frozenset({"RUN_FINISHED", "RUN_ERROR"})
SSE_MEDIA_TYPE = "text/event-stream"


def run_response(row: Any) -> schemas.Run:
    model = None
    if row.model_provider is not None and row.model_name is not None:
        model = schemas.ModelRef(connection_id=row.connection_id, provider=row.model_provider, model=row.model_name)
    return schemas.Run(
        id=row.id,
        conversation_id=row.conversation_id,
        parent_run_id=row.parent_run_id,
        kind=row.kind,
        status=row.status,
        error_code=row.error_code,
        model=model,
        last_event_seq=row.last_event_seq or 0,
        created_at=row.created_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
    )


async def find_run(connection: AsyncConnection, run_id: uuid.UUID) -> Any:
    """The run, if the user owns it; others' are reported as not found (TEN-006)."""
    row = (
        await connection.execute(text(f"SELECT {RUN_COLUMNS} FROM runs WHERE id = :id"), {"id": run_id})  # noqa: S608
    ).one_or_none()
    if row is None:
        raise errors.not_found()
    return row


def _user_text(run_input: schemas.RunInput) -> str:
    """The text of the last message, which must come from the user (ADR-0031)."""
    if not run_input.messages:
        raise errors.invalid("/messages", "empty")
    last = run_input.messages[-1]
    if last.role != "user":
        raise errors.invalid(f"/messages/{len(run_input.messages) - 1}/role", "must_be_user")
    content: Any = last.content
    if isinstance(content, list):
        texts: list[str] = []
        for part in cast(list[Any], content):
            if isinstance(part, dict):
                item = cast(dict[str, Any], part)
                if item.get("type") == "text":
                    texts.append(str(item.get("text", "")))
        content = "".join(texts)
    if not isinstance(content, str) or not content:
        raise errors.invalid(f"/messages/{len(run_input.messages) - 1}/content", "must_be_text")
    return content


def _sse(seq: int, event: dict[str, Any]) -> str:
    return f"id: {seq}\nevent: {event.get('type', '')}\ndata: {json.dumps(event, separators=(',', ':'))}\n\n"


async def _workflow_exists(durable: DBOSClient, run_id: uuid.UUID) -> bool:
    return bool(await durable.list_workflows_async(workflow_ids=[str(run_id)]))


async def stream_events(
    durable: DBOSClient, engine: AsyncEngine, identity: Identity, run_id: uuid.UUID, after: int
) -> AsyncIterator[str]:
    """The run's events after sequence number `after`, following the run until it ends."""
    seq = 0
    last_type = None
    async for value in durable.read_stream_async(str(run_id), EVENTS_STREAM):
        seq += 1
        event: dict[str, Any] = value
        last_type = event.get("type")
        if seq > after:
            yield _sse(seq, event)
    if last_type in TERMINAL_EVENTS:
        return
    # A stopped workflow, or one that ended without its last event, still ends
    # its stream visibly (CNV-003, AGT-010).
    async with transaction(engine, identity) as connection:
        run = await find_run(connection, run_id)
    if run.status in FINAL_STATUSES and seq + 1 > after:
        code = "run.cancelled" if run.status == "cancelled" else (run.error_code or "run.worker_lost")
        yield _sse(seq + 1, {"type": "RUN_ERROR", "message": code, "code": code})


async def kept_open(events: AsyncIterator[str], every: float = HEARTBEAT_SECONDS) -> AsyncGenerator[str]:
    """`events`, with a comment after each `every` seconds without one, so that no proxy between here and the
    client closes a stream that is only waiting for the model (API-004, ADR-0169)."""
    following_event: asyncio.Future[str] | None = None
    try:
        while True:
            if following_event is None:
                following_event = asyncio.ensure_future(anext(events))
            await asyncio.wait({following_event}, timeout=every)
            if not following_event.done():
                yield ": keep-alive\n\n"
                continue
            arrived, following_event = following_event, None
            try:
                part = arrived.result()
            except StopAsyncIteration:
                return
            yield part
    finally:
        if following_event is not None:
            following_event.cancel()
            await asyncio.wait({following_event})
        if isinstance(events, AsyncGenerator):
            await events.aclose()


def _streaming(
    durable: DBOSClient, engine: AsyncEngine, identity: Identity, run_id: uuid.UUID, after: int, follower: uuid.UUID
) -> StreamingResponse:
    """The run's events, for a client that follows the run while it reads them (UX-004, ADR-0101)."""
    return StreamingResponse(
        kept_open(following(stream_events(durable, engine, identity, run_id, after), engine, identity, follower)),
        media_type=SSE_MEDIA_TYPE,
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


async def _instructions(connection: AsyncConnection, conversation: Any) -> tuple[str | None, str | None, str | None]:
    """The conversation's own instructions, or else its user's defaults as they are now, and the user's
    preferred language as it is now (CNV-014, I18N-003, ADR-0081, ADR-0103)."""
    defaults = (
        await connection.execute(text("SELECT base_instructions, additional_instructions, language FROM user_settings"))
    ).one_or_none()
    base = conversation.base_instructions
    additional = conversation.additional_instructions
    if defaults is None:
        return base, additional, None
    base = defaults.base_instructions if base is None else base
    additional = defaults.additional_instructions if additional is None else additional
    return base, additional, defaults.language


async def _run_model(connection: AsyncConnection, conversation: Any, *, budget: bool = True) -> Any:
    """The connection and model that answer the conversation's next run (MOD-012, ADR-0069).

    A conversation created before there was a default model takes the user's
    or the tenant's default now (CNV-013). A model no longer offered is
    never replaced by another one.
    """
    if conversation.connection_id is None and conversation.model is None:
        default = (await new_conversation(connection)).model
        if default is None:
            # The tenant's default, refused by the user's data egress policy, says why (MOD-003, ADR-0091).
            tenant_default = await default_model(connection)
            if tenant_default is not None and not await allowed(connection, tenant_default):
                raise egress.refused()
            raise errors.ApiError(409, "model.unavailable", "No default model")
        await connection.execute(
            text("UPDATE conversations SET connection_id = :connection, model = :model WHERE id = :id"),
            {"connection": default.connection_id, "model": default.model, "id": conversation.id},
        )
        choice = (default.connection_id, default.model)
    elif conversation.connection_id is None:
        raise errors.ApiError(409, "model.unavailable", "The conversation's model is no longer offered")
    else:
        choice = (conversation.connection_id, conversation.model)
    row = (
        await connection.execute(
            text(
                "SELECT c.id, c.base_url, c.location, m.model FROM connections c"
                " JOIN connection_models m ON m.connection_id = c.id"
                " WHERE c.id = :connection AND m.model = :model"
            ),
            {"connection": choice[0], "model": choice[1]},
        )
    ).one_or_none()
    if row is None:
        raise errors.ApiError(409, "model.unavailable", "The conversation's model is no longer offered")
    # Refused before anything is sent, and never replaced by another model (MOD-003, ADR-0091); so is a run
    # whose budget for its kind of model is used up (MOD-004, ADR-0145).
    if not await egress.allows(connection, row.location):
        raise egress.refused()
    if budget:
        await budgets.refuse(connection, row.location)
    return row


async def create_run(
    connection: AsyncConnection,
    identity: Identity,
    conversation: Any,
    *,
    run_id: uuid.UUID,
    answers: Answers | None,
    user_text: str = "",
    attachments: list[dict[str, Any]] | None = None,
    voice: str | None = None,
    expired: bool = False,
    budget: bool = True,
) -> RunWorkflowInput:
    """Record a run that continues the conversation, in the caller's transaction: its workflow's input.

    A run with `answers` answers the pending interrupt: what the user allowed is kept with the
    conversation or the turn, and each call they denied, or that expired, is audited (ADR-0090).
    """
    parent = conversation.active_run_id
    # `budget` false for a task's run, which then fails on its budget in its conversation, for its user to see,
    # rather than start nothing at all (MOD-004, ADR-0145).
    model = await _run_model(connection, conversation, budget=budget)
    base, additional, language = await _instructions(connection, conversation)
    resuming = answers is not None
    # Internet access for the turn, and whether it was denied in the turn (AGT-034, ADR-0113).
    turn = denied = False
    # A run that resumes a task's first turn follows its grants too (TSK-004, ADR-0106).
    task_grants = False
    # A message of the user starts a new turn, also when it answers the requests (CNV-021, ADR-0090).
    if resuming and parent is not None and not user_text:
        inherited = (
            await connection.execute(
                text(
                    "SELECT turn_allows_internet_access, turn_denied_internet_access, task_grants FROM runs"
                    " WHERE id = :id"
                ),
                {"id": parent},
            )
        ).one_or_none()
        if inherited is not None:
            turn, denied = bool(inherited.turn_allows_internet_access), bool(inherited.turn_denied_internet_access)
            task_grants = bool(inherited.task_grants)
    approvals: dict[str, Any] = {}
    for decision in answers.approvals if answers is not None else []:
        approvals[decision.tool_call_id] = {
            "approved": decision.approved,
            "scope": decision.scope,
            "reason": decision.reason,
            "expired": expired,
            "tool": decision.tool,
            "skill_digest": decision.skill_digest,
        }
        internet = decision.reason == "internet_access"
        if internet and not decision.approved:
            denied = True
        if decision.scope == "turn":
            turn = True
        elif decision.scope == "conversation":
            await connection.execute(
                text(
                    "UPDATE conversations SET allowed_internet_access = allowed_internet_access OR :internet,"
                    " allowed_tools = CASE WHEN :internet OR :tool = ANY(allowed_tools) THEN allowed_tools"
                    " ELSE array_append(allowed_tools, CAST(:tool AS text)) END WHERE id = :id"
                ),
                {"internet": internet, "tool": decision.tool, "id": conversation.id},
            )
        if not decision.approved and parent is not None:
            # The call never runs: its audit event is written now, for the run that made it (AGT-008).
            await record(
                connection,
                identity,
                conversation_id=conversation.id,
                run_id=parent,
                tool_call_id=decision.tool_call_id,
                tool=decision.tool,
                outcome="expired" if expired else "denied",
                reason=decision.reason,
            )
    await connection.execute(
        text(
            "INSERT INTO runs (id, tenant_id, owner_id, conversation_id, parent_run_id, kind, status,"
            " turn_allows_internet_access, turn_denied_internet_access, task_grants, connection_id, model_provider,"
            " model_name, last_event_seq, created_at) VALUES (:id, :tenant_id, :owner_id, :conversation, :parent,"
            " :kind, 'queued', :turn, :denied, :task_grants, :connection, :provider, :model, 0, now())"
        ),
        {
            "kind": "resume" if resuming else "message",
            "id": run_id,
            "tenant_id": identity.tenant_id,
            "owner_id": identity.user_id,
            "conversation": conversation.id,
            "parent": parent,
            "turn": turn,
            "denied": denied,
            "task_grants": task_grants,
            "connection": model.id,
            "provider": urlsplit(str(model.base_url)).netloc,
            "model": model.model,
        },
    )
    await connection.execute(
        text(
            "UPDATE conversations SET active_run_id = :run, pending_interrupts = NULL, approvals_expire_at = NULL,"
            " last_message_at = now(), updated_at = now() WHERE id = :id"
        ),
        {"run": run_id, "id": conversation.id},
    )
    return RunWorkflowInput(
        tenant_id=str(identity.tenant_id),
        user_id=str(identity.user_id),
        conversation_id=str(conversation.id),
        run_id=str(run_id),
        parent_run_id=None if parent is None else str(parent),
        user_text=user_text,
        connection_id=str(model.id),
        model=model.model,
        attachments=attachments or [],
        reasoning=conversation.reasoning,
        disabled_tools=list(conversation.disabled_tools),
        disabled_skills=list(conversation.disabled_skills),
        disabled_servers=[str(server) for server in conversation.disabled_servers],
        base_instructions=base,
        additional_instructions=additional,
        language=language,
        temporary=conversation.temporary,
        answers=None if answers is None else answers.calls,
        approvals=approvals,
        voice=voice,
    )


async def enqueue(durable: DBOSClient, workflow_input: RunWorkflowInput) -> None:
    """Queue the run's durable workflow for a worker: one run at a time per conversation (ADR-0034)."""
    await durable.enqueue_async(
        {
            "queue_name": RUN_QUEUE,
            "workflow_name": RUN_WORKFLOW,
            "workflow_id": workflow_input.run_id,
            "queue_partition_key": workflow_input.conversation_id,
            "app_version": APPLICATION_VERSION,
        },
        workflow_input.to_json(),
    )


async def fail_unqueued(engine: AsyncEngine, identity: Identity, run_id: uuid.UUID) -> None:
    """A run that never starts must not block its conversation, or its task (AGT-010, TSK-009)."""
    async with transaction(engine, identity) as connection:
        conversation = (
            await connection.execute(
                text(
                    "UPDATE runs SET status = 'failed', error_code = 'internal.error', finished_at = now()"
                    " WHERE id = :id AND status = 'queued' RETURNING conversation_id"
                ),
                {"id": run_id},
            )
        ).scalar_one_or_none()
        if conversation is not None:
            await connection.execute(
                text(
                    "UPDATE task_firings SET status = 'done', finished_at = now(), event = NULL"
                    " WHERE conversation_id = :id AND status = 'running'"
                ),
                {"id": conversation},
            )
            await announce(connection, identity, event("run_finished", conversation_id=conversation, run_id=run_id))


@router.post("/conversations/{conversation_id}/runs")
async def start_run(
    conversation_id: uuid.UUID,
    body: schemas.RunInput,
    identity: Authenticated,
    engine: Engine,
    durable: Durable,
    request: Request,
) -> StreamingResponse:
    if body.thread_id != conversation_id:
        raise errors.invalid("/threadId", "must_match_conversation")
    # A run that answers the pending questions and approvals continues the run that asked (ADR-0033, ADR-0083).
    resuming = body.resume is not None
    # It may carry a message of the user, which declines every request (CNV-021, ADR-0160).
    with_message = not resuming or bool(body.messages)
    user_text = _user_text(body) if with_message else ""
    if resuming and with_message and any(entry.get("status") != "cancelled" for entry in body.resume or []):
        raise errors.ApiError(422, "approval.invalid", "A message comes only with every request declined")
    attachments: list[dict[str, Any]] = []
    if body.attachments and with_message:
        async with transaction(engine, identity) as connection:
            await find_conversation(connection, conversation_id)
        attachments = await attachment_entries(request, identity, conversation_id, body.attachments)
    try:
        async with transaction(engine, identity) as connection:
            conversation = await find_conversation(connection, conversation_id, lock=True)
            existing = (
                await connection.execute(
                    text("SELECT 1 FROM runs WHERE id = :id AND conversation_id = :conversation"),
                    {"id": body.run_id, "conversation": conversation_id},
                )
            ).one_or_none()
            if existing is not None:
                # A retried request: the same run's stream, from the beginning.
                follower = await add_follower(connection, identity, body.run_id)
                return _streaming(durable, engine, identity, body.run_id, 0, follower)
            active = (
                await connection.execute(
                    text("SELECT 1 FROM runs WHERE conversation_id = :id AND status IN ('queued', 'running')"),
                    {"id": conversation_id},
                )
            ).one_or_none()
            if active is not None:
                raise errors.ApiError(409, "run.in_progress", "Run in progress")
            answers: Answers | None = None
            if resuming:
                # A call that waits for a device is answered by what the device gave, if it did (DEV-005).
                arrived = await arrived_results(connection, conversation.active_run_id)
                answers = answer(
                    conversation.pending_interrupts, body.resume or [], conversation.approvals_expire_at, arrived
                )
                await give_up(connection, conversation.active_run_id, answers.given_up)
            elif conversation.pending_interrupts is not None:
                raise errors.interrupt_pending()
            # A conversation never branches: a run continues the active run (ADR-0068).
            if body.parent_run_id is not None and body.parent_run_id != conversation.active_run_id:
                raise errors.conflict()
            workflow_input = await create_run(
                connection,
                identity,
                conversation,
                run_id=body.run_id,
                answers=answers,
                user_text=user_text,
                attachments=attachments,
                voice=body.voice,
            )
            # The client follows the run from before it is queued, so that a quick run notifies nobody.
            follower = await add_follower(connection, identity, body.run_id)
    except DBAPIError as error:
        if sqlstate(error) == UNIQUE_VIOLATION:
            # The run ID is taken by a run the user cannot see, or another run started meanwhile.
            raise errors.conflict() from None
        raise
    try:
        await enqueue(durable, workflow_input)
    except Exception:
        await fail_unqueued(engine, identity, body.run_id)
        raise
    return _streaming(durable, engine, identity, body.run_id, 0, follower)


@router.get("/runs/{run_id}", response_model=schemas.Run)
async def get_run(run_id: uuid.UUID, identity: Authenticated, engine: Engine) -> schemas.Run:
    async with transaction(engine, identity) as connection:
        return run_response(await find_run(connection, run_id))


@router.post("/runs/{run_id}/cancel", response_model=schemas.Run)
async def cancel_run(
    run_id: uuid.UUID, identity: Authenticated, engine: Engine, durable: Durable, request: Request
) -> schemas.Run:
    async with transaction(engine, identity) as connection:
        run = await find_run(connection, run_id)
    if run.status in FINAL_STATUSES:
        return run_response(run)
    # Marked cancelled before its workflow is, so that a workflow which ends at once finds the mark when its worker
    # records that it ended: the other way round, that record found nothing and the rewind waited for ever (ADR-0132).
    async with transaction(engine, identity) as connection:
        stopped = await connection.execute(
            text(
                # A run that had started has finished once its workflow ended, which its worker records: until
                # then a rewind waits (ADR-0132).
                "UPDATE runs SET status = 'cancelled',"
                " finished_at = CASE WHEN status = 'queued' THEN now() ELSE NULL END"
                " WHERE id = :id AND status IN ('queued', 'running')"
            ),
            {"id": run_id},
        )
        cancelled = await find_run(connection, run_id)
        if stopped.rowcount == 1:
            await announce(
                connection, identity, event("run_finished", conversation_id=cancelled.conversation_id, run_id=run_id)
            )
    # A queued run never starts; a running one starts no further model or tool calls (CNV-003).
    await durable.cancel_workflow_async(str(run_id))
    # What the run started in its sandbox stops with it (SBX-018, ADR-0078).
    configuration = request.app.state.configuration
    driver = SandboxDriver(configuration.sandboxd_url, configuration.sandboxd_token)
    await stop_conversation_sandbox(driver, identity, cancelled.conversation_id)
    # A task's next firing may start (TSK-009, ADR-0106).
    await finish_firing(engine, identity, cancelled.conversation_id)
    return run_response(cancelled)


@router.get("/runs/{run_id}/events")
async def stream_run_events(
    run_id: uuid.UUID,
    identity: Authenticated,
    engine: Engine,
    durable: Durable,
    last_event_id: Annotated[int | None, Header(ge=0)] = None,
    after: Annotated[int | None, Query(ge=0)] = None,
) -> StreamingResponse:
    async with transaction(engine, identity) as connection:
        await find_run(connection, run_id)
    # Workflows of old runs are deleted after the retention period (ADR-0052).
    if not await _workflow_exists(durable, run_id):
        raise errors.not_found()
    async with transaction(engine, identity) as connection:
        follower = await add_follower(connection, identity, run_id)
    start = last_event_id if last_event_id is not None else after or 0
    return _streaming(durable, engine, identity, run_id, start, follower)
