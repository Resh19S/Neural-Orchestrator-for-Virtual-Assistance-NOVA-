"""
API key management for NOVA Linux.

Linux NOVA runs on local models. The only cloud key it reads is a FREE-TIER
Gemini key, used as a capped fallback (see llm_manager.CloudFallback).
The prepaid Windows key is deliberately not read here.

Sources, in order: config/secrets.yaml `gemini_free_api_key`, then the
GEMINI_FREE_API_KEY environment variable. Never hardcode keys.
"""

import os
from pathlib import Path


def _load_secrets() -> dict:
    """Read config/secrets.yaml, or {} if it is missing or unreadable."""
    secrets_path = Path(__file__).parent / "secrets.yaml"
    if secrets_path.exists():
        try:
            import yaml
            with open(secrets_path, "r", encoding="utf-8") as f:
                return yaml.safe_load(f) or {}
        except Exception:
            pass
    return {}


def get_gemini_free_key() -> str:
    """Return the free-tier Gemini key, or "" when none is configured."""
    key = str(_load_secrets().get("gemini_free_api_key", "") or "")
    return key or os.getenv("GEMINI_FREE_API_KEY", "")
