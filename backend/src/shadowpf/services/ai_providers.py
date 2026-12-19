"""The AI providers a summary can be written by. The administrator picks one; its key stays in the vault.

- ``anthropic``: Claude through Anthropic's official SDK, with a server-side fallback when a request is refused.
- ``openai``: OpenAI's Chat Completions API.
- ``azure_openai``: an Azure OpenAI deployment (the model field is the deployment name).
- ``gemini``: Google's Gemini API.
- ``openai_compatible``: any server that speaks the OpenAI Chat Completions API, such as a self-hosted
  Ollama or vLLM, an internal gateway, or another vendor. The journal then never leaves the AMC's network.

Every provider gets the same system prompt and the journal as data, and every failure becomes a short
message that names what went wrong without echoing anything secret.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import quote, urlsplit

import httpx

TIMEOUT = httpx.Timeout(180.0, connect=10.0)
MAX_OUTPUT = 8000


class ProviderError(RuntimeError):
    def __init__(self, message: str, status: int = 502) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class AiConfig:
    provider: str
    model: str
    api_key: str = ""
    base_url: str = ""  # azure_openai: https://<resource>.openai.azure.com; openai_compatible: .../v1
    api_version: str = ""  # azure_openai only


@dataclass(frozen=True)
class ProviderInfo:
    id: str
    label: str
    needs_key: bool
    needs_base_url: bool
    default_model: str
    model_hint: str
    base_url_hint: str = ""


CATALOGUE: dict[str, ProviderInfo] = {
    p.id: p
    for p in (
        ProviderInfo("anthropic", "Anthropic (Claude)", True, False, "claude-opus-5-5", "for example claude-opus-5-5"),
        ProviderInfo("openai", "OpenAI", True, False, "", "the model id from your OpenAI account"),
        ProviderInfo(
            "azure_openai",
            "Azure OpenAI",
            True,
            True,
            "",
            "the deployment name in your Azure OpenAI resource",
            "https://<resource>.openai.azure.com",
        ),
        ProviderInfo("gemini", "Google Gemini", True, False, "", "the Gemini model id, for example from AI Studio"),
        ProviderInfo(
            "openai_compatible",
            "OpenAI-compatible endpoint (Ollama, vLLM, on-premises)",
            False,
            True,
            "",
            "the model name the server lists",
            "http://ollama:11434/v1",
        ),
    )
}
AZURE_API_VERSION = "2024-10-21"
# Claude models that accept the server-side refusal fallback.
CLAUDE_FALLBACK = ("claude-fable-5", "claude-mythos-5", "claude-opus-5", "claude-sonnet-5-5")


def check_base_url(provider: str, url: str) -> str:
    """The endpoint must be a plain http(s) URL; only a self-hosted server may use http."""
    url = url.strip().rstrip("/")
    if not url:
        return url
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        raise ProviderError("The endpoint must be an http or https address, without a user name or password.", 422)
    if parts.scheme == "http" and provider != "openai_compatible":
        raise ProviderError("This provider needs an https address.", 422)
    if parts.query or parts.fragment:
        raise ProviderError("The endpoint must not carry a query string.", 422)
    return url


class Provider(Protocol):
    def summarise(self, cfg: AiConfig, system: str, prompt: str) -> tuple[str, str]: ...


# ------------------------------------------------------------------------------------ Anthropic
class AnthropicProvider:
    def summarise(self, cfg: AiConfig, system: str, prompt: str) -> tuple[str, str]:
        import anthropic

        client = anthropic.Anthropic(api_key=cfg.api_key, timeout=TIMEOUT.read or 180.0, max_retries=2)
        extra: dict[str, Any] = {}
        if cfg.model.startswith(CLAUDE_FALLBACK):
            extra = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        try:
            msg = client.beta.messages.create(
                model=cfg.model,
                max_tokens=MAX_OUTPUT,
                system=system,
                thinking={"type": "adaptive"},
                output_config={"effort": "medium"},
                messages=[{"role": "user", "content": prompt}],
                **extra,
            )
        except anthropic.AuthenticationError as exc:
            raise ProviderError("The AI key was refused. An administrator can replace it.") from exc
        except anthropic.PermissionDeniedError as exc:
            raise ProviderError("The AI key may not use this model.") from exc
        except anthropic.NotFoundError as exc:
            raise ProviderError("The AI provider does not know this model.") from exc
        except anthropic.RateLimitError as exc:
            raise ProviderError("The AI provider is busy. Try again in a minute.", 503) from exc
        except anthropic.APIStatusError as exc:
            raise ProviderError(f"The AI provider returned an error ({exc.status_code}).") from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderError("The AI provider could not be reached.", 503) from exc
        if msg.stop_reason == "refusal":
            raise ProviderError("The AI declined to summarise this journal.")
        return "".join(b.text for b in msg.content if b.type == "text").strip(), msg.model


# ------------------------------------------------------------------------------------ HTTP providers
def _post(url: str, headers: dict[str, str], body: dict[str, Any], transport: httpx.BaseTransport | None) -> Any:
    try:
        with httpx.Client(timeout=TIMEOUT, transport=transport, follow_redirects=False) as c:
            r = c.post(url, headers=headers, json=body)
    except httpx.HTTPError as exc:
        raise ProviderError("The AI provider could not be reached.", 503) from exc
    # Gemini answers a bad key with 400 API_KEY_INVALID rather than 401.
    if r.status_code in (401, 403) or (r.status_code == 400 and "API_KEY_INVALID" in r.text):
        raise ProviderError("The AI key was refused. An administrator can replace it.")
    if r.status_code == 404:
        raise ProviderError("The AI provider does not know this model or endpoint.")
    if r.status_code == 429:
        raise ProviderError("The AI provider is busy. Try again in a minute.", 503)
    if r.status_code >= 400:
        raise ProviderError(f"The AI provider returned an error ({r.status_code}).")
    try:
        return r.json()
    except ValueError as exc:
        raise ProviderError("The AI provider sent an answer that could not be read.") from exc


def _chat_text(data: Any) -> tuple[str, str]:
    try:
        choice = data["choices"][0]
        if choice.get("finish_reason") == "content_filter":
            raise ProviderError("The AI declined to summarise this journal.")
        return str(choice["message"].get("content") or "").strip(), str(data.get("model") or "")
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ProviderError("The AI provider sent an answer that could not be read.") from exc


def _chat_body(cfg: AiConfig, system: str, prompt: str) -> dict[str, Any]:
    return {
        "model": cfg.model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
    }


class OpenAIProvider:
    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self.transport = transport

    def summarise(self, cfg: AiConfig, system: str, prompt: str) -> tuple[str, str]:
        base = cfg.base_url or "https://api.openai.com/v1"
        headers = {"Authorization": f"Bearer {cfg.api_key}"}
        data = _post(f"{base}/chat/completions", headers, _chat_body(cfg, system, prompt), self.transport)
        text, model = _chat_text(data)
        return text, model or cfg.model


class OpenAICompatibleProvider(OpenAIProvider):
    def summarise(self, cfg: AiConfig, system: str, prompt: str) -> tuple[str, str]:
        if not cfg.base_url:
            raise ProviderError("Set the endpoint address of the OpenAI-compatible server.", 409)
        headers = {"Authorization": f"Bearer {cfg.api_key}"} if cfg.api_key else {}
        data = _post(f"{cfg.base_url}/chat/completions", headers, _chat_body(cfg, system, prompt), self.transport)
        text, model = _chat_text(data)
        return text, model or cfg.model


class AzureOpenAIProvider(OpenAIProvider):
    def summarise(self, cfg: AiConfig, system: str, prompt: str) -> tuple[str, str]:
        if not cfg.base_url:
            raise ProviderError("Set the Azure OpenAI resource address.", 409)
        version = cfg.api_version or AZURE_API_VERSION
        deployment = quote(cfg.model, safe="")
        url = f"{cfg.base_url}/openai/deployments/{deployment}/chat/completions?api-version={quote(version)}"
        body = _chat_body(cfg, system, prompt)
        body.pop("model")
        text, model = _chat_text(_post(url, {"api-key": cfg.api_key}, body, self.transport))
        return text, model or cfg.model


class GeminiProvider:
    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self.transport = transport

    def summarise(self, cfg: AiConfig, system: str, prompt: str) -> tuple[str, str]:
        base = cfg.base_url or "https://generativelanguage.googleapis.com/v1beta"
        url = f"{base}/models/{quote(cfg.model, safe='')}:generateContent"
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        }
        data = _post(url, {"x-goog-api-key": cfg.api_key}, body, self.transport)
        if (data.get("promptFeedback") or {}).get("blockReason"):
            raise ProviderError("The AI declined to summarise this journal.")
        try:
            cand = data["candidates"][0]
            if cand.get("finishReason") in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII"):
                raise ProviderError("The AI declined to summarise this journal.")
            text = "".join(p.get("text", "") for p in cand["content"]["parts"]).strip()
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise ProviderError("The AI provider sent an answer that could not be read.") from exc
        return text, str(data.get("modelVersion") or cfg.model)


PROVIDERS: dict[str, Provider] = {
    "anthropic": AnthropicProvider(),
    "openai": OpenAIProvider(),
    "azure_openai": AzureOpenAIProvider(),
    "gemini": GeminiProvider(),
    "openai_compatible": OpenAICompatibleProvider(),
}
