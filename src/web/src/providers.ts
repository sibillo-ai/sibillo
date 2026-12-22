import type { components } from "./api/schema";

export type ConnectionKind = components["schemas"]["ConnectionKind"];

/** What the app needs to know of a provider to connect it (UX-051, ADR-0159). */
export type ProviderInfo = {
  kind: ConnectionKind;
  /** The provider's name, which is also the name its connection gets. */
  name: string;
  /** Two letters for its tile: a mark of our own, never the provider's logo. */
  mark: string;
  group: "remote" | "local" | "other";
  /** Where a remote provider's keys are made. */
  keys?: string;
  /** A local server's usual port, which the address field suggests. */
  port?: number;
  /** How to start a local server so that Sibillo reaches it; commands are not translated. */
  command?: string;
  /** Whether the admin gives the window: the server does not say it. */
  window?: boolean;
};

export const PROVIDERS: ProviderInfo[] = [
  { kind: "openrouter", name: "OpenRouter", mark: "OR", group: "remote", keys: "https://openrouter.ai/settings/keys" },
  { kind: "openai", name: "OpenAI", mark: "OA", group: "remote", keys: "https://platform.openai.com/api-keys" },
  { kind: "anthropic", name: "Anthropic", mark: "An", group: "remote", keys: "https://platform.claude.com/settings/keys" },
  { kind: "google", name: "Google Gemini", mark: "Ge", group: "remote", keys: "https://aistudio.google.com/apikey" },
  { kind: "mistral", name: "Mistral", mark: "Mi", group: "remote", keys: "https://console.mistral.ai/api-keys" },
  { kind: "deepseek", name: "DeepSeek", mark: "DS", group: "remote", keys: "https://platform.deepseek.com/api_keys" },
  { kind: "xai", name: "xAI", mark: "xA", group: "remote", keys: "https://console.x.ai/" },
  { kind: "groq", name: "Groq", mark: "Gq", group: "remote", keys: "https://console.groq.com/keys" },
  { kind: "cerebras", name: "Cerebras", mark: "Ce", group: "remote", keys: "https://cloud.cerebras.ai/" },
  { kind: "together", name: "Together AI", mark: "To", group: "remote", keys: "https://api.together.ai/settings/api-keys" },
  { kind: "fireworks", name: "Fireworks AI", mark: "Fw", group: "remote", keys: "https://app.fireworks.ai/settings/users/api-keys" },
  { kind: "moonshot", name: "Moonshot AI", mark: "Mo", group: "remote", keys: "https://platform.moonshot.ai/console/api-keys" },
  { kind: "zai", name: "Z.ai", mark: "Z", group: "remote", keys: "https://z.ai/manage-apikey/apikey-list" },
  { kind: "alibaba", name: "Alibaba Cloud", mark: "Al", group: "remote", keys: "https://modelstudio.console.alibabacloud.com/" },
  { kind: "ollama", name: "Ollama", mark: "Ol", group: "local", port: 11434, command: "OLLAMA_HOST=0.0.0.0 OLLAMA_CONTEXT_LENGTH=32768 ollama serve", window: true },
  { kind: "dwarfstar", name: "DwarfStar", mark: "Dw", group: "local", port: 8000, command: "ds4-server --host 0.0.0.0 --port 8000 --ctx 65536 --batched-session" },
  { kind: "lmstudio", name: "LM Studio", mark: "LM", group: "local", port: 1234 },
  { kind: "llamacpp", name: "llama.cpp", mark: "ll", group: "local", port: 8080, command: "llama-server -m model.gguf --host 0.0.0.0 --port 8080 --jinja" },
  { kind: "vllm", name: "vLLM", mark: "vL", group: "local", port: 8000, command: "vllm serve Qwen/Qwen3-8B --host 0.0.0.0 --enable-auto-tool-choice --tool-call-parser hermes" },
  { kind: "openai_compatible", name: "", mark: "", group: "other", window: true },
];

export function providerOf(kind: ConnectionKind): ProviderInfo {
  return PROVIDERS.find((provider) => provider.kind === kind) ?? (PROVIDERS[PROVIDERS.length - 1] as ProviderInfo);
}

/** The host of a link, as the app shows it: `platform.claude.com`. */
export function siteOf(address: string): string {
  return new URL(address).host;
}
