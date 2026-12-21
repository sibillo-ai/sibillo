"""Errors as RFC 9457 problem details with a stable code (API-007)."""

from __future__ import annotations

import logging
from collections.abc import Collection, Mapping
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)

PROBLEM_MEDIA_TYPE = "application/problem+json"


class ApiError(Exception):
    """An error with a status and a code of the API contract."""

    def __init__(
        self, status: int, code: str, title: str, headers: Mapping[str, str] | None = None, **extra: Any
    ) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.title = title
        self.headers = dict(headers or {})
        self.extra = extra


def unauthenticated() -> ApiError:
    return ApiError(401, "auth.unauthenticated", "Unauthenticated")


def invalid_credentials() -> ApiError:
    return ApiError(401, "auth.invalid_credentials", "Invalid credentials")


def rate_limited(retry_after_seconds: int) -> ApiError:
    return ApiError(429, "auth.rate_limited", "Too many attempts", {"Retry-After": str(max(1, retry_after_seconds))})


def wrong_password() -> ApiError:
    """The password that confirms a change is wrong; the session stays valid (ADR-0094)."""
    return ApiError(403, "auth.invalid_credentials", "Invalid credentials")


def password_change_required() -> ApiError:
    """The user must replace their initial password first (AUTH-012, ADR-0105)."""
    return ApiError(403, "auth.password_change_required", "Password change required")


def passkeys_unavailable() -> ApiError:
    """The instance has no public origin to check passkeys against (ADR-0094)."""
    return ApiError(503, "auth.passkeys_unavailable", "Passkeys unavailable")


def identity_provider_unavailable() -> ApiError:
    """The instance has no identity provider, or its metadata cannot be read or does not match (ADR-0152)."""
    return ApiError(503, "auth.identity_provider_unavailable", "Identity provider unavailable")


def identity_sign_in_expired(headers: Mapping[str, str] | None = None) -> ApiError:
    """A sign-in through the identity provider that is unknown, expired, used, or of another browser (ADR-0152)."""
    return ApiError(422, "auth.identity_sign_in_expired", "Sign-in expired", headers)


def identity_sign_in_failed(step: str, headers: Mapping[str, str] | None = None) -> ApiError:
    """The identity provider refused the sign-in, or what it returned does not check (ADR-0152)."""
    return ApiError(422, "auth.identity_sign_in_failed", "Sign-in failed", headers, detail=step)


def identity_taken() -> ApiError:
    """The identity is linked to another account of the instance (AUTH-015)."""
    return ApiError(409, "auth.identity_taken", "Identity taken")


def notifications_unavailable() -> ApiError:
    """The instance has no public origin, which notifications need (ADR-0101)."""
    return ApiError(503, "notification.unavailable", "Notifications unavailable")


def notification_endpoint_refused() -> ApiError:
    """A subscription whose endpoint is not on a push service of ADR-0101 (T-39)."""
    return ApiError(422, "notification.endpoint_refused", "Endpoint refused")


def passkey_rejected() -> ApiError:
    return ApiError(422, "auth.passkey_rejected", "Passkey rejected")


def permission_denied() -> ApiError:
    return ApiError(403, "permission.denied", "Forbidden")


def not_found() -> ApiError:
    return ApiError(404, "resource.not_found", "Not found")


def conflict() -> ApiError:
    return ApiError(409, "resource.conflict", "Conflict")


def interrupt_pending() -> ApiError:
    """The conversation waits for the user's answer (AGT-015, ADR-0033)."""
    return ApiError(409, "run.interrupt_pending", "An answer is pending")


def temporary() -> ApiError:
    """What a temporary conversation cannot do (CNV-011, ADR-0082)."""
    return ApiError(409, "conversation.temporary", "Temporary conversation")


def memory_full() -> ApiError:
    """An item would be over 500 characters, or the user's memory over 10,000 (MEM-007, ADR-0095)."""
    return ApiError(422, "memory.full", "Memory full")


def skill_invalid(detail: str) -> ApiError:
    """A skill that breaks the Agent Skills rules, or an archive that is not one skill (AGT-017, ADR-0096)."""
    return ApiError(422, "skill.invalid", "Invalid skill", detail=detail)


def skill_too_large(detail: str) -> ApiError:
    """A skill, or a user's skills, over their limits (ADR-0096)."""
    return ApiError(413, "skill.too_large", "Skill too large", detail=detail)


def skill_import_failed(detail: str) -> ApiError:
    """A URL whose download failed, or that holds no skill (AGT-017, ADR-0096)."""
    return ApiError(502, "skill.import_failed", "Import failed", detail=detail)


def invalid(location: str, code: str) -> ApiError:
    """A request rejected for one field, as `request.validation_failed`."""
    return ApiError(
        422, "request.validation_failed", "Validation failed", errors=[{"location": location, "code": code}]
    )


def present(body: BaseModel, required: Collection[str] = ()) -> set[str]:
    """What a request that changes some settings names; it names something, and `required` ones are never null.

    What it leaves out stays as it is (API-005, ADR-0167).
    """
    names = body.model_fields_set
    if not names:
        raise invalid("/", "empty")
    for name in required:
        if name in names and getattr(body, name) is None:
            raise invalid(f"/{name}", "null")
    return names


def validation_failed(errors: list[dict[str, str]]) -> JSONResponse:
    return problem(422, "request.validation_failed", "Validation failed", errors=errors)


def problem(status: int, code: str, title: str, headers: Mapping[str, str] | None = None, **extra: Any) -> JSONResponse:
    content: dict[str, Any] = {"type": "about:blank", "title": title, "status": status, "code": code} | extra
    return JSONResponse(content, status_code=status, headers=dict(headers or {}), media_type=PROBLEM_MEDIA_TYPE)


def _location(location: tuple[int | str, ...]) -> str:
    """A JSON pointer into the body, or the name of a parameter."""
    if location and location[0] == "body":
        return "/" + "/".join(str(part).replace("~", "~0").replace("/", "~1") for part in location[1:])
    return str(location[-1]) if location else ""


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def api_error(request: Request, error: ApiError) -> JSONResponse:  # pyright: ignore[reportUnusedFunction]
        return problem(error.status, error.code, error.title, error.headers, **error.extra)

    @app.exception_handler(RequestValidationError)
    async def request_validation(  # pyright: ignore[reportUnusedFunction]
        request: Request, error: RequestValidationError
    ) -> JSONResponse:
        # Field locations and error types only: values may be passwords.
        return validation_failed(
            [{"location": _location(tuple(item["loc"])), "code": str(item["type"])} for item in error.errors()]
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error(  # pyright: ignore[reportUnusedFunction]
        request: Request, error: StarletteHTTPException
    ) -> JSONResponse:
        if error.status_code == 404:
            return problem(404, "resource.not_found", "Not found")
        return problem(error.status_code, "request.validation_failed", "Request not accepted", error.headers)

    @app.exception_handler(Exception)
    async def internal_error(request: Request, error: Exception) -> JSONResponse:  # pyright: ignore[reportUnusedFunction]
        logger.error("unhandled error in %s %s: %s", request.method, request.url.path, type(error).__name__)
        return problem(500, "internal.error", "Internal error")
