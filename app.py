"""The public website (Vercel looks for `app` in this file). On your own computer, use the command in the README."""

import os

for name, value in {"DEAL_ONLINE": "1", "DEAL_DB": "/tmp/traces.db", "DEAL_KEEP_DAYS": "1", "DEAL_RPM": "12",
                    "DEAL_MODEL": "gemini:gemini-3.1-flash-lite", "DEAL_FALLBACK_MODEL": "gemini:gemini-3.5-flash-lite"}.items():
    os.environ.setdefault(name, value)

# The public page replays recorded runs. It calls a real model only when this is switched on, even if a key is present.
if os.environ.get("DEAL_LIVE") != "1":
    for name in ("GEMINI_API_KEY", "OPENAI_API_KEY"):
        os.environ.pop(name, None)

from deal_agent.api import create_app

app = create_app()
