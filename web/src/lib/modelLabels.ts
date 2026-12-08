const KNOWN_MODEL_LABELS: Record<string, string> = {
  "gemini-4-hydrogen": "Gemini 4 Hydrogen",
  "gemini-4-neon": "Gemini 4 Neon",
  "gemini-4-argon": "Gemini 4 Argon",
  "gemini-4-carbon": "Gemini 4 Carbon",
  "gemini-3-flash-preview": "Gemini 3 Flash",
  "gemini-3.1-pro-preview": "Gemini 3.1 Pro",
  "gemini-3.5-flash-lite": "Gemini 3.5 Flash Lite",
  "gemini-live": "Gemini Live",
  "deepseek/deepseek-v4.1-flash-1017": "DeepSeek V4.1 Flash",
  "z-ai/glm-5.3": "GLM 5.3",
  "minimax/minimax-m3": "MiniMax M3",
  "minimax-m3:cloud": "MiniMax M3 (Cloud)",
  "moonshotai/kimi-k3": "Kimi K3",
  "auto": "FreeLLM Auto",
  "fusion": "FreeLLM Fusion",
  "claude-opus-4-5": "Claude Opus 4.5 (FreeLLM)",
  "claude-sonnet-4-5": "Claude Sonnet 4.5 (FreeLLM)",
  "claude-haiku-4-5": "Claude Haiku 4.5 (FreeLLM)",
  "gpt-oss-120b": "GPT-OSS 120B (FreeLLM)",
  "llama-3.3-70b": "Llama 3.3 70B (FreeLLM)",
  "qwen3.8-27b": "Qwen 3.8 27B (FreeLLM)",
  "free-router": "FreeLLM Router",
  "qwen3.5:2b": "Qwen 3.5 2B (local)",
  "qwen3.5:0.8b": "Qwen 3.5 0.8B (local)",
  "gemma4:31b-cloud": "Gemma 4 31B",
  "nemotron-3-ultra:cloud": "Nemotron 3 Ultra",
};

export type LlmProviderId = "gemini" | "openrouter" | "freellm" | "ollama";

export const LLM_PROVIDER_OPTIONS: ReadonlyArray<{ value: LlmProviderId; label: string }> = [
  { value: "gemini", label: "Vertex AI / Gemini" },
  { value: "openrouter", label: "OpenRouter" },
  { value: "freellm", label: "FreeLLM API" },
  { value: "ollama", label: "Ollama" },
];

export const MODELS_BY_PROVIDER: Record<string, string[]> = {
  gemini: [
    "gemini-4-hydrogen",
    "gemini-4-neon",
    "gemini-4-argon",
    "gemini-4-carbon",
    "gemini-3.5-flash-lite",
    "gemini-3-flash-preview",
    "gemini-3.1-pro-preview",
  ],
  openrouter: [
    "deepseek/deepseek-v4.1-flash-1017",
    "z-ai/glm-5.3",
    "minimax/minimax-m3",
    "moonshotai/kimi-k3",
  ],
  freellm: [
    "auto",
    "fusion",
    "claude-opus-4-5",
    "claude-sonnet-4-5",
    "claude-haiku-4-5",
    "gpt-oss-120b",
    "llama-3.3-70b",
    "qwen3.8-27b",
    "free-router",
  ],
  ollama: [
    "qwen3.5:2b",
    "qwen3.5:0.8b",
    "gemma4:31b-cloud",
    "nemotron-3-ultra:cloud",
    "minimax-m3:cloud",
  ],
};

export function inferModelProvider(modelId: string): LlmProviderId {
  const m = (modelId || "").trim();
  if (m.includes("/") && !m.startsWith("models/")) return "openrouter";
  if (m.includes(":")) return "ollama";
  if (MODELS_BY_PROVIDER.freellm.includes(m)) return "freellm";
  return "gemini";
}

export function formatModelLabel(modelId: string): string {
  const trimmed = (modelId || "").trim();
  if (!trimmed) return "";
  const direct = KNOWN_MODEL_LABELS[trimmed];
  if (direct) return direct;
  const withoutProvider = trimmed.includes("/") ? trimmed.split("/").pop() ?? trimmed : trimmed;
  if (KNOWN_MODEL_LABELS[withoutProvider]) return KNOWN_MODEL_LABELS[withoutProvider];
  return withoutProvider
    .replace(/-\d{4,}$/, "")
    .replace(/[-_]+/g, " ")
    .replace(/\b([a-z])/g, (m) => m.toUpperCase());
}
