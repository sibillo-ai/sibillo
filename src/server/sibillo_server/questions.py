"""Questions and approval requests, as AG-UI interrupts (AGT-012, AGT-015, ADR-0033, ADR-0083, ADR-0090).

A run whose model calls `ask_user_question`, or calls a tool that needs
approval, ends with the calls deferred; the conversation keeps them,
serialized, until a resume run answers them. The answers are built here, from
the stored request and the user's choice, never from what the client says the
request was.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from typing import Any, cast

from pydantic import TypeAdapter
from pydantic_ai import DeferredToolRequests
from pydantic_ai_harness.ask_user import (
    TOOL_NAME,
    AskUserAnswer,
    AskUserRequest,
    AskUserResponse,
    ask_user_result,
    check_response,
)

from sibillo_server import errors
from sibillo_server.device_runs import DEVICE_PREFIX, GAVE_UP, device_call_of
from sibillo_server.tool_policy import REQUEST_INTERNET_ACCESS, describe

INTERRUPT_PREFIX = "int-"
APPROVAL_PREFIX = "apr-"
# One request for internet access for all the calls of a run that need it, by the run's ID (AGT-034, ADR-0113).
INTERNET_PREFIX = "apr-internet-"
# The most of the user's own words one answer carries.
CUSTOM_ANSWER_CHARS = 2000

REQUESTS: TypeAdapter[DeferredToolRequests] = TypeAdapter(DeferredToolRequests)


def asks_user(requests: DeferredToolRequests) -> bool:
    """Whether the run ended only to ask the user, for approvals, or for calls that wait for a device: for nothing
    it cannot answer (ADR-0147)."""
    return all(c.tool_name == TOOL_NAME or device_call_of(requests, c) is not None for c in requests.calls) and all(
        isinstance(requests.metadata.get(c.tool_call_id), dict) for c in requests.approvals
    )


def waits_only_for_devices(requests: DeferredToolRequests) -> bool:
    """Whether the run ended only with calls that wait for a device, which ask the user nothing (UX-046)."""
    return (
        not requests.approvals
        and bool(requests.calls)
        and all(device_call_of(requests, c) is not None for c in requests.calls)
    )


def _questions(requests: DeferredToolRequests) -> list[Any]:
    return [call for call in requests.calls if device_call_of(requests, call) is None]


def _device_calls(requests: DeferredToolRequests) -> list[Any]:
    return [call for call in requests.calls if device_call_of(requests, call) is not None]


def _rfc3339(value: datetime.datetime) -> str:
    return value.astimezone(datetime.UTC).isoformat().replace("+00:00", "Z")


def approval_request(requests: DeferredToolRequests, call: Any) -> dict[str, Any]:
    """What the user is asked to approve, from the stored call and why it needs approval (AGT-007, ADR-0090)."""
    metadata: dict[str, Any] = requests.metadata.get(call.tool_call_id) or {}
    arguments = call.args_as_dict()
    action, data, destination = describe(call.tool_name, arguments)
    # What the tool itself says of the call, such as a remote MCP server's tool and its host (ADR-0099).
    shown: Any = metadata.get("approval")
    if isinstance(shown, dict):
        described = cast(dict[str, Any], shown)
        action = str(described.get("action") or action)
        destination = str(described.get("destination") or destination)
        data = str(described.get("data") or data)
    request: dict[str, Any] = {
        "tool": call.tool_name,
        "arguments": arguments,
        "action": action,
        "data": data,
        "destination": destination,
        "reason": metadata.get("reason", "consequential"),
        "scopes": list(metadata.get("scopes") or ["once"]),
    }
    # A save shows the skill it saves, as its folder was read when it asked (AGT-026, ADR-0124).
    if isinstance(shown, dict) and isinstance(cast(dict[str, Any], shown).get("skill"), dict):
        request["skill"] = cast(dict[str, Any], shown)["skill"]
    # The reviewing model's verdict on a call it left to the user (AGT-042, ADR-0164).
    if metadata.get("review") in ("changes", "harmful"):
        request["review"] = metadata["review"]
    # A proposed task says whether the run that proposed it held untrusted content (TSK-006, ADR-0106).
    if request["reason"] == "task_proposal":
        request["untrusted_content"] = bool(metadata.get("untrusted_content"))
    return request


def _internet(requests: DeferredToolRequests, call: Any) -> str | None:
    """The ID of the request for internet access the call waits for; None when it waits for its own."""
    metadata: Any = requests.metadata.get(call.tool_call_id)
    if not isinstance(metadata, dict) or cast(dict[str, Any], metadata).get("reason") != "internet_access":
        return None
    return f"{INTERNET_PREFIX}{cast(dict[str, Any], metadata).get('run_id', '')}"


def _groups(requests: DeferredToolRequests) -> dict[str, list[Any]]:
    """The approval requests, by interrupt ID, in the order of the calls: the calls of a request for internet
    access together, every other call on its own."""
    groups: dict[str, list[Any]] = {}
    for call in requests.approvals:
        groups.setdefault(_internet(requests, call) or f"{APPROVAL_PREFIX}{call.tool_call_id}", []).append(call)
    return groups


def internet_access_request(requests: DeferredToolRequests, calls: list[Any]) -> dict[str, Any]:
    """What the user is asked, for internet access, from the stored calls (AGT-034, ADR-0113)."""
    first: dict[str, Any] = requests.metadata.get(calls[0].tool_call_id) or {}
    waiting: list[dict[str, Any]] = []
    for call in calls:
        if call.tool_name == REQUEST_INTERNET_ACCESS:
            continue
        arguments = call.args_as_dict()
        _, data, destination = describe(call.tool_name, arguments)
        waiting.append({"tool": call.tool_name, "arguments": arguments, "data": data, "destination": destination})
    return {
        "untrusted_content": any(
            bool((requests.metadata.get(call.tool_call_id) or {}).get("untrusted_content")) for call in calls
        ),
        "calls": waiting,
        "scopes": list(first.get("scopes") or ["turn", "conversation"]),
    }


def interrupts(
    stored: Any, expires_at: datetime.datetime | None = None, online: frozenset[str] = frozenset()
) -> list[dict[str, Any]]:
    """The AG-UI interrupts of the stored requests: the questions, as the model asked them, the approvals, and the
    calls that wait for a device, with whether it is online (`online`, the IDs of the devices that are)."""
    if stored is None:
        return []
    requests = REQUESTS.validate_python(stored)
    found: list[dict[str, Any]] = [
        {
            "id": f"{INTERRUPT_PREFIX}{call.tool_call_id}",
            "reason": "ask_user",
            "toolCallId": call.tool_call_id,
            "metadata": {
                "questions": [
                    question.model_dump(mode="json") for question in AskUserRequest.from_tool_call(call).questions
                ]
            },
        }
        for call in _questions(requests)
    ]
    for call in _device_calls(requests):
        waiting = device_call_of(requests, call) or {}
        found.append(
            {
                "id": f"{DEVICE_PREFIX}{call.tool_call_id}",
                "reason": "device_call",
                "toolCallId": call.tool_call_id,
                "metadata": {
                    "device_call": {
                        "device_id": str(waiting.get("device_id", "")),
                        "device_name": str(waiting.get("device_name", "")),
                        "device_online": str(waiting.get("device_id", "")) in online,
                        "tool": str(waiting.get("tool", "")),
                        "arguments": waiting.get("arguments") or {},
                    }
                },
            }
        )
    for interrupt_id, calls in _groups(requests).items():
        if interrupt_id.startswith(INTERNET_PREFIX):
            interrupt: dict[str, Any] = {
                "id": interrupt_id,
                "reason": "approval",
                "metadata": {"internet_access": internet_access_request(requests, calls)},
            }
        else:
            (call,) = calls
            interrupt = {
                "id": interrupt_id,
                "reason": "approval",
                "toolCallId": call.tool_call_id,
                "metadata": {"approval": approval_request(requests, call)},
            }
        if expires_at is not None:
            interrupt["expiresAt"] = _rfc3339(expires_at)
        found.append(interrupt)
    return found


def _invalid(detail: str) -> errors.ApiError:
    return errors.ApiError(422, "approval.invalid", detail)


def _response(entry: dict[str, Any]) -> AskUserResponse:
    """The user's answer to one question call, from its `resume` entry."""
    if entry.get("status") == "cancelled":
        return AskUserResponse(cancelled=True)
    if entry.get("status") != "resolved":
        raise _invalid("An answer is resolved or cancelled")
    payload: Any = entry.get("payload")
    raw: Any = cast(dict[str, Any], payload).get("answers") if isinstance(payload, dict) else None
    if not isinstance(raw, list):
        raise _invalid("A resolved question carries its answers")
    answers: list[AskUserAnswer] = []
    for item in cast(list[Any], raw):
        if not isinstance(item, dict):
            raise _invalid("An answer is an object")
        answer = cast(dict[str, Any], item)
        header, selected, custom = answer.get("header"), answer.get("selected", []), answer.get("custom_answer")
        if not isinstance(header, str) or not isinstance(selected, list):
            raise _invalid("An answer names its question and the choices picked")
        if custom is not None and (not isinstance(custom, str) or len(custom) > CUSTOM_ANSWER_CHARS):
            raise _invalid(f"An answer in the user's words is text of at most {CUSTOM_ANSWER_CHARS} characters")
        labels = tuple(str(label) for label in cast(list[Any], selected))
        answers.append(AskUserAnswer(header=header, selected=labels, custom_answer=custom))
    return AskUserResponse(answers=tuple(answers))


@dataclass(frozen=True)
class Decision:
    """The user's answer to one approval request: approved with a scope, or denied (ADR-0090)."""

    tool_call_id: str
    tool: str
    reason: str
    approved: bool
    scope: str | None = None
    # For `save_skill`, the digest of the folder the user approved (ADR-0124).
    skill_digest: str | None = None


@dataclass(frozen=True)
class Answers:
    """What the model receives for each pending question, and the decision on each approval request."""

    calls: dict[str, Any] = field(default_factory=dict[str, Any])
    approvals: list[Decision] = field(default_factory=list[Decision])
    # The calls that waited for a device which the user gave up on (DEV-005, ADR-0147).
    given_up: list[str] = field(default_factory=list[str])


def _decision(requests: DeferredToolRequests, call: Any, entry: dict[str, Any]) -> Decision:
    """The user's decision on one stored approval request; refused unless its scope was offered (AGT-012)."""
    offered: dict[str, Any] = (
        {"reason": "internet_access", **internet_access_request(requests, [call])}
        if _internet(requests, call) is not None
        else approval_request(requests, call)
    )
    reason = str(offered["reason"])
    if entry.get("status") == "cancelled":
        return Decision(call.tool_call_id, call.tool_name, reason, approved=False)
    payload: Any = entry.get("payload")
    if entry.get("status") != "resolved" or not isinstance(payload, dict):
        raise _invalid("An approval is resolved with a decision, or cancelled")
    decided = cast(dict[str, Any], payload)
    approved = decided.get("approved")
    if not isinstance(approved, bool):
        raise _invalid("An approval says whether it is approved")
    if not approved:
        return Decision(call.tool_call_id, call.tool_name, reason, approved=False)
    scope = decided.get("scope")
    if scope not in offered["scopes"]:
        raise _invalid("Approve with one of the scopes the request offers")
    stored: Any = requests.metadata.get(call.tool_call_id) or {}
    digest = cast(dict[str, Any], stored).get("skill_digest") if isinstance(stored, dict) else None
    return Decision(
        call.tool_call_id,
        call.tool_name,
        reason,
        approved=True,
        scope=str(scope),
        skill_digest=digest if isinstance(digest, str) else None,
    )


def answer(
    stored: Any,
    resume: list[dict[str, Any]],
    expires_at: datetime.datetime | None = None,
    device_results: dict[str, Any] | None = None,
) -> Answers:
    """The answers to every pending question and approval request; refused unless every one fits (AGT-012).

    A call that waits for a device is answered by the device's result, in `device_results` by the call's ID
    once the device gave it, or given up on by the user, with `cancelled`; nothing else answers it (DEV-005).
    """
    if stored is None:
        raise _invalid("Nothing is pending")
    requests = REQUESTS.validate_python(stored)
    if requests.approvals and expires_at is not None and expires_at <= datetime.datetime.now(datetime.UTC):
        raise _invalid("The approval request has expired")
    entries = {str(entry.get("interruptId")): entry for entry in resume}
    groups = _groups(requests)
    devices = {f"{DEVICE_PREFIX}{call.tool_call_id}": call for call in _device_calls(requests)}
    expected = {f"{INTERRUPT_PREFIX}{call.tool_call_id}" for call in _questions(requests)} | set(groups)
    if not expected <= set(entries) or not set(entries) <= expected | set(devices) or len(entries) != len(resume):
        raise _invalid("Answer every pending request, and nothing else")
    results: dict[str, Any] = {}
    given_up: list[str] = []
    arrived = device_results or {}
    for interrupt_id, call in devices.items():
        entry = entries.get(interrupt_id)
        if entry is not None:
            if entry.get("status") != "cancelled":
                raise _invalid("A call that waits for a device can only be given up on")
            results[call.tool_call_id] = GAVE_UP
            given_up.append(call.tool_call_id)
        elif call.tool_call_id in arrived:
            results[call.tool_call_id] = arrived[call.tool_call_id]
        else:
            raise _invalid("A call waits for its device: give up on it, or wait for the device")
    for call in _questions(requests):
        request = AskUserRequest.from_tool_call(call)
        response = _response(entries[f"{INTERRUPT_PREFIX}{call.tool_call_id}"])
        try:
            check_response(request, response)
            results[call.tool_call_id] = ask_user_result(request, response)
        except ValueError:
            raise _invalid("The answer does not fit its question") from None
    # A request for internet access is answered once, for every call that waits for it (AGT-034).
    decisions = [
        _decision(requests, call, entries[interrupt_id]) for interrupt_id, calls in groups.items() for call in calls
    ]
    return Answers(results, decisions, given_up)


def expired(stored: Any) -> Answers:
    """The answers of an expired interrupt: every approval denied, every question declined (AGT-007)."""
    requests = REQUESTS.validate_python(stored)
    results: dict[str, Any] = {
        call.tool_call_id: ask_user_result(AskUserRequest.from_tool_call(call), AskUserResponse(cancelled=True))
        for call in _questions(requests)
    }
    results |= {call.tool_call_id: GAVE_UP for call in _device_calls(requests)}
    decisions = [
        Decision(call.tool_call_id, call.tool_name, str(approval_request(requests, call)["reason"]), approved=False)
        for call in requests.approvals
    ]
    return Answers(results, decisions)
