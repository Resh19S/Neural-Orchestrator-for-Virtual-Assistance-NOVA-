"""
API Key Management
Loads sensitive keys from config/secrets.yaml (preferred) or environment variable.

Never hardcode keys in source files.
"""

import os
from pathlib import Path


def get_gemini_api_key() -> str:
    """
    Load GEMINI_API_KEY from secrets.yaml or the GEMINI_API_KEY environment variable.

    Priority:
      1. config/secrets.yaml  (recommended — set it once, never commit the file)
      2. GEMINI_API_KEY environment variable

    Raises:
        EnvironmentError: with setup instructions if key is not found anywhere.
    """
    # 1. Try secrets.yaml first
    secrets_path = Path(__file__).parent / "secrets.yaml"
    if secrets_path.exists():
        try:
            import yaml
            with open(secrets_path, "r") as f:
                secrets = yaml.safe_load(f) or {}
            key = secrets.get("gemini_api_key", "")
            if key and key != "your_key_here":
                return key
        except Exception:
            pass  # Fall through to env var

    # 2. Try environment variable
    key = os.getenv("GEMINI_API_KEY", "")
    if key:
        return key

    raise EnvironmentError(
        "\nGemini API key not found.\n\n"
        "Easiest fix — create config/secrets.yaml with:\n"
        "  gemini_api_key: your_key_here\n\n"
        "Or set the environment variable before running NOVA:\n"
        "  Windows CMD:   set GEMINI_API_KEY=your_key_here\n"
        "  PowerShell:    $env:GEMINI_API_KEY='your_key_here'\n\n"
        "Get a free API key at: https://aistudio.google.com/app/apikey\n"
    )
