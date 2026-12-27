"""All settings and business numbers in one place."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
WEB_DIR = ROOT / "web" / "dist"
load_dotenv(ROOT / ".env")


def _database_url() -> str:
    url = os.getenv("DATABASE_URL") or f"sqlite:///{ROOT / 'twiggy.db'}"
    # Neon and others give "postgres://" or "postgresql://"; SQLAlchemy needs the driver name.
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


DATABASE_URL = _database_url()
SIMULATOR_SPEED = float(os.getenv("SIMULATOR_SPEED", "1"))

# Genie, the chat agent. Models are tried in this order; the next one is used if one fails.
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
GENIE_MODELS = (os.getenv("GENIE_MODELS")
                or "google:gemini-3.5-flash-lite,google:gemini-3.8-flash,"
                   "google:gemini-3.6-flash,google:gemini-3.1-flash-lite,anthropic:claude-haiku-5-5").split(",")
MCP_URL = os.getenv("MCP_URL", "")   # empty = this same server
MAX_STEPS = 10                       # model calls per user message
MAX_USER_MESSAGES = 40               # per conversation

# Business rules
HIGH_VALUE_LIMIT = 2000          # above this we ask the user a second time
CONFIRMATION_MINUTES = 10        # how long a confirmation id stays valid
TRAVEL_SPEED_KMPH = 20           # assumed average city speed of a rider
MAX_QUANTITY = 50                # per dish

# How long each kind of login token lives, in days
TOKEN_DAYS = {"session": 7, "mcp": 90, "eval": 2}

# Default location when a user has no exact coordinates:
# the average position of that city's restaurants in the dataset.
CITY_CENTRES = {
    "Bengaluru": (12.9680, 77.5871),
    "Mumbai": (19.0590, 72.8782),
    "Delhi": (28.6225, 77.2146),
    "Hyderabad": (17.3892, 78.4804),
    "Chennai": (13.0689, 80.2747),
    "Pune": (18.5116, 73.8745),
}
