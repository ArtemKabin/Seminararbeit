"""
LLM-Anbindung. Unterstuetzt:

  * anthropic : Claude ueber die Anthropic Messages API   (ANTHROPIC_API_KEY)
  * openai    : OpenAI oder jede OpenAI-kompatible API     (OPENAI_API_KEY, OPENAI_BASE_URL)
                z. B. Ollama lokal: OPENAI_BASE_URL=http://localhost:11434/v1, T2S_MODEL=qwen2.5-coder:7b
  * offline   : Demo-Modus ohne LLM mit vorbereiteten Antworten (Backup fuer die Praesentation)

Auswahl ueber T2S_PROVIDER, sonst automatisch: Anthropic-Key > OpenAI-Key > offline.
Keine externen Pakete: HTTP ueber urllib.
"""
import json
import os
import time
import urllib.error
import urllib.request

import config

DEFAULT_MODELS = {"anthropic": "claude-sonnet-5-5", "openai": "gpt-4.1-mini"}


def _load_dotenv():
    path = os.path.join(config.BASE_DIR, ".env")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()


class LLMError(RuntimeError):
    pass


class BaseLLM:
    provider = "base"
    model = ""

    def __init__(self):
        self.calls = []  # (task, ms, tokens_in, tokens_out)

    def complete(self, task: str, system: str, prompt: str, meta: dict = None) -> str:
        t0 = time.perf_counter()
        text, tin, tout = self._complete(task, system, prompt, meta or {})
        self.calls.append({"task": task, "ms": round((time.perf_counter() - t0) * 1000), "tokens_in": tin, "tokens_out": tout})
        return text

    def _complete(self, task, system, prompt, meta):
        raise NotImplementedError

    def describe(self) -> str:
        return f"{self.provider}:{self.model}"


def _post_json(url: str, payload: dict, headers: dict, timeout: int = 90) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json", **headers}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        raise LLMError(f"HTTP {e.code}: {body[:500]}") from None
    except urllib.error.URLError as e:
        raise LLMError(f"Keine Verbindung zu {url}: {e.reason}") from None


class AnthropicLLM(BaseLLM):
    provider = "anthropic"

    def __init__(self):
        super().__init__()
        self.key = os.environ["ANTHROPIC_API_KEY"]
        self.model = os.environ.get("T2S_MODEL", DEFAULT_MODELS["anthropic"])
        self.url = os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com").rstrip("/") + "/v1/messages"
        self.temperature = os.environ.get("T2S_TEMPERATURE", "0")

    def _complete(self, task, system, prompt, meta):
        payload = {"model": self.model, "max_tokens": 2000, "system": system,
                   "messages": [{"role": "user", "content": prompt}]}
        if self.temperature != "":
            payload["temperature"] = float(self.temperature)
        headers = {"x-api-key": self.key, "anthropic-version": "2023-06-01"}
        try:
            data = _post_json(self.url, payload, headers)
        except LLMError as e:
            if "temperature" in str(e) and "temperature" in payload:  # manche Modelle erlauben keinen Parameter
                payload.pop("temperature")
                self.temperature = ""
                data = _post_json(self.url, payload, headers)
            else:
                raise
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        u = data.get("usage", {})
        return text, u.get("input_tokens", 0), u.get("output_tokens", 0)


class OpenAILLM(BaseLLM):
    provider = "openai"

    def __init__(self):
        super().__init__()
        self.key = os.environ.get("OPENAI_API_KEY", "ollama")
        self.base = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        self.model = os.environ.get("T2S_MODEL", DEFAULT_MODELS["openai"])
        if "11434" in self.base or "localhost" in self.base:
            self.provider = "lokal"

    def _complete(self, task, system, prompt, meta):
        payload = {"model": self.model, "temperature": 0,
                   "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
        data = _post_json(self.base + "/chat/completions", payload, {"Authorization": f"Bearer {self.key}"}, timeout=180)
        text = data["choices"][0]["message"].get("content") or ""
        u = data.get("usage", {}) or {}
        return text, u.get("prompt_tokens", 0), u.get("completion_tokens", 0)


def get_llm(provider: str = None) -> BaseLLM:
    p = (provider or os.environ.get("T2S_PROVIDER", "")).lower().strip()
    if not p:
        if os.environ.get("ANTHROPIC_API_KEY"):
            p = "anthropic"
        elif os.environ.get("OPENAI_API_KEY") or os.environ.get("OPENAI_BASE_URL"):
            p = "openai"
        else:
            p = "offline"
    if p == "anthropic":
        return AnthropicLLM()
    if p in ("openai", "ollama", "lokal", "local"):
        if p == "ollama":
            os.environ.setdefault("OPENAI_BASE_URL", "http://localhost:11434/v1")
        return OpenAILLM()
    from llm_offline import OfflineLLM
    return OfflineLLM()
