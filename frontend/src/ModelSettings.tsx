import { useCallback, useEffect, useState } from "react";
import { Cpu, Eye, EyeOff, KeyRound, RefreshCw, X } from "lucide-react";
import { api } from "./api";
import type { Policy } from "./Advice";

export type ProviderOption = {
  id: "deepseek" | "openai" | "anthropic" | "gemini" | "opencode_go";
  label: string;
  default_model: string;
  models: string[];
  key_placeholder: string;
  requires_wrapper: boolean;
  description: string;
  env_configured: boolean;
};

export type LLMConfigResponse = {
  provider: ProviderOption["id"];
  model: string;
  api_base: string;
  has_api_key: boolean;
  key_hint: string;
  key_source: "ui" | "env" | "none";
  providers: ProviderOption[];
  policy?: Policy;
};

const DEFAULT_PROVIDERS: ProviderOption[] = [
  {
    id: "deepseek",
    label: "DeepSeek",
    default_model: "deepseek-chat",
    models: ["deepseek-chat", "deepseek-reasoner"],
    key_placeholder: "sk-...",
    requires_wrapper: false,
    description: "Standard DeepSeek API",
    env_configured: false,
  },
  {
    id: "openai",
    label: "OpenAI",
    default_model: "gpt-4o",
    models: ["gpt-4o", "gpt-4o-mini", "gpt-4.1", "gpt-4.1-mini", "o3-mini"],
    key_placeholder: "sk-proj-...",
    requires_wrapper: false,
    description: "Standard OpenAI Chat Completions API",
    env_configured: false,
  },
  {
    id: "anthropic",
    label: "Anthropic",
    default_model: "claude-sonnet-4-20250514",
    models: [
      "claude-sonnet-4-20250514",
      "claude-3-7-sonnet-latest",
      "claude-3-5-sonnet-latest",
      "claude-3-5-haiku-latest",
    ],
    key_placeholder: "sk-ant-...",
    requires_wrapper: false,
    description: "Anthropic Messages API (translated to tool-calling format)",
    env_configured: false,
  },
  {
    id: "gemini",
    label: "Google Gemini",
    default_model: "gemini-2.5-flash",
    models: ["gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.0-flash"],
    key_placeholder: "AIza...",
    requires_wrapper: false,
    description: "Google Gemini OpenAI-compatible API",
    env_configured: false,
  },
  {
    id: "opencode_go",
    label: "OpenCode Go",
    default_model: "glm-5",
    models: [
      "glm-5",
      "glm-5.1",
      "kimi-k2.5",
      "minimax-m2.5",
      "minimax-m2.7",
      "deepseek-v4.1-flash",
      "deepseek-v4-pro",
      "mimo-v2-pro",
    ],
    key_placeholder: "oc_sk_... or sk-...",
    requires_wrapper: true,
    description: "OpenCode Go gateway wrapper (session headers + dual OpenAI/Anthropic routing)",
    env_configured: false,
  },
];

export function ModelSettings({
  disabled = false,
  onUpdated,
}: {
  disabled?: boolean;
  onUpdated?: (config: LLMConfigResponse) => void;
}) {
  const [open, setOpen] = useState(false);
  const [config, setConfig] = useState<LLMConfigResponse>();
  const [provider, setProvider] = useState<ProviderOption["id"]>("deepseek");
  const [model, setModel] = useState("deepseek-chat");
  const [apiKey, setApiKey] = useState("");
  const [apiBase, setApiBase] = useState("");
  const [showKey, setShowKey] = useState(false);
  const [dynamicModels, setDynamicModels] = useState<Record<string, string[]>>({});
  const [loadingModels, setLoadingModels] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const loadConfig = useCallback((showError = false) => {
    api<LLMConfigResponse>("llm/config")
      .then((data) => {
        setConfig(data);
        setProvider(data.provider);
        setModel(data.model);
        setApiBase(data.api_base || "");
        if (showError) setError("");
      })
      .catch((err) => {
        if (showError) setError(`Unable to load model settings from API: ${err}`);
      });
  }, []);

  useEffect(() => {
    loadConfig(false);
  }, [loadConfig]);

  useEffect(() => {
    if (!open) return;
    loadConfig(true);
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") setOpen(false);
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, loadConfig]);

  const providers = config?.providers?.length ? config.providers : DEFAULT_PROVIDERS;
  const activeSpec = providers.find((p) => p.id === provider);
  const modelChoices = Array.from(
    new Set([
      ...(dynamicModels[provider] ?? []),
      ...(activeSpec?.models ?? []),
      ...(model ? [model] : []),
    ]),
  );

  function selectProvider(next: ProviderOption["id"]) {
    setProvider(next);
    setApiKey("");
    setError("");
    setNotice("");
    const spec = providers.find((p) => p.id === next);
    if (config && next === config.provider) {
      setModel(config.model);
      setApiBase(config.api_base || "");
    } else if (spec) {
      setModel(spec.default_model);
      setApiBase("");
    }
  }

  async function refreshOpenCodeModels() {
    setLoadingModels(true);
    setError("");
    try {
      const res = await api<{ provider: string; models: string[] }>("llm/models", {
        provider: "opencode_go",
        api_key: apiKey.trim() || undefined,
        api_base: apiBase.trim() || undefined,
      });
      if (Array.isArray(res.models) && res.models.length > 0) {
        setDynamicModels((prev) => ({ ...prev, opencode_go: res.models }));
        if (!res.models.includes(model)) setModel(res.models[0]);
        setNotice(`Loaded ${res.models.length} OpenCode Go models.`);
      }
    } catch (err) {
      setError(String(err));
    } finally {
      setLoadingModels(false);
    }
  }

  async function save(clearApiKey = false) {
    if (!model.trim()) {
      setError("Model name is required.");
      return;
    }
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const saved = await api<LLMConfigResponse>("llm/config", {
        provider,
        model: model.trim(),
        api_key: clearApiKey ? undefined : apiKey.trim() || undefined,
        api_base: apiBase.trim(),
        clear_api_key: clearApiKey,
      });
      setConfig(saved);
      setProvider(saved.provider);
      setModel(saved.model);
      setApiBase(saved.api_base || "");
      setApiKey("");
      setNotice(
        clearApiKey
          ? "Cleared saved API key."
          : `Saved ${saved.providers.find((p) => p.id === saved.provider)?.label ?? saved.provider} · ${saved.model}.`,
      );
      onUpdated?.(saved);
    } catch (err) {
      setError(String(err));
    } finally {
      setSaving(false);
    }
  }

  const currentLabel =
    config?.providers?.find((p) => p.id === config.provider)?.label ?? "Model";

  return (
    <>
      <button
        type="button"
        className="model-trigger"
        disabled={disabled}
        aria-label="Model and API key settings"
        title="Configure LLM provider, model, and API key"
        onClick={() => {
          setError("");
          setNotice("");
          setOpen(true);
        }}
      >
        <Cpu />
        <span>
          {config ? `${currentLabel} · ${config.model}` : "Model settings"}
        </span>
        {config && (
          <span
            className={config.has_api_key ? "model-dot ready" : "model-dot"}
            title={
              config.has_api_key
                ? `API key ready (${config.key_source})`
                : "No API key configured"
            }
          />
        )}
      </button>

      {open && (
        <div
          className="modal-backdrop"
          onClick={(e) => {
            if (e.target === e.currentTarget) setOpen(false);
          }}
        >
          <section
            className="model-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="model-settings-title"
          >
            <header className="model-modal-head">
              <div>
                <small>Inference provider</small>
                <h2 id="model-settings-title">Model &amp; API Key</h2>
              </div>
              <button
                type="button"
                aria-label="Close model settings"
                onClick={() => setOpen(false)}
              >
                <X />
              </button>
            </header>

            <form
              className="model-modal-body"
              onSubmit={(e) => {
                e.preventDefault();
                void save(false);
              }}
            >
              <label className="model-field">
                <span>Provider</span>
                <select
                  aria-label="LLM Provider"
                  value={provider}
                  onChange={(e) =>
                    selectProvider(e.target.value as ProviderOption["id"])
                  }
                >
                  {providers.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.label}
                      {p.requires_wrapper ? " (Wrapper)" : ""}
                    </option>
                  ))}
                </select>
              </label>

              {activeSpec && (
                <p className="model-hint">
                  {activeSpec.description}
                  {activeSpec.requires_wrapper &&
                    " — Automatically injects x-opencode-session headers and routes OpenAI vs Anthropic model protocols."}
                </p>
              )}

              <div className="model-field">
                <div className="model-field-row">
                  <label htmlFor="llm-model-select">Model</label>
                  {provider === "opencode_go" && (
                    <button
                      type="button"
                      className="link"
                      disabled={loadingModels}
                      onClick={() => void refreshOpenCodeModels()}
                    >
                      <RefreshCw />{" "}
                      {loadingModels ? "Loading…" : "Refresh OpenCode Go models"}
                    </button>
                  )}
                </div>
                <select
                  id="llm-model-select"
                  aria-label="Preset model"
                  value={modelChoices.includes(model) ? model : "__custom__"}
                  onChange={(e) => {
                    if (e.target.value !== "__custom__") {
                      setModel(e.target.value);
                    }
                  }}
                >
                  {modelChoices.map((m) => (
                    <option key={m} value={m}>
                      {m}
                    </option>
                  ))}
                  <option value="__custom__">Custom model ID…</option>
                </select>
                <input
                  aria-label="Model ID"
                  placeholder="Type or customize model ID"
                  value={model}
                  onChange={(e) => setModel(e.target.value)}
                  required
                />
              </div>

              <div className="model-field">
                <label htmlFor="llm-api-key">
                  <KeyRound /> API Key
                </label>
                <div className="model-key-row">
                  <input
                    id="llm-api-key"
                    type={showKey ? "text" : "password"}
                    autoComplete="off"
                    placeholder={
                      config?.provider === provider && config.has_api_key
                        ? `Keep existing (${config.key_hint}) or paste new key`
                        : activeSpec?.key_placeholder ?? "Paste API key"
                    }
                    value={apiKey}
                    onChange={(e) => setApiKey(e.target.value)}
                  />
                  <button
                    type="button"
                    aria-label={showKey ? "Hide API key" : "Show API key"}
                    onClick={() => setShowKey((v) => !v)}
                  >
                    {showKey ? <EyeOff /> : <Eye />}
                  </button>
                </div>
                <div className="model-status-row">
                  <span className="model-hint">
                    {config?.provider === provider && config.has_api_key
                      ? `Active key: ${config.key_hint} (${config.key_source === "ui" ? "saved in UI" : "from env"})`
                      : activeSpec?.env_configured
                        ? "Environment API key detected for this provider."
                        : "Enter an API key to enable live calls for this provider."}
                  </span>
                  {config?.provider === provider && config.key_source === "ui" && (
                    <button
                      type="button"
                      className="link"
                      disabled={saving}
                      onClick={() => void save(true)}
                    >
                      Clear saved key
                    </button>
                  )}
                </div>
              </div>

              <details className="model-advanced">
                <summary>Advanced: custom API base URL</summary>
                <input
                  aria-label="Custom API base URL"
                  placeholder={
                    provider === "opencode_go"
                      ? "https://opencode.ai/zen/go/v1"
                      : "Optional override URL"
                  }
                  value={apiBase}
                  onChange={(e) => setApiBase(e.target.value)}
                />
              </details>

              {error && (
                <p className="model-alert error" role="alert">
                  {error}
                </p>
              )}
              {notice && (
                <p className="model-alert ok" role="status">
                  {notice}
                </p>
              )}

              <footer className="model-modal-actions">
                <button
                  type="button"
                  disabled={saving}
                  onClick={() => setOpen(false)}
                >
                  Close
                </button>
                <button type="submit" className="primary" disabled={saving}>
                  {saving ? "Saving…" : "Save model settings"}
                </button>
              </footer>
            </form>
          </section>
        </div>
      )}
    </>
  );
}
