"""The providers a connection can name, and what each needs (MOD-022, MOD-023, ADR-0159).

Each provider says where it is, how it takes a key, the protocol the model
gateway speaks to it, where it says what its models can do, and its name in
the price catalog. Providers that differ only by their address share Chat
Completions; OpenAI, Anthropic, Google and Mistral are spoken to in their
own APIs.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from genai_prices import data_snapshot

type Protocol = Literal["chat", "openrouter", "responses", "anthropic", "google", "mistral"]
type Auth = Literal["bearer", "anthropic", "google"]
type Listing = Literal[
    "openai", "openrouter", "anthropic", "google", "mistral", "dwarfstar", "lmstudio", "llamacpp", "vllm"
]
# How a Chat Completions provider wants the reasoning of earlier turns back: as OpenAI-compatible servers take
# it, or always in `reasoning_content`, as DeepSeek requires on every request with tools.
type Reasoning = Literal["auto", "deepseek"]


@dataclass(frozen=True)
class Provider:
    kind: str
    # Where inference runs: always remotely, locally unless the admin says, or as the admin says.
    location: Literal["remote", "local", "any"]
    protocol: Protocol
    # A remote provider's documented address, used when none is given.
    base_url: str | None = None
    auth: Auth = "bearer"
    # Where the model list is, after the address.
    models_path: str = "/models"
    listing: Listing = "openai"
    # The provider's name in the price catalog (ADR-0042), when it has one.
    catalog: str | None = None
    reasoning: Reasoning = "auto"
    # What every chat model of the provider can do, when its list does not say but the provider documents it.
    tools: bool | None = None
    images: bool | None = None
    # Whether its speech and transcription models are reached through OpenAI-compatible audio endpoints (ADR-0088).
    speech: bool = True

    @property
    def remote(self) -> bool:
        return self.location == "remote"


_ALL = (
    Provider("openrouter", "remote", "openrouter", "https://openrouter.ai/api/v1", listing="openrouter"),
    Provider("openai", "remote", "responses", "https://api.openai.com/v1", catalog="openai"),
    Provider(
        "anthropic",
        "remote",
        "anthropic",
        "https://api.anthropic.com",
        auth="anthropic",
        models_path="/v1/models",
        listing="anthropic",
        catalog="anthropic",
        tools=True,
        images=True,
        speech=False,
    ),
    Provider(
        "google",
        "remote",
        "google",
        "https://generativelanguage.googleapis.com",
        auth="google",
        models_path="/v1beta/models",
        listing="google",
        catalog="google",
        tools=True,
        images=True,
        speech=False,
    ),
    Provider(
        "mistral",
        "remote",
        "mistral",
        "https://api.mistral.ai",
        models_path="/v1/models",
        listing="mistral",
        catalog="mistral",
        speech=False,
    ),
    Provider("deepseek", "remote", "chat", "https://api.deepseek.com", catalog="deepseek", reasoning="deepseek"),
    Provider("xai", "remote", "chat", "https://api.x.ai/v1", catalog="x-ai"),
    Provider("groq", "remote", "chat", "https://api.groq.com/openai/v1", catalog="groq"),
    Provider("cerebras", "remote", "chat", "https://api.cerebras.ai/v1", catalog="cerebras"),
    Provider("together", "remote", "chat", "https://api.together.xyz/v1", catalog="together"),
    Provider("fireworks", "remote", "chat", "https://api.fireworks.ai/inference/v1", catalog="fireworks"),
    Provider("moonshot", "remote", "chat", "https://api.moonshot.ai/v1", catalog="moonshotai"),
    Provider("zai", "remote", "chat", "https://api.z.ai/api/paas/v4", catalog="zai"),
    Provider("alibaba", "remote", "chat", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"),
    Provider("ollama", "local", "chat"),
    Provider("dwarfstar", "local", "chat", listing="dwarfstar", reasoning="deepseek"),
    Provider("lmstudio", "local", "chat", listing="lmstudio"),
    Provider("llamacpp", "local", "chat", listing="llamacpp"),
    Provider("vllm", "local", "chat", listing="vllm"),
    Provider("openai_compatible", "any", "chat"),
)
PROVIDERS: dict[str, Provider] = {provider.kind: provider for provider in _ALL}


def provider(kind: str) -> Provider:
    """The provider of a connection's kind."""
    return PROVIDERS[kind]


@dataclass(frozen=True)
class CatalogModel:
    context_window: int | None
    input_price: Decimal | None
    cached_input_price: Decimal | None
    output_price: Decimal | None


def catalog_model(catalog: str | None, model: str) -> CatalogModel | None:
    """What the price catalog knows of a provider's model: its window and its prices per million tokens, when
    they do not depend on the request (ADR-0042, ADR-0159)."""
    if catalog is None:
        return None
    try:
        found = data_snapshot.get_snapshot().find_provider_model(model, None, catalog, None)
    except (LookupError, ValueError):
        return None
    prices = found[1].prices
    flat = (
        getattr(prices, "input_mtok", None),
        getattr(prices, "cache_read_mtok", None),
        getattr(prices, "output_mtok", None),
    )
    given, cached, output = (value if isinstance(value, Decimal) else None for value in flat)
    if given is None or output is None:
        given, cached, output = None, None, None
    return CatalogModel(found[1].context_window, given, cached, output)
