"""Runtime settings, all read from environment variables (or a local .env file)."""
from __future__ import annotations

import os
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - optional
    load_dotenv = None

ROOT = Path(__file__).resolve().parent.parent
if load_dotenv is not None:
    load_dotenv(ROOT / ".env")


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _database_url() -> str:
    url = os.getenv("DATABASE_URL", "").strip()
    if not url:
        return f"sqlite:///{(ROOT / 'twiggy.db').as_posix()}"
    # Neon / Supabase hand out postgres:// URLs; SQLAlchemy wants a driver name.
    if url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url[len("postgres://"):]
    elif url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


DATABASE_URL = _database_url()
DATA_DIR = ROOT / "data"
WEB_DIR = ROOT / "web"

# Public URL of this deployment. The Genie agent talks to its own MCP endpoint through it.
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
PORT = int(os.getenv("PORT", "8000"))
# MCP endpoint Genie uses; default is this process over loopback.
AGENT_MCP_URL = os.getenv("AGENT_MCP_URL", "").strip()

# Ordering rules
CONFIRMATION_TTL_SECONDS = int(os.getenv("CONFIRMATION_TTL_SECONDS", "300"))
HIGH_VALUE_THRESHOLD = int(os.getenv("HIGH_VALUE_THRESHOLD", "2000"))
MAX_QUANTITY_PER_LINE = int(os.getenv("MAX_QUANTITY_PER_LINE", "20"))

# Charges on top of the item total. Shown to the user; the budget and the ₹2,000 rule use the item total.
DELIVERY_BASE_FEE = int(os.getenv("DELIVERY_BASE_FEE", "25"))     # covers the first DELIVERY_BASE_KM
DELIVERY_BASE_KM = float(os.getenv("DELIVERY_BASE_KM", "3"))
DELIVERY_PER_KM = float(os.getenv("DELIVERY_PER_KM", "7"))        # each road km after that
DELIVERY_FEE_CAP = int(os.getenv("DELIVERY_FEE_CAP", "75"))
PLATFORM_FEE = int(os.getenv("PLATFORM_FEE", "5"))
GST_PERCENT = float(os.getenv("GST_PERCENT", "5"))                # GST on restaurant food in India
MAX_DELIVERY_KM = float(os.getenv("MAX_DELIVERY_KM", "20"))
ENFORCE_OPEN_HOURS = _bool("ENFORCE_OPEN_HOURS", False)

# ETA model: road distance = straight line * ROAD_FACTOR, rider speed in km/h.
ROAD_FACTOR = float(os.getenv("ROAD_FACTOR", "1.3"))
RIDER_SPEED_KMPH = float(os.getenv("RIDER_SPEED_KMPH", "25"))

# Order simulator: how many real seconds one simulated minute takes.
SIM_SECONDS_PER_MINUTE = float(os.getenv("SIM_SECONDS_PER_MINUTE", "2"))

# Auth
TOKEN_TTL_DAYS = int(os.getenv("TOKEN_TTL_DAYS", "30"))
EVAL_TOKEN_ENABLED = _bool("EVAL_TOKEN_ENABLED", True)
DEMO_LOGINS = _bool("DEMO_LOGINS", True)  # create the test accounts listed in the README

# LLM (any OpenAI-compatible chat completions endpoint: Groq, Gemini, OpenRouter, ...)
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.groq.com/openai/v1").rstrip("/")
LLM_API_KEY = os.getenv("LLM_API_KEY", "").strip()
LLM_MODEL = os.getenv("LLM_MODEL", "openai/gpt-oss-120b")
# Tried in order after LLM_MODEL when it is overloaded, rate-limited or down (comma-separated).
LLM_FALLBACK_MODELS = [m.strip() for m in os.getenv("LLM_FALLBACK_MODELS", "").split(",") if m.strip()]
LLM_PRICE_IN_PER_M = float(os.getenv("LLM_PRICE_IN_PER_M", "0.33"))
LLM_PRICE_OUT_PER_M = float(os.getenv("LLM_PRICE_OUT_PER_M", "0.71"))


def _model_prices(raw: str) -> dict[str, tuple[float, float]]:
    """'model=in/out,model2=in/out' in USD per 1M tokens; models not listed use the two prices above."""
    out = {}
    for part in raw.split(","):
        if "=" in part and "/" in part:
            name, prices = part.split("=", 1)
            p_in, p_out = prices.split("/", 1)
            out[name.strip()] = (float(p_in), float(p_out))
    return out


LLM_MODEL_PRICES = _model_prices(os.getenv("LLM_MODEL_PRICES", ""))


def _per_model(raw: str) -> dict[str, str]:
    """'model=value,model2=value' -> {model: value}."""
    return {k.strip(): v.strip() for k, v in (part.split("=", 1) for part in raw.split(",") if "=" in part)}


# Sent as `reasoning_effort` per model, e.g. gemini-helium=minimal. Thinking models stream nothing while they
# think, so a high default level can outlast the chunk timeout.
LLM_REASONING_EFFORT = _per_model(os.getenv("LLM_REASONING_EFFORT", ""))
LLM_TIMEOUT_SECONDS = float(os.getenv("LLM_TIMEOUT_SECONDS", "15"))  # longest wait between streamed chunks
# Per-model override of LLM_TIMEOUT_SECONDS, e.g. gemini-3.8-flash=25
LLM_MODEL_TIMEOUTS = {k: float(v) for k, v in _per_model(os.getenv("LLM_MODEL_TIMEOUTS", "")).items()}
LLM_COOLDOWN_SECONDS = float(os.getenv("LLM_COOLDOWN_SECONDS", "120"))  # skip a model this long after an error reply
# Shorter pause after a timeout: one slow reply should not switch the LLM off for the next few messages.
LLM_TIMEOUT_COOLDOWN_SECONDS = float(os.getenv("LLM_TIMEOUT_COOLDOWN_SECONDS", "30"))
# Longest total wait for the LLM in one user message, over all steps and models. Then the rules planner answers.
LLM_TURN_SECONDS = float(os.getenv("LLM_TURN_SECONDS", "12"))
# The LLM also reads the messages (app/agent/reader.py). Off, or when it takes longer than this, the rule parser does.
LLM_READS_MESSAGES = _bool("LLM_READS_MESSAGES", True)
LLM_READ_SECONDS = float(os.getenv("LLM_READ_SECONDS", "5"))
# "auto" uses the LLM when a key is set and the rules planner otherwise.
AGENT_MODE = os.getenv("AGENT_MODE", "auto").strip().lower()
MAX_AGENT_STEPS = int(os.getenv("MAX_AGENT_STEPS", "8"))
