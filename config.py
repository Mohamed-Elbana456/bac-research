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
        self.database_url = self._database_url()
        self.pepper = os.environ.get("SESSION_PEPPER", "dev-pepper-change-me")
        self.owner_email = (os.environ.get("OWNER_EMAIL", "") or "mohamedelbana100500@gmail.com").strip().lower()
        self.origins = _list("ALLOWED_ORIGINS",
                             "https://mohamed-elbana456.github.io,http://localhost:8000,http://127.0.0.1:8000")
        self.daily_calls = _int("DAILY_CALLS_PER_STUDENT", 200)
        # signups and logins are throttled per IP; the ceiling is here so a test run can
        # raise it without editing the handler
        self.signup_per_hour = _int("SIGNUP_PER_HOUR", 5)
        # How many entries at the right of X-Forwarded-For were appended by our own hops.
        # Measured on MARFA: "9.9.9.9, <real client>, <cloudflare edge>, <marfa internal>",
        # so the real client address is three from the right. 0 ignores the header entirely.
        self.trusted_proxy_hops = _int("TRUSTED_PROXY_HOPS", 3)
        self.workers = _int("GENERATE_WORKERS", 6)
        self.session_days = _int("SESSION_DAYS", 30)
        self.max_body = _int("MAX_BODY_BYTES", 12 * 1024 * 1024)
        self.public_base = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
        # Model overrides, per provider, as an ordered list: the first that the
        # key is allowed to use wins, so a retired model id is an env change and
        # never a dead provider. A model that narrates its own reasoning is not
        # in the list on purpose: its English thinking would land in the paper.
        defaults = {
            # Gemini's key answers on the OpenAI-compatible endpoint, so the pool
            # needs no special case for it. 2.5 flash is refused for new projects;
            # the 3.x flash line is the one that works.
            "gemini": "gemini-3.5-flash-lite,gemini-3-flash",
            "groq": "qwen/qwen3.8-27b,allam-2-7b",
            # the old free slugs (deepseek-chat-v3.1:free, llama-3.3-70b-instruct:free) were
            # retired by OpenRouter: the key stayed valid and every call came back 404,
            # so the pool parked a healthy key. These are free today.
            "openrouter": "z-ai/glm-5.3:free,google/gemma-4-31b-it:free,nvidia/nemotron-3.5-lightning:free",
            "cohere": "command-a-03-2025,command-r-plus-08-2024",
            "cloudflare": "@cf/meta/llama-3.3-70b-instruct-fp8-fast,@cf/qwen/qwen2.5-coder-32b-instruct",
            "cerebras": "llama-3.3-70b,llama3.1-8b",
            "mistral": "mistral-small-latest",
            "sambanova": "Meta-Llama-3.3-70B-Instruct",
            "together": "meta-llama/Llama-3.3-70B-Instruct-Turbo-Free",
        }
        self.models = {}
        for provider, default in defaults.items():
            raw = os.environ.get(provider.upper() + "_MODEL", "") or default
            self.models[provider] = [m.strip() for m in raw.split(",") if m.strip()]
        self.cloudflare_account = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
        self.keys = self._read_keys()

    @staticmethod
    def _database_url():
        """Postgres by URL, or by parts.

        Parts exist so the password can be a single secret field that the vault
        types into MARFA's environment screen: the host, user and database name
        are not secrets, and nobody has to paste a whole connection string.
        """
        url = os.environ.get("DATABASE_URL", "").strip()
        if url:
            return url
        host = os.environ.get("DATABASE_HOST", "").strip()
        if host:
            from urllib.parse import quote
            user = os.environ.get("DATABASE_USER", "postgres").strip()
            password = os.environ.get("DATABASE_PASSWORD", "")
            port = os.environ.get("DATABASE_PORT", "5432").strip()
            name = os.environ.get("DATABASE_NAME", "postgres").strip()
            auth = user + ((":" + quote(password, safe="")) if password else "")
            return "postgresql://%s@%s:%s/%s?sslmode=require" % (auth, host, port, name)
        return "sqlite:///data/munjez.db"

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
