"""Talking to each free provider.

Groq, Cerebras, OpenRouter, Mistral, SambaNova and Together all speak the same
OpenAI chat-completions shape; Gemini has its own. One function per shape, and
a registry that says which provider uses which, so adding a provider is a row
and a model name, not a code path.
"""
import json
import os
import urllib.error
import urllib.request

TIMEOUT = 45


class ProviderError(Exception):
    def __init__(self, status, message, retry_after=None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.retry_after = retry_after


def _post(url, body, headers, timeout=TIMEOUT):
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json")
    # Cloudflare in front of some providers answers 403 "error code: 1010" to
    # urllib's default agent, so every call carries a real one.
    req.add_header("User-Agent", "Munjez/1.0 (+https://marfa.onrender.com)")
    for key, value in headers.items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as err:
        raw = ""
        try:
            raw = err.read().decode("utf-8", "replace")[:600]
        except Exception:
            pass
        retry_after = None
        for header in ("Retry-After", "retry-after", "x-ratelimit-reset-requests", "x-ratelimit-reset-tokens"):
            value = err.headers.get(header) if err.headers else None
            if value:
                try:
                    retry_after = float(str(value).rstrip("s"))
                except ValueError:
                    retry_after = None
                if retry_after:
                    break
        raise ProviderError(err.code, raw or str(err), retry_after)
    except Exception as err:  # timeout, DNS, TLS
        raise ProviderError(0, "%s: %s" % (type(err).__name__, err))


def call_openai_compatible(provider, key, model, messages, max_tokens, account="", timeout=TIMEOUT):
    body = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": 0.75,
        "stream": False,
    }
    headers = {"Authorization": "Bearer " + key}
    if provider == "openrouter":
        # OpenRouter wants an attribution header; without it some free models 403.
        headers["HTTP-Referer"] = "https://marfa.onrender.com"
        headers["X-Title"] = "Munjez"
    data = _post(provider_url(provider, account), body, headers, timeout=timeout)
    choices = data.get("choices") or []
    text = ""
    if choices:
        message = choices[0].get("message") or {}
        text = message.get("content") or ""
        if not text and isinstance(message.get("reasoning"), str):
            text = message["reasoning"]
    usage = data.get("usage") or {}
    tokens = int(usage.get("completion_tokens") or usage.get("total_tokens") or 0)
    return text, tokens


def call_gemini(provider, key, model, messages, max_tokens, timeout=TIMEOUT):
    system_parts = [m["content"] for m in messages if m.get("role") == "system"]
    contents = []
    for message in messages:
        if message.get("role") == "system":
            continue
        role = "model" if message.get("role") == "assistant" else "user"
        contents.append({"role": role, "parts": [{"text": message.get("content") or ""}]})
    body = {
        "contents": contents,
        "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0.75},
    }
    if system_parts:
        body["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
    url = ("https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent?key=%s"
           % (model, key))
    data = _post(url, body, {}, timeout=timeout)
    text = ""
    candidates = data.get("candidates") or []
    if candidates:
        parts = ((candidates[0].get("content") or {}).get("parts") or [])
        text = "".join(p.get("text") or "" for p in parts)
    usage = data.get("usageMetadata") or {}
    return text, int(usage.get("candidatesTokenCount") or 0)


def provider_url(provider, account=""):
    """Base URL, overridable per provider so a test can point at a stub and a
    future provider can move without a code change."""
    override = os.environ.get(provider.upper() + "_BASE_URL", "").strip()
    if override:
        return override
    if provider == "cloudflare":
        # Workers AI has an OpenAI-shaped endpoint under the account id.
        return "https://api.cloudflare.com/client/v4/accounts/%s/ai/v1/chat/completions" % account
    return {
        "groq": "https://api.groq.com/openai/v1/chat/completions",
        "cerebras": "https://api.cerebras.ai/v1/chat/completions",
        "openrouter": "https://openrouter.ai/api/v1/chat/completions",
        "mistral": "https://api.mistral.ai/v1/chat/completions",
        "sambanova": "https://api.sambanova.ai/v1/chat/completions",
        "together": "https://api.together.xyz/v1/chat/completions",
        "deepseek": "https://api.deepseek.com/chat/completions",
        "cohere": "https://api.cohere.ai/compatibility/v1/chat/completions",
    }[provider]


# Rough free-tier ceilings, used only to spread load before a provider says no.
# The real limit is always the provider's own answer; these just stop us from
# hammering one key with a burst it will refuse.
PROVIDERS = {
    "gemini": {"per_minute": 14, "per_day": 1400, "style": "openai"},
    "cohere": {"per_minute": 20, "per_day": 1000, "style": "openai"},
    # Workers AI meters neurons, not requests: roughly 1,000 generations a day
    # on the free allowance, which makes it the volume lane.
    "cloudflare": {"per_minute": 30, "per_day": 900, "style": "openai"},
    "groq": {"per_minute": 20, "per_day": 1000, "style": "openai"},
    "cerebras": {"per_minute": 20, "per_day": 1000, "style": "openai"},
    "openrouter": {"per_minute": 15, "per_day": 45, "style": "openai"},
    "mistral": {"per_minute": 30, "per_day": 1000, "style": "openai"},
    "gemini": {"per_minute": 14, "per_day": 1400, "style": "gemini"},
    "sambanova": {"per_minute": 20, "per_day": 1000, "style": "openai"},
    "together": {"per_minute": 20, "per_day": 1000, "style": "openai"},
    "deepseek": {"per_minute": 20, "per_day": 1000, "style": "openai"},
}


def call(provider, key, model, messages, max_tokens, account="", timeout=TIMEOUT):
    style = PROVIDERS.get(provider, {}).get("style", "openai")
    if style == "gemini":
        return call_gemini(provider, key, model, messages, max_tokens, timeout=timeout)
    return call_openai_compatible(provider, key, model, messages, max_tokens, account, timeout=timeout)
