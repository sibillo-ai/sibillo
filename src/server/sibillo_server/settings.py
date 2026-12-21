"""A user's defaults for their conversations (CNV-013, CNV-014, I18N-003, ADR-0081, ADR-0103).

New conversations copy the model, reasoning and tools; conversations without
instructions of their own use the instructions as they are at each run, and
every conversation uses the preferred language as it is at each run. There
are no defaults but the user's: without them, the tenant's default model,
reasoning on and every tool.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from fastapi import APIRouter
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from sibillo_server import errors, schemas
from sibillo_server.auth import Authenticated, Engine
from sibillo_server.connections import allowed, default_model, offered
from sibillo_server.database import transaction

router = APIRouter()

DEFAULT_REASONING: schemas.Reasoning = "on"
# The built-in base instructions, which a user may replace (CNV-014, ADR-0044).
BUILT_IN_BASE_INSTRUCTIONS = (
    "You are Sibillo, a personal assistant. Answer helpfully, clearly and briefly, in the language the user writes in."
)
SETTINGS_COLUMNS = (
    "connection_id, model, reasoning, disabled_tools, disabled_servers, base_instructions, additional_instructions,"
    " language"
)


@dataclass(frozen=True)
class NewConversation:
    """What a new conversation starts with."""

    model: schemas.ModelChoiceOut | None
    reasoning: schemas.Reasoning = DEFAULT_REASONING
    disabled_tools: list[schemas.ToolName] = field(default_factory=list[schemas.ToolName])
    # The remote MCP servers off by default (AGT-029, ADR-0099).
    disabled_servers: list[uuid.UUID] = field(default_factory=list[uuid.UUID])


async def _stored(connection: AsyncConnection) -> Any:
    """The user's row of defaults, if they set any; row-level security scopes it to them."""
    return (await connection.execute(text(f"SELECT {SETTINGS_COLUMNS} FROM user_settings"))).one_or_none()  # noqa: S608


def _response(row: Any) -> schemas.UserSettingsOut:
    if row is None:
        return schemas.UserSettingsOut(
            model=None,
            reasoning=None,
            disabled_tools=[],
            disabled_servers=[],
            base_instructions=None,
            additional_instructions=None,
            language=None,
            built_in_base_instructions=BUILT_IN_BASE_INSTRUCTIONS,
        )
    return schemas.UserSettingsOut(
        model=None
        if row.connection_id is None or row.model is None
        else schemas.ModelChoiceOut(connection_id=row.connection_id, model=row.model),
        reasoning=row.reasoning,
        disabled_tools=list(row.disabled_tools),
        disabled_servers=list(row.disabled_servers),
        base_instructions=row.base_instructions,
        additional_instructions=row.additional_instructions,
        language=row.language,
        built_in_base_instructions=BUILT_IN_BASE_INSTRUCTIONS,
    )


async def new_conversation(connection: AsyncConnection) -> NewConversation:
    """A copy of the user's defaults, with the tenant's default model when theirs is unset or gone (MOD-012)."""
    settings = _response(await _stored(connection))
    model = settings.model
    # A model the user's data egress policy refuses counts as not offered (MOD-003, ADR-0091).
    if (
        model is None
        or not await offered(connection, schemas.ModelChoice(**model.model_dump()))
        or not await allowed(connection, model)
    ):
        model = await default_model(connection)
        if model is not None and not await allowed(connection, model):
            model = None
    return NewConversation(
        model, settings.reasoning or DEFAULT_REASONING, settings.disabled_tools, settings.disabled_servers
    )


@router.get("/me/settings", response_model=schemas.UserSettingsOut)
async def get_settings(identity: Authenticated, engine: Engine) -> schemas.UserSettingsOut:
    async with transaction(engine, identity) as connection:
        return _response(await _stored(connection))


@router.patch("/me/settings", response_model=schemas.UserSettingsOut)
async def update_settings(
    body: schemas.UpdateUserSettingsRequest, identity: Authenticated, engine: Engine
) -> schemas.UserSettingsOut:
    """Change the defaults the request names, and none of the others (API-005, ADR-0167)."""
    present = errors.present(body, required=("disabled_tools", "disabled_servers"))
    changed = [name for name in SETTINGS_COLUMNS.split(", ") if name in present]
    if "model" in present:
        changed.append("connection_id")
    assignments = ", ".join(f"{name} = excluded.{name}" for name in changed)
    async with transaction(engine, identity) as connection:
        if body.model is not None and not await offered(connection, body.model):
            raise errors.invalid("/model", "not_offered")
        row = (
            await connection.execute(
                text(
                    f"INSERT INTO user_settings (tenant_id, owner_id, {SETTINGS_COLUMNS}, updated_at)"  # noqa: S608
                    " VALUES (:tenant_id, :owner_id, :connection_id, :model, :reasoning, :disabled_tools,"
                    " :disabled_servers, :base_instructions, :additional_instructions, :language, now())"
                    f" ON CONFLICT (tenant_id, owner_id) DO UPDATE SET {assignments}, updated_at = now()"
                    f" RETURNING {SETTINGS_COLUMNS}"
                ),
                {
                    "tenant_id": identity.tenant_id,
                    "owner_id": identity.user_id,
                    "connection_id": None if body.model is None else body.model.connection_id,
                    "model": None if body.model is None else body.model.model,
                    "reasoning": body.reasoning,
                    "disabled_tools": body.disabled_tools or [],
                    "disabled_servers": body.disabled_servers or [],
                    "base_instructions": body.base_instructions,
                    "additional_instructions": body.additional_instructions,
                    "language": body.language,
                },
            )
        ).one()
    return _response(row)
