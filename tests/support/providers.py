"""The served model, as the providers of ADR-0159 answer (MOD-022, MOD-023).

See specs/contracts/test-harness.md ("Models"). The chat completions of
Mistral, DeepSeek, DwarfStar, LM Studio, llama.cpp and vLLM are answered by
`tests.support.model`, with the differences of each; this module holds their
model lists, and the native protocols: OpenAI's Responses, Anthropic's
Messages and Gemini's API. Each native request is read as a conversation, the
script decides the answer, and the answer is written in the request's
protocol.

The native protocols answer only these scripts: `fail`, `tool:<name>
<arguments>`, `run:<command>`, `think:<text>`, `think-run:<command>`, the
connection test's request (MOD-025), and anything else with `Echo: <message>`.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, cast

# The tool a connection test offers, and what a model that cannot call tools answers it (MOD-025).
CHECK_TOOL = "connection_check"
CHECK_ANSWER = "Connected."
# What a reasoning model's provider signs its reasoning with, and expects back.
SIGNATURE = "sig-test"
PROMPT_TOKENS = 10
COMPLETION_TOKENS = 5

# OpenAI's models: its list names them only. `gpt-4o-mini` and `gpt-5-mini` are in the price catalog.
OPENAI_MODELS = ("gpt-5-mini", "gpt-4o-mini", "text-embedding-3-small", "dall-e-3", "omni-moderation-latest")
OPENAI_CHAT_MODELS = ("gpt-5-mini", "gpt-4o-mini")
# Anthropic's models: (id, display name, input window).
ANTHROPIC_MODELS = (
    ("claude-sonnet-4-5", "Claude Sonnet 4.5", 200000),
    ("claude-haiku-4-5", "Claude Haiku 4.5", 200000),
)
# Gemini's models: (name, display name, input window, generation methods).
GOOGLE_MODELS = (
    ("models/gemini-2.5-flash", "Gemini 2.5 Flash", 1048576, ("generateContent", "countTokens")),
    ("models/gemini-2.5-pro", "Gemini 2.5 Pro", 1048576, ("generateContent", "countTokens")),
    ("models/text-embedding-004", "Text Embedding 004", 2048, ("embedContent",)),
)
GOOGLE_CHAT_MODELS = ("gemini-2.5-flash", "gemini-2.5-pro")
# Mistral's models: (id, window, chat, tools, images).
MISTRAL_MODELS = (
    ("mistral-small-latest", 131072, True, True, True),
    ("open-mistral-notools", 32768, True, False, False),
    ("mistral-embed", 8192, False, False, False),
)
MISTRAL_CHAT_MODELS = ("mistral-small-latest", "open-mistral-notools")
# DeepSeek's models; `deepseek-chat` is in the price catalog, with its window.
DEEPSEEK_MODELS = ("deepseek-chat", "deepseek-reasoner")
# The model a DwarfStar server was started with, under each name `ds4-server` lists it by, and its `--ctx`.
DWARFSTAR_MODELS = ("deepseek-v4-flash", "deepseek-v4-pro")
DWARFSTAR_CONTEXT = 32768
# LM Studio's models: (key, display name, type, largest window, loaded window, tools, images).
LMSTUDIO_MODELS = (
    ("qwen/qwen3-4b", "Qwen3 4B", "llm", 32768, 8192, True, False),
    ("google/gemma-3-4b", "Gemma 3 4B", "llm", 131072, None, False, True),
    ("text-embedding-nomic-embed-text-v1.5", "Nomic Embed Text v1.5", "embedding", 2048, None, False, False),
)
LMSTUDIO_CHAT_MODELS = ("qwen/qwen3-4b", "google/gemma-3-4b")
# llama.cpp serves one model, with the window it was started with, and sees images.
LLAMACPP_MODELS = ("gemma-3-4b-it-Q4_K_M.gguf",)
LLAMACPP_CONTEXT = 16384
# vLLM's models, with the window each runs with.
VLLM_MODELS = (("Qwen/Qwen3-8B", 40960),)


def model_list(prefix: str, path: str) -> dict[str, Any] | None:
    """The model list a provider answers at `path`, under `prefix`; `None` when it has none there."""
    lists: dict[tuple[str, str], Any] = {
        ("/openai", "/v1/models"): {
            "object": "list",
            "data": [{"id": name, "object": "model", "owned_by": "openai"} for name in OPENAI_MODELS],
        },
        ("/anthropic", "/v1/models"): {
            "data": [
                {
                    "type": "model",
                    "id": model_id,
                    "display_name": name,
                    "created_at": "2025-09-29T00:00:00Z",
                    "max_input_tokens": window,
                }
                for model_id, name, window in ANTHROPIC_MODELS
            ],
            "has_more": False,
            "first_id": ANTHROPIC_MODELS[0][0],
            "last_id": ANTHROPIC_MODELS[-1][0],
        },
        ("/google", "/v1beta/models"): {
            "models": [
                {
                    "name": model_name,
                    "displayName": name,
                    "inputTokenLimit": window,
                    "outputTokenLimit": 65536,
                    "supportedGenerationMethods": list(methods),
                }
                for model_name, name, window, methods in GOOGLE_MODELS
            ]
        },
        ("/mistral", "/v1/models"): {
            "object": "list",
            "data": [
                {
                    "id": model_id,
                    "object": "model",
                    "name": model_id,
                    "max_context_length": window,
                    "capabilities": {"completion_chat": chat, "function_calling": tools, "vision": images},
                }
                for model_id, window, chat, tools, images in MISTRAL_MODELS
            ],
        },
        ("/deepseek", "/models"): _openai_list(DEEPSEEK_MODELS, "deepseek"),
        ("/dwarfstar", "/v1/models"): {"object": "list", "data": [_ds4_model(name) for name in DWARFSTAR_MODELS]},
        ("/lmstudio", "/v1/models"): _openai_list(tuple(entry[0] for entry in LMSTUDIO_MODELS), "organization_owner"),
        ("/lmstudio", "/api/v1/models"): {
            "models": [
                {
                    "type": kind,
                    "key": key,
                    "display_name": name,
                    "max_context_length": largest,
                    "loaded_instances": [] if loaded is None else [{"id": key, "config": {"context_length": loaded}}],
                    "capabilities": {"vision": images, "trained_for_tool_use": tools},
                }
                for key, name, kind, largest, loaded, tools, images in LMSTUDIO_MODELS
            ]
        },
        ("/llamacpp", "/v1/models"): _openai_list(LLAMACPP_MODELS, "llamacpp"),
        ("/llamacpp", "/props"): {
            "default_generation_settings": {"n_ctx": LLAMACPP_CONTEXT},
            "total_slots": 1,
            "model_path": f"/models/{LLAMACPP_MODELS[0]}",
            "modalities": {"vision": True, "audio": False},
        },
        ("/vllm", "/v1/models"): {
            "object": "list",
            "data": [
                {"id": name, "object": "model", "owned_by": "vllm", "root": name, "max_model_len": window}
                for name, window in VLLM_MODELS
            ],
        },
    }
    return lists.get((prefix, path))


def _ds4_model(model_id: str) -> dict[str, Any]:
    """A model as `ds4-server` lists it (`append_model_json_values` in ds4_server.c), without vision."""
    return {
        "id": model_id,
        "object": "model",
        "created": 1767225600,
        "owned_by": "ds4.c",
        "name": "DeepSeek V4 Flash",
        "context_length": DWARFSTAR_CONTEXT,
        "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
        "top_provider": {"context_length": DWARFSTAR_CONTEXT, "max_completion_tokens": 8192, "is_moderated": False},
        "supported_parameters": [
            "tools",
            "tool_choice",
            "max_tokens",
            "temperature",
            "top_p",
            "top_k",
            "presence_penalty",
            "min_p",
            "ignore_eos",
            "stop",
            "seed",
            "stream",
            "reasoning_effort",
        ],
    }


def _openai_list(names: tuple[str, ...], owner: str) -> dict[str, Any]:
    return {"object": "list", "data": [{"id": name, "object": "model", "owned_by": owner} for name in names]}


@dataclass
class Conversation:
    """A native request, read as a conversation: what the script needs of it."""

    model: str
    stream: bool
    # The last user message's text, and the results of the tools called since, in order.
    last: str = ""
    results: list[str] = field(default_factory=list[str])
    # The tools offered, as chat completions name them: `{"function": {name, description, parameters}}`.
    tools: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])


@dataclass
class Reply:
    """What the model answers: its reasoning, its text and its tool calls."""

    reasoning: str = ""
    text: str = ""
    calls: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])


def decide(conversation: Conversation) -> Reply | None:
    """The scripted answer of a native protocol; `None` for a scripted failure."""
    last = conversation.last
    offered = {str(cast(dict[str, Any], tool.get("function", {})).get("name")) for tool in conversation.tools}
    answered = bool(conversation.results)
    result = conversation.results[-1][:2000] if answered else ""
    if last == "fail":
        return None
    if CHECK_TOOL in offered and not answered:
        if "notools" in conversation.model:
            return Reply(text=CHECK_ANSWER)
        return Reply(calls=[(CHECK_TOOL, "{}")])
    if last.startswith("tool:"):
        name, _, arguments = last.removeprefix("tool:").partition(" ")
        if answered:
            return Reply(text=f"Tool said: {result}")
        if name not in offered:
            return Reply(text=f"No tool {name}")
        return Reply(calls=[(name, arguments or "{}")])
    if last.startswith("run:") or last.startswith("think-run:"):
        thinking = last.startswith("think-run:")
        command = last.partition(":")[2]
        if answered:
            return Reply(reasoning="Looking at the result" if thinking else "", text=f"Tool said: {result}")
        from tests.support.model import command_tool

        name, argument = command_tool(conversation.tools)
        return Reply(
            reasoning=f"Planning: {command}" if thinking else "", calls=[(name, json.dumps({argument: command}))]
        )
    if last.startswith("think:"):
        return Reply(reasoning=f"Thinking: {last.removeprefix('think:')}", text=f"Echo: {last}")
    return Reply(text=f"Echo: {last}")


class Protocol:
    """Writes an answer to the handler, as one provider does: `write(status, headers, body)`."""

    def __init__(self, handler: Any) -> None:
        self.handler = handler

    def json(self, status: int, payload: dict[str, Any]) -> None:
        self.handler.json_answer(status, payload)

    def start(self) -> None:
        self.handler.send_response(200)
        self.handler.send_header("Content-Type", "text/event-stream")
        self.handler.end_headers()

    def event(self, payload: dict[str, Any], name: str | None = None) -> None:
        head = f"event: {name}\n" if name else ""
        self.handler.wfile.write(f"{head}data: {json.dumps(payload)}\n\n".encode())
        self.handler.wfile.flush()


# --- OpenAI's Responses API ---------------------------------------------------------------------------------------


def responses_conversation(body: dict[str, Any]) -> Conversation:
    conversation = Conversation(model=str(body.get("model", "")), stream=bool(body.get("stream")))
    items = body.get("input", [])
    if isinstance(items, str):
        items = [{"role": "user", "content": items}]
    for item in cast(list[dict[str, Any]], items):
        kind = item.get("type")
        if kind == "function_call_output":
            conversation.results.append(str(item.get("output", "")))
        elif item.get("role") == "user" and kind in (None, "message"):
            content = item.get("content")
            if isinstance(content, str):
                text = content
            else:
                parts = cast(list[dict[str, Any]], content or [])
                text = "".join(str(part.get("text", "")) for part in parts if part.get("type") == "input_text")
            conversation.last = text
            conversation.results = []
    conversation.tools = [
        {
            "function": {
                "name": tool.get("name"),
                "description": tool.get("description"),
                "parameters": tool.get("parameters"),
            }
        }
        for tool in cast(list[dict[str, Any]], body.get("tools", []))
        if tool.get("type") == "function"
    ]
    return conversation


def responses_answer(protocol: Protocol, body: dict[str, Any], reply: Reply) -> None:
    """A response of OpenAI's Responses API, streamed or not, with encrypted reasoning when asked (`include`)."""
    encrypted = "reasoning.encrypted_content" in cast(list[str], body.get("include") or [])
    number = int(time.time() * 1000)
    output: list[dict[str, Any]] = []
    if reply.reasoning:
        reasoning: dict[str, Any] = {
            "type": "reasoning",
            "id": f"rs_{number}",
            "summary": [{"type": "summary_text", "text": reply.reasoning}],
        }
        if encrypted:
            reasoning["encrypted_content"] = f"{SIGNATURE}:{reply.reasoning}"
        output.append(reasoning)
    if reply.text:
        output.append(
            {
                "type": "message",
                "id": f"msg_{number}",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": reply.text, "annotations": []}],
            }
        )
    for index, (name, arguments) in enumerate(reply.calls):
        output.append(
            {
                "type": "function_call",
                "id": f"fc_{number}_{index}",
                "call_id": f"call_{number}_{index}",
                "name": name,
                "arguments": arguments,
                "status": "completed",
            }
        )
    usage = {
        "input_tokens": PROMPT_TOKENS,
        "input_tokens_details": {"cached_tokens": 0},
        "output_tokens": COMPLETION_TOKENS,
        "output_tokens_details": {"reasoning_tokens": 0},
        "total_tokens": PROMPT_TOKENS + COMPLETION_TOKENS,
    }
    response: dict[str, Any] = {
        "id": f"resp_{number}",
        "object": "response",
        "created_at": int(time.time()),
        "model": body.get("model"),
        "status": "completed",
        "output": output,
        "parallel_tool_calls": True,
        "tool_choice": "auto",
        "tools": [],
        "usage": usage,
    }
    if not body.get("stream"):
        protocol.json(200, response)
        return
    protocol.start()
    sequence = 0

    def send(payload: dict[str, Any]) -> None:
        nonlocal sequence
        protocol.event(payload | {"sequence_number": sequence}, str(payload["type"]))
        sequence += 1

    send({"type": "response.created", "response": response | {"status": "in_progress", "output": [], "usage": None}})
    for index, item in enumerate(output):
        if item["type"] == "reasoning":
            send({"type": "response.output_item.added", "output_index": index, "item": item | {"summary": []}})
            send(
                {
                    "type": "response.reasoning_summary_part.added",
                    "item_id": item["id"],
                    "output_index": index,
                    "summary_index": 0,
                    "part": {"type": "summary_text", "text": ""},
                }
            )
            send(
                {
                    "type": "response.reasoning_summary_text.delta",
                    "item_id": item["id"],
                    "output_index": index,
                    "summary_index": 0,
                    "delta": reply.reasoning,
                }
            )
            send(
                {
                    "type": "response.reasoning_summary_text.done",
                    "item_id": item["id"],
                    "output_index": index,
                    "summary_index": 0,
                    "text": reply.reasoning,
                }
            )
        elif item["type"] == "message":
            send(
                {
                    "type": "response.output_item.added",
                    "output_index": index,
                    "item": item | {"status": "in_progress", "content": []},
                }
            )
            send(
                {
                    "type": "response.content_part.added",
                    "item_id": item["id"],
                    "output_index": index,
                    "content_index": 0,
                    "part": {"type": "output_text", "text": "", "annotations": []},
                }
            )
            send(
                {
                    "type": "response.output_text.delta",
                    "item_id": item["id"],
                    "output_index": index,
                    "content_index": 0,
                    "delta": reply.text,
                    "logprobs": [],
                }
            )
            send(
                {
                    "type": "response.output_text.done",
                    "item_id": item["id"],
                    "output_index": index,
                    "content_index": 0,
                    "text": reply.text,
                    "logprobs": [],
                }
            )
        else:
            send(
                {
                    "type": "response.output_item.added",
                    "output_index": index,
                    "item": item | {"arguments": "", "status": "in_progress"},
                }
            )
            send(
                {
                    "type": "response.function_call_arguments.delta",
                    "item_id": item["id"],
                    "output_index": index,
                    "delta": item["arguments"],
                }
            )
            send(
                {
                    "type": "response.function_call_arguments.done",
                    "item_id": item["id"],
                    "output_index": index,
                    "arguments": item["arguments"],
                }
            )
        send({"type": "response.output_item.done", "output_index": index, "item": item})
    send({"type": "response.completed", "response": response})


# --- Anthropic's Messages API -------------------------------------------------------------------------------------


def anthropic_conversation(body: dict[str, Any]) -> tuple[Conversation, str | None]:
    """The conversation, and why Anthropic would refuse it: a tool call made after thinking, sent back without it."""
    conversation = Conversation(model=str(body.get("model", "")), stream=bool(body.get("stream")))
    refusal: str | None = None
    for index, message in enumerate(cast(list[dict[str, Any]], body.get("messages", []))):
        content = message.get("content")
        blocks = (
            [{"type": "text", "text": content}] if isinstance(content, str) else cast(list[dict[str, Any]], content)
        )
        if message.get("role") == "assistant":
            calls = [block for block in blocks if block.get("type") == "tool_use"]
            thought = any(block.get("type") == "thinking" and block.get("signature") == SIGNATURE for block in blocks)
            if any(str(call.get("id", "")).startswith("toolu_think") for call in calls) and not thought:
                refusal = (
                    f"messages.{index}.content.0.type: Expected `thinking` or `redacted_thinking`, but found"
                    " `tool_use`. When `thinking` is enabled, a final `assistant` message must start with a thinking"
                    " block"
                )
            continue
        texts = [str(block.get("text", "")) for block in blocks if block.get("type") == "text"]
        results = [block for block in blocks if block.get("type") == "tool_result"]
        for result in results:
            given = result.get("content")
            if isinstance(given, list):
                parts = cast(list[dict[str, Any]], given)
                given = "".join(str(part.get("text", "")) for part in parts if part.get("type") == "text")
            conversation.results.append(str(given))
        if texts and not results:
            conversation.last = "".join(texts)
            conversation.results = []
    conversation.tools = [
        {
            "function": {
                "name": tool.get("name"),
                "description": tool.get("description"),
                "parameters": tool.get("input_schema"),
            }
        }
        for tool in cast(list[dict[str, Any]], body.get("tools", []))
    ]
    return conversation, refusal


def anthropic_answer(protocol: Protocol, body: dict[str, Any], reply: Reply) -> None:
    number = int(time.time() * 1000)
    blocks: list[dict[str, Any]] = []
    if reply.reasoning:
        blocks.append({"type": "thinking", "thinking": reply.reasoning, "signature": SIGNATURE})
    if reply.text:
        blocks.append({"type": "text", "text": reply.text})
    for index, (name, arguments) in enumerate(reply.calls):
        prefix = "toolu_think" if reply.reasoning else "toolu"
        blocks.append(
            {"type": "tool_use", "id": f"{prefix}_{number}_{index}", "name": name, "input": json.loads(arguments)}
        )
    stop = "tool_use" if reply.calls else "end_turn"
    message = {
        "id": f"msg_{number}",
        "type": "message",
        "role": "assistant",
        "model": body.get("model"),
        "content": blocks,
        "stop_reason": stop,
        "stop_sequence": None,
        "usage": {"input_tokens": PROMPT_TOKENS, "output_tokens": COMPLETION_TOKENS},
    }
    if not body.get("stream"):
        protocol.json(200, message)
        return
    protocol.start()
    start = message | {"content": [], "stop_reason": None, "usage": {"input_tokens": PROMPT_TOKENS, "output_tokens": 0}}
    protocol.event({"type": "message_start", "message": start}, "message_start")
    for index, block in enumerate(blocks):
        opened: dict[str, Any]
        deltas: list[dict[str, Any]]
        if block["type"] == "thinking":
            opened, deltas = (
                {"type": "thinking", "thinking": "", "signature": ""},
                [
                    {"type": "thinking_delta", "thinking": block["thinking"]},
                    {"type": "signature_delta", "signature": block["signature"]},
                ],
            )
        elif block["type"] == "text":
            opened, deltas = {"type": "text", "text": ""}, [{"type": "text_delta", "text": block["text"]}]
        else:
            opened = {"type": "tool_use", "id": block["id"], "name": block["name"], "input": dict[str, Any]()}
            deltas = [{"type": "input_json_delta", "partial_json": json.dumps(block["input"])}]
        protocol.event({"type": "content_block_start", "index": index, "content_block": opened}, "content_block_start")
        for delta in deltas:
            protocol.event({"type": "content_block_delta", "index": index, "delta": delta}, "content_block_delta")
        protocol.event({"type": "content_block_stop", "index": index}, "content_block_stop")
    protocol.event(
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop, "stop_sequence": None},
            "usage": {"output_tokens": COMPLETION_TOKENS},
        },
        "message_delta",
    )
    protocol.event({"type": "message_stop"}, "message_stop")


# --- Gemini's API ---------------------------------------------------------------------------------------------------


def google_conversation(body: dict[str, Any], model_name: str, stream: bool) -> tuple[Conversation, str | None]:
    """The conversation, and why Gemini would refuse it: a function call sent back without its signature."""
    conversation = Conversation(model=model_name, stream=stream)
    refusal: str | None = None
    for content in cast(list[dict[str, Any]], body.get("contents", [])):
        parts = cast(list[dict[str, Any]], content.get("parts", []))
        if content.get("role") == "model":
            for part in parts:
                if "functionCall" in part and part.get("thoughtSignature") is None:
                    refusal = "Function call is missing a thought_signature in functionCall parts."
            continue
        responses = [cast(dict[str, Any], part["functionResponse"]) for part in parts if "functionResponse" in part]
        for response in responses:
            given = cast(dict[str, Any], response.get("response") or {})
            values = list(given.values())
            conversation.results.append(str(values[0]) if len(values) == 1 else json.dumps(given))
        texts = [str(part["text"]) for part in parts if "text" in part]
        if texts and not responses:
            conversation.last = "".join(texts)
            conversation.results = []
    for tool in cast(list[dict[str, Any]], body.get("tools", [])):
        for declaration in cast(list[dict[str, Any]], tool.get("functionDeclarations", [])):
            parameters = (
                declaration.get("parametersJsonSchema")
                or declaration.get("parameters_json_schema")
                or declaration.get("parameters")
            )
            conversation.tools.append(
                {
                    "function": {
                        "name": declaration.get("name"),
                        "description": declaration.get("description"),
                        "parameters": parameters,
                    }
                }
            )
    return conversation, refusal


def google_answer(protocol: Protocol, model_name: str, stream: bool, reply: Reply) -> None:
    parts: list[dict[str, Any]] = []
    if reply.reasoning:
        parts.append({"text": reply.reasoning, "thought": True})
    if reply.text:
        parts.append({"text": reply.text})
    for name, arguments in reply.calls:
        parts.append({"functionCall": {"name": name, "args": json.loads(arguments)}, "thoughtSignature": SIGNATURE})
    usage = {
        "promptTokenCount": PROMPT_TOKENS,
        "candidatesTokenCount": COMPLETION_TOKENS,
        "totalTokenCount": PROMPT_TOKENS + COMPLETION_TOKENS,
    }
    answer = {
        "candidates": [{"content": {"role": "model", "parts": parts}, "finishReason": "STOP", "index": 0}],
        "usageMetadata": usage,
        "modelVersion": model_name,
        "responseId": f"resp-{int(time.time() * 1000)}",
    }
    if not stream:
        protocol.json(200, answer)
        return
    protocol.start()
    for index, part in enumerate(parts):
        last = index == len(parts) - 1
        chunk: dict[str, Any] = {
            "candidates": [
                {"content": {"role": "model", "parts": [part]}, "index": 0} | ({"finishReason": "STOP"} if last else {})
            ],
            "modelVersion": model_name,
            "responseId": answer["responseId"],
        }
        if last:
            chunk["usageMetadata"] = usage
        protocol.event(chunk)
