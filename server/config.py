"""Configuration read from the environment.

Every value has a local default so the server runs on a laptop with no setup.
On MARFA the same names arrive as per-project environment variables.
"""
import os
import re


def _int(name, default):
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def _list(name, default):
    raw = os.environ.get(name, "") or default
    return [x.strip() for x in raw.split(",") if x.strip()]


class Config:
    def __init__(self):
        self.port = _int("PORT", 8000)
        self.host = os.environ.get("HOST", "0.0.0.0")
        self.database_url = os.environ.get("DATABASE_URL", "") or "sqlite:///data/munjez.db"
        self.pepper = os.environ.get("SESSION_PEPPER", "dev-pepper-change-me")
        self.owner_email = (os.environ.get("OWNER_EMAIL", "") or "mohamedelbana100500@gmail.com").strip().lower()
        self.origins = _list("ALLOWED_ORIGINS",
                             "https://mohamed-elbana456.github.io,http://localhost:8000,http://127.0.0.1:8000")
        self.daily_calls = _int("DAILY_CALLS_PER_STUDENT", 200)
        self.workers = _int("GENERATE_WORKERS", 3)
        self.session_days = _int("SESSION_DAYS", 30)
        self.max_body = _int("MAX_BODY_BYTES", 12 * 1024 * 1024)
        self.public_base = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
        # model overrides, one per provider, so a retired model is an env change
        self.models = {
            "groq": os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile"),
            "cerebras": os.environ.get("CEREBRAS_MODEL", "llama-3.3-70b"),
            "openrouter": os.environ.get("OPENROUTER_MODEL", "deepseek/deepseek-chat-v3.1:free"),
            "mistral": os.environ.get("MISTRAL_MODEL", "mistral-small-latest"),
            "gemini": os.environ.get("GEMINI_MODEL", "gemini-2.0-flash"),
            "sambanova": os.environ.get("SAMBANOVA_MODEL", "Meta-Llama-3.3-70B-Instruct"),
            "together": os.environ.get("TOGETHER_MODEL", "meta-llama/Llama-3.3-70B-Instruct-Turbo-Free"),
        }
        self.keys = self._read_keys()

    def _read_keys(self):
        """Collect every provider key.

        Two shapes are accepted: a JSON blob in PROVIDER_KEYS
        ({"groq": ["k1", "k2"], ...}) for the provisioning task, and the flat
        GROQ_API_KEY_1..n variables, which is what MARFA's env screen holds.
        """
        out = {}
        blob = os.environ.get("PROVIDER_KEYS", "").strip()
        if blob:
            try:
                import json
                data = json.loads(blob)
                for provider, values in data.items():
                    if isinstance(values, str):
                        values = [values]
                    for i, value in enumerate(values or [], 1):
                        if str(value).strip():
                            out.setdefault(provider.lower(), []).append((f"{provider.lower()}-{i}", str(value).strip()))
            except Exception:
                pass
        pattern = re.compile(r"^([A-Z]+)_API_KEY(?:_(\d+))?$")
        for name, value in os.environ.items():
            m = pattern.match(name)
            if not m or not value.strip():
                continue
            provider = m.group(1).lower()
            label = f"{provider}-{m.group(2) or '1'}"
            out.setdefault(provider, []).append((label, value.strip()))
        return out

    def describe_keys(self):
        return {p: [label for label, _ in v] for p, v in self.keys.items()}
